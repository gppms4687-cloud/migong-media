"""Approved GPT package -> immutable public staging -> Instagram and approved Threads companion.

Unapproved Threads drafts and all credits stay in the private topics repository.
Every live attempt is journaled on main before the first media POST.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import os
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image
from . import config as C, pipeline
from .api import InstagramClient, ThreadsClient
from . import threads_policy, editorial, ownmedia, privacy
from .captions import build_ig_caption, check_alt
from .hosting import MediaHost
from .metadata import image_metadata_report

CARDS = [f"slide_{i:02d}.jpg" for i in range(1, 6)]
PUBLIC = CARDS + ["caption.txt", "reel.mp4"]
PRIVATE = ["CREDITS.md", "threads.txt"]
# Schema 3: the owner asked for one immediate carousel of its own card count (no reel).
IMMEDIATE_CAROUSEL_SCHEMA = 3
IMMEDIATE_MIN_CARDS = 2
REQUEST = "publish-request.json"
MARKER = "handoff.json"
FLAGS = ("approved", "public_assets_approved", "facts_verified", "visual_reviewed", "history_checked")
ID_RE = re.compile(r"\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]{0,79}")
DISCLOSURE = "이 게시물은 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다."


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def normalized(s):
    return " ".join(str(s).casefold().split())


def regular(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size > 0,
            f"Missing, empty or linked file: {path.name}")


def parse_time(value):
    t = datetime.fromisoformat(value)
    require(t.tzinfo is not None, "Approval needs an explicit timezone")
    return t.astimezone(C.KST)


def old_format_closed(record):
    """Schema 1 bundles are not published on or after the own-footage start day."""
    return record.get("schema") == 1 and C.own_started(record["slot"][:10])


WITHDRAWN = "withdrawn.json"  # added next to handoff.json when the owner stops a transferred post


def skip_reason(record):
    """Exactly one format is open on a given day."""
    if old_format_closed(record):
        return "old format after start"
    if record.get("schema") == 2 and not C.own_started(record["slot"][:10]):
        return "own-footage schedule not started"
    if record.get("schema") == 1 and record.get("growth_format") is not None:
        if record.get("mode") != "scheduled" or record["growth_format"] != editorial.growth_format_for(record["slot"]):
            return "invalid growth slot/format"
        return None
    if (record.get("schema") == 1 and record.get("mode") == "scheduled" and editorial.one_a_day(record["slot"][:10])
            and record["slot"][11:] != editorial.ONE_A_DAY_SLOT):
        return "outside the one-a-day schedule"
    return None


def required_ids(post):
    """Instagram IDs that make a bundle complete."""
    schema = (post.get("handoff") or {}).get("schema")
    if schema == 2:
        return ("ig_reel",) if post["feed_format"] == "reel_only" else ("ig_carousel",)
    if schema == IMMEDIATE_CAROUSEL_SCHEMA:
        return ("ig_carousel",)
    if schema == 1 and post.get("growth_format") in {"reel", "carousel"}:
        return ("ig_reel",) if post["growth_format"] == "reel" else ("ig_carousel",)
    return ("ig_carousel", "ig_reel")


def check_window(mode, approved_at, slot, now):
    require(approved_at <= now + timedelta(minutes=5), "Approval is in the future")
    if mode == "immediate":
        require(now - approved_at <= timedelta(hours=24), "Immediate approval expired; ask owner again")
    elif mode == "scheduled":
        if slot.date().isoformat() < C.SEVEN_SLOT_START:
            require(slot >= approved_at.replace(second=0, microsecond=0), "Scheduled slot precedes approval")
        else:
            require(approved_at < slot + timedelta(hours=3), "Approval after the publication window")
        require(now < slot + timedelta(hours=3), "Scheduled approval expired; ask owner again")
    else:
        raise ValueError("Unknown approval mode")


def caption_fields(raw, affiliate, ai):
    require(len(raw) <= 2200 and not re.search(r"https?://|www\.", raw, re.I),
            "Caption length or external URL")
    lines = [s.strip() for s in raw.splitlines() if s.strip()]
    if affiliate:
        require(lines and lines[0].lstrip("*") == DISCLOSURE, "Affiliate disclosure must be first")
        lines.pop(0)
    else:
        require(DISCLOSURE not in raw, "Affiliate disclosure and request disagree")
    if ai:
        require(lines and lines[0] == "AI 가상인물 포함 게시물", "AI disclosure must be first after affiliate disclosure")
        lines.pop(0)
    require(len(lines) >= 4, "Caption needs hook, summary, CTA and hashtags")
    tags = lines[-1].split()
    require(3 <= len(tags) <= 5 and len(set(tags)) == len(tags) and
            all(re.fullmatch(r"#[\w]+", x) for x in tags), "Invalid hashtags")
    require(lines[-2].startswith("👉"), "Caption CTA missing")
    return {"hook": lines[0], "summary": "\n".join(lines[1:-2]), "cta": lines[-2], "hashtags": tags}


THREAD_IMAGE = "threads_01.jpg"
INPOCK = "https://link.inpock.co.kr/migongmom_on_the_road"


def check_companion(data, image, card_hashes, affiliate):
    require(isinstance(data, dict) and set(data) == {"body", "alt", "reply", "product_verified"},
            "Unexpected Threads fields")
    body, alt, reply = (data[k] for k in ("body", "alt", "reply"))
    require(all(isinstance(s, str) and s == s.strip() for s in (body, alt, reply))
            and 0 < len(body) <= 500 and 0 < len(alt) <= 1000 and len(reply) <= 500,
            "Invalid Threads text")
    require(not re.search(r"https?://|www\.|link\.inpock", body + alt, re.I), "URL in Threads body or ALT")
    require(data["product_verified"] is bool(reply) and (not reply or
            (reply.count(INPOCK) == 1 and reply.split()[-1] == INPOCK and
             not re.search(r"https?://|www\.", reply[:-len(INPOCK)], re.I))), "Unverified product reply")
    require(not affiliate or (body.startswith(DISCLOSURE) and reply.startswith(DISCLOSURE)),
            "Affiliate disclosure required in body and reply")
    regular(image)
    require(digest(image) not in card_hashes, "Threads needs a separate image")
    with Image.open(image) as im:
        require(im.format == "JPEG" and im.size in {(1080, 1080), (1080, 1350)}
                and not im.getexif() and not any(key in im.info for key in ("xmp", "comment", "photoshop")),
                "Invalid Threads image or embedded metadata")
        im.verify()


def validate_source(src, now):
    require(src.is_dir() and not src.is_symlink(), "Bundle directory required")
    regular(src / REQUEST)
    q = read_json(src / REQUEST)
    cid = q.get("content_id", "")
    require(q.get("schema") == 1 and isinstance(cid, str) and ID_RE.fullmatch(cid)
            and src.name == cid, "Invalid or mismatched content_id")
    datetime.strptime(cid[:10], "%Y-%m-%d")
    require(all(q.get(flag) is True for flag in FLAGS), "Explicit owner approval and review flags required")
    expected = set(PUBLIC + PRIVATE)
    v3 = q.get("editorial_version") == 3
    require(v3 or parse_time(q["approved_at"]).date().isoformat() < "2026-12-11", "v3 review required")
    if v3:
        expected.add("editorial.json")
    companion = q.get("threads_companion")
    if companion is not None:
        require(q.get("mode") in {"scheduled", "immediate"} and isinstance(companion, dict)
                and set(companion) == {"alt", "product_verified"} and type(companion["product_verified"]) is bool,
                "Invalid approved Threads companion")
        expected.add(THREAD_IMAGE)
        if companion["product_verified"]:
            expected.add("threads-reply.txt")
    require(isinstance(q.get("sha256"), dict) and set(q["sha256"]) == expected,
            "All five cards, reel, caption, credits and Threads draft must be hashed")
    for name in expected:
        path = src / name
        regular(path)
        require(digest(path) == q["sha256"][name], f"Approved bytes changed: {name}")
    topics = q.get("topics")
    require(isinstance(topics, list) and len(topics) == 5 and
            all(isinstance(t, dict) and isinstance(t.get("title"), str) and t["title"].strip()
                and isinstance(t.get("alt"), str) and 0 < len(t["alt"].strip()) <= 1000 for t in topics),
            "Five independent topics and five ALT texts required")
    require(len({normalized(t["title"]) for t in topics}) == 5, "Repeated topic")
    require(len({q["sha256"][n] for n in CARDS}) == 5, "Repeated image")
    a = parse_time(q["approved_at"])
    mode = q.get("mode")
    slot_text = q.get("slot")
    if mode == "immediate":
        require(slot_text is None, "Immediate request must not carry a scheduled slot")
        # Legacy post.json validator requires a valid slot, but handoff immediate is never selected by due.
        slot_text = a.strftime("%Y-%m-%d") + " 01:00"
    slot = pipeline.slot_time({"slot": slot_text})
    require(slot.strftime("%H:%M") in C.upload_slots_for(slot.date().isoformat()), "Use an Instagram publication slot")
    check_window(mode, a, slot, now)
    growth_format = q.get("growth_format")
    if growth_format is not None:
        require(v3 and mode == "scheduled" and growth_format in {"reel", "carousel"}
                and growth_format == editorial.growth_format_for(slot), "Invalid growth format or slot")
    require(not old_format_closed({"schema": 1, "slot": slot_text}), "Old format is closed; use an own-footage bundle")
    links = q.get("affiliate_links", [])
    require(isinstance(links, list) and all(isinstance(x, str) and
            re.fullmatch(r"https://link\.coupang\.com/a/[A-Za-z0-9]+/?", x) for x in links),
            "Affiliate links must be approved Coupang partner short links")
    ai = q.get("ai_generated", False)
    require(isinstance(ai, bool) and (not ai or q.get("ai_character_only") is True),
            "Only the disclosed existing AI avatar is allowed")
    raw = (src / "caption.txt").read_text(encoding="utf-8").strip()
    if v3:
        plan = read_json(src / "editorial.json")
        if mode == "scheduled":
            if growth_format:
                editorial.check_growth(plan, slot, growth_format)
            else:
                editorial.check_one_a_day(plan, slot)
        elif editorial.one_a_day(a.date().isoformat()):
            editorial.check_photo_origins(plan)
        naver = editorial.review(plan, raw, links, slot.date())
        privacy.check_text(*(t["title"] for t in topics), *(t["alt"] for t in topics))
        privacy.check_cards(src, plan, CARDS)
        if companion and companion["product_verified"]:
            require(any(x.get("featured") and x["kind"] != "free" for x in plan.get("inventory", [])), "Verify product")
        if naver:
            raw = raw.replace(editorial.NAVER + "\n", "", 1)
            if companion:
                prefix = (DISCLOSURE + "\n" if links else "") + editorial.NAVER
                require(companion["product_verified"] and all((src / f).read_text(encoding="utf-8").startswith(prefix)
                        for f in ("threads.txt", "threads-reply.txt")), "Naver disclosure required")
    cap = caption_fields(raw, bool(links), ai)
    p = {
        "slot": slot_text, "approved": True, "ai_generated": ai, "feed_format": "carousel",
        "slides": [{"type": "prebuilt", "image": f"out/{n}", "alt": t["alt"]} for n, t in zip(CARDS, topics)],
        "reel": {"enabled": True, "prebuilt": True, "as": "reels", "share_to_feed": False},
        "caption": cap, "threads": {"enabled": False},
        "coupang": {"enabled": bool(links), "items": [{"link": x} for x in links]},
        "handoff": {"schema": 1, "content_id": cid, "mode": mode}
    }
    if growth_format:
        p["growth_format"] = growth_format
        p["feed_format"] = "reel_only" if growth_format == "reel" else "carousel"
        p["reel"]["enabled"] = growth_format == "reel"
        p["short_form"] = growth_format == "reel" and plan.get("short_form") is True
    if v3:
        p["editorial_category"] = plan["category"]
        p["long_form"] = bool(plan.get("long_form"))
    if companion is not None:
        data = dict(companion, body=(src / "threads.txt").read_text(encoding="utf-8").strip(),
                    reply=(src / "threads-reply.txt").read_text(encoding="utf-8").strip()
                    if companion["product_verified"] else "")
        check_companion(data, src / THREAD_IMAGE, {q["sha256"][x] for x in CARDS}, bool(links))
        if v3:
            privacy.check_text(data["body"], data["alt"], data["reply"])
            with Image.open(src / THREAD_IMAGE) as im:
                require(not privacy.faces(im) or privacy.faces_allowed(plan, 0),
                        "Threads 사진에 얼굴이 보입니다. 얼굴을 모자이크하세요.")
        p["threads_companion"] = data
    return q, p


OWN_REEL = {"enabled": True, "prebuilt": True, "as": "reels", "share_to_feed": True}
OWN_FORMATS = {"reel": "reel_only", "carousel": "carousel"}


def own_public(fmt):
    return (["reel.mp4"] if fmt == "reel" else CARDS) + ["caption.txt", THREAD_IMAGE]


def check_prepared(src, plan, slot, alt="확인용"):
    """Every check that needs neither the owner's approval nor the posting day."""
    raw = (src / "caption.txt").read_text(encoding="utf-8").strip()
    links = ownmedia.affiliate_links(plan)
    require(all(re.fullmatch(r"https://link\.coupang\.com/a/[A-Za-z0-9]+/?", x) for x in links),
            "Affiliate links must be approved Coupang partner short links")
    naver = ownmedia.review(plan, raw, links, slot)
    reply = src / "threads-reply.txt"
    data = {"alt": alt, "product_verified": reply.exists(),
            "body": (src / "threads.txt").read_text(encoding="utf-8").strip(),
            "reply": reply.read_text(encoding="utf-8").strip() if reply.exists() else ""}
    if data["reply"]:
        require(any(x.get("featured") and x["kind"] != "free" for x in plan.get("inventory", [])), "Verify product")
    if naver:
        prefix = (DISCLOSURE + "\n" if links else "") + editorial.NAVER
        require(data["body"].startswith(prefix) and data["reply"].startswith(prefix), "Naver disclosure required")
        raw = raw.replace(editorial.NAVER + "\n", "", 1)
    caption = caption_fields(raw, bool(links), False)
    cards = CARDS if plan["format"] == "carousel" else []
    check_companion(data, src / THREAD_IMAGE, {digest(src / n) for n in cards}, bool(links))
    privacy.check_text(data["body"], data["alt"], data["reply"])
    ownmedia.check_files(src, plan)
    return caption, links, data


def validate_own(src, now):
    """Schema 2: one reel or one carousel, shot by the owner and approved for this week."""
    q = read_json(src / REQUEST)
    cid, fmt = q.get("content_id", ""), q.get("format")
    require(isinstance(cid, str) and ID_RE.fullmatch(cid) and src.name == cid, "Invalid or mismatched content_id")
    require(q.get("mode") == "scheduled", "Own-footage bundles are scheduled only")
    slot = pipeline.slot_time({"slot": q.get("slot"), "handoff": {"schema": 2}})
    require(C.own_started(slot.date().isoformat()), "Own-footage schedule not started")
    names = ownmedia.bundle_names(src, fmt)
    facts = src / "fact-check.json"
    hashed = q.get("sha256")
    require(isinstance(hashed, dict) and set(hashed) - {facts.name} == set(names), "Every bundle file must be hashed")
    for name, value in hashed.items():
        regular(src / name)
        require(digest(src / name) == value, f"Approved bytes changed: {name}")
    plan = read_json(src / "editorial.json")
    require(plan.get("format") == fmt, "Format and record disagree")

    root = src.parents[1]
    week = root / "approvals" / f"{ownmedia.week_of(slot.date())}.json"
    approved_at = ownmedia.check_weekly(read_json(week) if week.is_file() else None, cid,
                                        ownmedia.bundle_digest(src, names), slot)
    require(parse_time(q["approved_at"]) == approved_at, "Request and weekly approval disagree")
    check_window("scheduled", approved_at, slot, now)

    companion = q.get("threads_companion")
    require(isinstance(companion, dict) and set(companion) == {"alt", "product_verified"} and
            companion["product_verified"] is ("threads-reply.txt" in names), "Invalid approved Threads companion")
    caption, links, data = check_prepared(src, plan, slot, companion["alt"])
    require(q.get("affiliate_links") == links, "Request and record disagree about affiliate links")
    ownmedia.check_facts_today(plan, read_json(facts) if facts.name in hashed else None, slot)
    others, stopped = {}, ownmedia.withdrawn_ids(root)
    for path in (root / "posts").glob(f"*/{REQUEST}"):
        if path.parent != src and path.parent.name not in stopped and read_json(path).get("schema") == 2:
            others[path.parent.name] = read_json(path.parent / "editorial.json")
    ownmedia.check_reuse(cid, plan, others)

    title, alts = q.get("title"), q.get("alts")
    require(isinstance(title, str) and title.strip(), "Title required")
    require(isinstance(alts, list) and len(alts) == (0 if fmt == "reel" else 5) and
            all(isinstance(x, str) and 0 < len(x.strip()) <= 1000 for x in alts), "Five ALT texts for a carousel only")
    privacy.check_text(title, *alts)
    return q, {
        "slot": q["slot"], "approved": True, "ai_generated": False, "feed_format": OWN_FORMATS[fmt],
        "pillar": plan["pillar"],
        "slides": [{"type": "prebuilt", "image": f"out/{n}", "alt": a.strip()} for n, a in zip(CARDS, alts)],
        "reel": dict(OWN_REEL) if fmt == "reel" else {"enabled": False},
        "caption": caption, "threads": {"enabled": False},
        "coupang": {"enabled": bool(links), "items": [{"link": x} for x in links]},
        "handoff": {"schema": 2, "content_id": cid, "mode": "scheduled"}, "threads_companion": data,
    }


def check_own_media(folder, fmt):
    out = folder / "out"
    if fmt == "reel":
        ownmedia.check_reel(out / "reel.mp4")
    else:
        for name in CARDS:
            ownmedia.check_image(out / name)
    ownmedia.check_image(out / THREAD_IMAGE, {(1080, 1080), (1080, 1350)})
    problems = pipeline.check(folder)
    require(not problems, "Package check failed: " + "; ".join(problems))


def check_own_duplicates(q, root):
    """Compare with everything already in the public repository, old bundles included."""
    title, media = normalized(q["title"]), {q["sha256"][n] for n in own_public(q["format"]) if n != "caption.txt"}
    caption = q["caption_text"]
    for other in (root / "content").glob("*"):
        if (other / WITHDRAWN).exists():
            continue  # never published, so a corrected bundle may take its place
        if (other / MARKER).is_file():
            previous = read_json(other / MARKER)
            require(old_format_closed(previous) or previous.get("mode") != "scheduled"
                    or previous.get("slot") != q["slot"], "Existing scheduled slot; do not duplicate")
            require(title not in {normalized(x) for x in previous.get("topics", [])}, "Existing topic title; hold")
        cap = other / "out" / "caption.txt"
        require(not cap.is_file() or normalized(cap.read_text(encoding="utf-8")) != caption, "Existing caption; hold")
        for path in [*(other / "out").glob("*.jpg"), *(other / "out").glob("reel.mp4")]:
            require(digest(path) not in media, "Existing card bytes; hold")


def stage_own(src, root, now):
    q, post = validate_own(src, now)
    dest = root / "content" / ("gpt-" + q["content_id"])
    if dest.exists():
        require(read_json(dest / MARKER).get("source_request_sha256") == digest(src / REQUEST),
                "Existing content_id conflicts")
        verify(dest, now, check_expiry=False)
        return False
    state_file = root / "state" / "published.json"
    require(not state_file.exists() or dest.name not in read_json(state_file), "Existing publication state; hold")
    check_own_duplicates({**q, "caption_text": normalized((src / "caption.txt").read_text(encoding="utf-8"))}, root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        temp = Path(tmp) / dest.name
        (temp / "out").mkdir(parents=True)
        assets = own_public(q["format"])
        for name in assets:
            shutil.copyfile(src / name, temp / "out" / name)
        dump(temp / "post.json", post)
        check_own_media(temp, q["format"])
        files = {f"out/{n}": digest(temp / "out" / n) for n in assets}
        files["post.json"] = digest(temp / "post.json")
        dump(temp / MARKER, {
            "schema": 2, "content_id": q["content_id"], "format": q["format"], "mode": "scheduled",
            "approved_at": q["approved_at"], "slot": q["slot"], "source_request_sha256": digest(src / REQUEST),
            "topics": [q["title"].strip()], "sha256": files})
        temp.rename(dest)
    return True


def sync(source_root, root, now):
    """Bring every open schema 2 request and withdrawal across. Returns the number of problems.

    Works from the whole repository because GitHub may cancel a waiting run.
    """
    state_file = root / "state" / "published.json"
    state = read_json(state_file) if state_file.exists() else {}
    stopped, failed = ownmedia.withdrawn_ids(source_root), 0
    for path in sorted((source_root / "posts").glob(f"*/{REQUEST}")):
        name = path.parent.name
        try:
            q = read_json(path)
            if q.get("schema") != 2:
                continue
            slot = datetime.strptime(q["slot"], "%Y-%m-%d %H:%M").replace(tzinfo=C.KST)
            if now >= slot + timedelta(hours=3):
                continue
            dest = root / "content" / f"gpt-{name}"
            mark = dest / WITHDRAWN
            if name in stopped:
                if any(state.get(dest.name, {}).values()):
                    raise ValueError("Withdrawn after publishing; the post stays up until the owner asks to delete it")
                if dest.is_dir() and not mark.exists():
                    dump(mark, {"withdrawn": True})
                print(f"{name}: withdrawn")
                continue
            mark.unlink(missing_ok=True)
            if dest.is_dir() and read_json(dest / MARKER).get("source_request_sha256") == digest(path):
                continue
            stage(path.parent, root, now)
            print(f"{name}: staged")
        except Exception as e:
            print(f"::error::{name}: not transferred ({type(e).__name__})" + (f" {e}" if isinstance(e, ValueError) else ""))
            failed += 1
    return failed


def verify_own(folder, m, now, check_expiry):
    cid, fmt = m.get("content_id", ""), m.get("format")
    require(ID_RE.fullmatch(cid) and folder.name == "gpt-" + cid and fmt in OWN_FORMATS and m["mode"] == "scheduled",
            "Invalid handoff marker")
    assets = own_public(fmt)
    require(set(m["sha256"]) == {"post.json", *(f"out/{n}" for n in assets)}, "Bad public file manifest")
    require({x.name for x in (folder / "out").iterdir()} == set(assets), "Unexpected public media")
    for name, value in m["sha256"].items():
        regular(folder / name)
        require(digest(folder / name) == value, f"Public bundle changed: {name}")
    p = pipeline.load_post(folder)
    # Owner-shot reels go on the grid by default; the owner may direct a
    # single bundle off the grid (share_to_feed False) before its slot.
    reel_ok = (p.get("reel") in (OWN_REEL, {**OWN_REEL, "share_to_feed": False})
               if fmt == "reel" else p.get("reel") == {"enabled": False})
    require(p.get("approved") is True and p.get("handoff") == {"schema": 2, "content_id": cid, "mode": "scheduled"}
            and p.get("threads") == {"enabled": False} and p.get("feed_format") == OWN_FORMATS[fmt]
            and reel_ok
            and not p.get("story", {}).get("enabled") and p["slot"] == m["slot"],
            "Unsafe or inconsistent publication settings")
    check_companion(p["threads_companion"], folder / "out" / THREAD_IMAGE,
                    {m["sha256"]["out/" + n] for n in assets if n in CARDS}, p["coupang"]["enabled"])
    if check_expiry:
        check_window("scheduled", parse_time(m["approved_at"]), pipeline.slot_time(p), now)
    check_own_media(folder, fmt)
    return m, p


def check_media(folder):
    out = folder / "out"
    sizes = set()
    for n in CARDS:
        with Image.open(out / n) as im:
            require(im.format == "JPEG" and im.size in {(1080, 1080), (1080, 1350)}, f"Bad card format: {n}")
            sizes.add(im.size)
            im.verify()
    require(len(sizes) == 1, "Mixed card aspect ratios")
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=codec_name,width,height",
                            "-of", "json", str(out / "reel.mp4")],
                           check=True, capture_output=True, text=True)
    streams = json.loads(probe.stdout).get("streams", [])
    require(len(streams) == 1 and streams[0].get("codec_name") == "h264" and
            (streams[0].get("width"), streams[0].get("height")) == (1080, 1920), "Reel must be H.264, 1080x1920")
    post = pipeline.load_post(folder)
    if "editorial_category" in post:
        if post.get("growth_format") == "reel" and post.get("short_form") is True:
            editorial.audit(out, post["long_form"], short_form=True)
        else:
            editorial.audit(out, post["long_form"])
    problems = pipeline.check(folder)
    require(not problems, "Package check failed: " + "; ".join(problems))


def withdrawn_replacement(src, q, root, state):
    """Allow only a new reviewed approval for the exact withdrawn, unattempted slot.

    Never remove the old marker or exempt its media from duplicate checks.
    A private resubmission that was never delivered still has no slot to release.
    """
    cid = q.get("resubmit_of")
    if cid is None:
        return None
    require(isinstance(cid, str) and ID_RE.fullmatch(cid) and cid != q["content_id"],
            "Invalid resubmit_of")
    require(q.get("mode") == "scheduled", "Replacement must be scheduled")
    old_source = src.parent / cid / REQUEST
    regular(old_source)
    old_q = read_json(old_source)
    require(old_q.get("content_id") == cid and old_q.get("mode") == "scheduled"
            and old_q.get("slot") == q["slot"], "Replacement must retain the approved slot")
    old_dest = root / "content" / ("gpt-" + cid)
    if not old_dest.exists():
        return None
    regular(old_dest / MARKER)
    regular(old_dest / WITHDRAWN)
    old = read_json(old_dest / MARKER)
    require(old.get("schema") == 1 and old.get("content_id") == cid
            and old.get("mode") == "scheduled" and old.get("slot") == q["slot"]
            and old.get("source_request_sha256") == digest(old_source)
            and read_json(old_dest / WITHDRAWN).get("withdrawn") is True,
            "Prior approval must have been explicitly withdrawn")
    require(old_dest.name not in state and not any(
        path.name == old_dest.name + ".json"
        for path in (root / "state").glob("*/*")
    ), "Prior publication or attempt exists; reconcile before replacement")
    return old_dest


def stage(src, root=C.ROOT, now=None):
    now = now or datetime.now(C.KST)
    regular(src / REQUEST)
    if read_json(src / REQUEST).get("schema") == 2:
        return stage_own(src, root, now)
    q, post = validate_source(src, now)
    dest = root / "content" / ("gpt-" + q["content_id"])
    # Existing approved packages are immutable. Never delete or replace media/state.
    if dest.exists():
        marker = read_json(dest / MARKER)
        require(marker.get("source_request_sha256") == digest(src / REQUEST), "Existing content_id conflicts")
        verify(dest, now, check_expiry=False)
        return False
    if "editorial_category" in post:
        previous_folders = (manifest.parent / "out" for manifest in (root / "content").glob("gpt-*/post.json")
                            if "editorial_category" in read_json(manifest))
        editorial.check_card_photos(src, previous_folders)
        if editorial.one_a_day(post["slot"][:10]):
            # Only compare private records for already delivered packages;
            # a rejected, undelivered draft may legitimately be corrected.
            previous_plans = []
            for manifest in src.parent.glob("*/editorial.json"):
                if manifest.parent == src:
                    continue
                delivered = root / "content" / ("gpt-" + manifest.parent.name) / MARKER
                request = manifest.parent / REQUEST
                if delivered.is_file() and request.is_file():
                    marker = read_json(delivered)
                    if marker.get("source_request_sha256") == digest(request):
                        previous_plans.append(read_json(manifest))
            editorial.check_photo_origins(read_json(src / "editorial.json"), previous_plans)
    state_file = root / "state" / "published.json"
    state = read_json(state_file) if state_file.exists() else {}
    require(dest.name not in state, "Existing publication state; hold")
    replaced = withdrawn_replacement(src, q, root, state)
    existing_titles = set()
    new_images = {q["sha256"][n] for n in CARDS}
    new_caption = normalized((src / "caption.txt").read_text(encoding="utf-8"))
    for other in (root / "content").glob("*"):
        if not other.is_dir():
            continue
        if (other / MARKER).is_file():
            previous = read_json(other / MARKER)
            if other != replaced and q["mode"] == previous.get("mode") == "scheduled":
                require(previous.get("slot") != post["slot"], "Existing scheduled slot; do not duplicate")
            existing_titles.update(normalized(x) for x in previous.get("topics", []))
        cap = other / "out" / "caption.txt"
        if cap.is_file():
            require(normalized(cap.read_text(encoding="utf-8")) != new_caption, "Existing caption; hold")
        for img in (other / "out").glob("slide_*.jpg"):
            require(digest(img) not in new_images, "Existing card bytes; hold")
    require(not existing_titles.intersection(normalized(t["title"]) for t in q["topics"]), "Existing topic title; hold")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        temp = Path(tmp) / dest.name
        (temp / "out").mkdir(parents=True)
        assets = PUBLIC + ([THREAD_IMAGE] if "threads_companion" in post else [])
        for name in assets:
            shutil.copyfile(src / name, temp / "out" / name)
        dump(temp / "post.json", post)
        check_media(temp)
        files = {f"out/{n}": digest(temp / "out" / n) for n in assets}
        files["post.json"] = digest(temp / "post.json")
        dump(temp / MARKER, {
            "schema": 1, "content_id": q["content_id"], "mode": q["mode"],
            "approved_at": q["approved_at"], "slot": post["slot"],
            "source_request_sha256": digest(src / REQUEST),
            "topics": [t["title"] for t in q["topics"]], "sha256": files,
            **({"growth_format": q["growth_format"]} if q.get("growth_format") else {})
        })
        temp.rename(dest)
    return True


def immediate_cards(out):
    names = sorted(p.name for p in out.glob("slide_*.jpg"))
    require(IMMEDIATE_MIN_CARDS <= len(names) <= C.IG_CAROUSEL_MAX,
            "Immediate carousel needs 2-10 cards")
    require(names == [f"slide_{i:02d}.jpg" for i in range(1, len(names) + 1)],
            "Card numbering mismatch")
    return names


def verify_immediate_carousel(folder, m, now, check_expiry=True):
    """Schema 3: owner-requested immediate carousel with its own card count and no reel."""
    cid = m.get("content_id", "")
    require(m.get("schema") == IMMEDIATE_CAROUSEL_SCHEMA and ID_RE.fullmatch(cid)
            and folder.name == "gpt-" + cid and m.get("mode") == "immediate",
            "Invalid immediate-carousel marker")
    out = folder / "out"
    cards = immediate_cards(out)
    assets = [*cards, "caption.txt", THREAD_IMAGE]
    require(set(m.get("sha256", {})) == {"post.json", *(f"out/{n}" for n in assets)},
            "Bad immediate-carousel manifest")
    for name, value in m["sha256"].items():
        regular(folder / name)
        require(digest(folder / name) == value, f"Public bundle changed: {name}")
    require({p.name for p in out.iterdir()} == set(assets), "Unexpected public media")
    p = pipeline.load_post(folder)
    require(p.get("approved") is True
            and p.get("handoff") == {"schema": IMMEDIATE_CAROUSEL_SCHEMA, "content_id": cid,
                                      "mode": "immediate"}
            and p.get("threads") == {"enabled": False} and p.get("feed_format") == "carousel"
            and p.get("reel") == {"enabled": False} and not p.get("story", {}).get("enabled")
            and p.get("coupang") == {"enabled": False, "items": []}
            and p.get("slot") == m.get("slot")
            and [s.get("image") for s in p.get("slides", [])] == [f"out/{n}" for n in cards],
            "Unsafe or inconsistent publication settings")
    sizes = set()
    for name in cards:
        with Image.open(out / name) as im:
            require(im.format == "JPEG" and im.size in C.FEED_SIZES, f"Bad card format: {name}")
            sizes.add(im.size)
            im.verify()
        require(not image_metadata_report(out / name), f"{name}: metadata remains")
    require(len(sizes) == 1, "Mixed card aspect ratios")
    alts = [s.get("alt") or "" for s in p["slides"]]
    for a in alts:
        if a.strip():
            check_alt(a)
    raw = (out / "caption.txt").read_text(encoding="utf-8").strip()
    cap = caption_fields(raw, False, False)
    require(p.get("caption") == cap, "Caption and file disagree")
    build_ig_caption(cap, False)
    companion = p.get("threads_companion")
    require(isinstance(companion, dict), "Threads companion required")
    check_companion(companion, out / THREAD_IMAGE, {m["sha256"]["out/" + n] for n in cards}, False)
    privacy.check_text(raw, *alts, companion["body"], companion["alt"], companion["reply"])
    if check_expiry:
        check_window("immediate", parse_time(m["approved_at"]), pipeline.slot_time(p), now)
    return m, p


def verify(folder, now, check_expiry=True):
    regular(folder / MARKER)
    m = read_json(folder / MARKER)
    if m.get("schema") == IMMEDIATE_CAROUSEL_SCHEMA:
        return verify_immediate_carousel(folder, m, now, check_expiry)
    if m.get("schema") == 2:
        return verify_own(folder, m, now, check_expiry)
    cid = m.get("content_id", "")
    require(m.get("schema") == 1 and ID_RE.fullmatch(cid) and folder.name == "gpt-" + cid,
            "Invalid handoff marker")
    assets = list(PUBLIC)
    if "out/" + THREAD_IMAGE in m["sha256"]:
        assets.append(THREAD_IMAGE)
    expected = {"post.json", *(f"out/{n}" for n in assets)}
    require(set(m["sha256"]) == expected, "Bad public file manifest")
    for n, value in m["sha256"].items():
        regular(folder / n)
        require(digest(folder / n) == value, f"Public bundle changed: {n}")
    p = pipeline.load_post(folder)
    growth_format = m.get("growth_format")
    require(growth_format == p.get("growth_format"), "Growth manifest mismatch")
    if growth_format is not None:
        require(growth_format in {"reel", "carousel"} and m["mode"] == "scheduled"
                and growth_format == editorial.growth_format_for(m["slot"]), "Invalid growth format or slot")
    require(p.get("approved") is True and p.get("handoff") == {"schema": 1, "content_id": cid, "mode": m["mode"]}
            and p.get("threads") == {"enabled": False} and p.get("feed_format") == ("reel_only" if growth_format == "reel" else "carousel")
            and p.get("reel") == {"enabled": growth_format != "carousel", "prebuilt": True, "as": "reels", "share_to_feed": False}
            and not p.get("story", {}).get("enabled") and p["slot"] == m["slot"], "Unsafe or inconsistent publication settings")
    require(("threads_companion" in p) == (THREAD_IMAGE in assets), "Threads manifest mismatch")
    if "threads_companion" in p:
        require(m["mode"] in {"scheduled", "immediate"} and m["slot"][11:] in C.upload_slots_for(m["slot"][:10]),
                "Invalid companion mode or slot")
        check_companion(p["threads_companion"], folder / "out" / THREAD_IMAGE,
                        {m["sha256"]["out/" + x] for x in CARDS}, p["coupang"]["enabled"])
    require(set(x.name for x in (folder / "out").iterdir()) == set(assets), "Unexpected public media")
    if check_expiry:
        check_window(m["mode"], parse_time(m["approved_at"]), pipeline.slot_time(p), now)
    check_media(folder)
    return m, p


def git(*args):
    return subprocess.run(["git", *args], cwd=C.ROOT, check=True, capture_output=True, text=True).stdout.strip()


def changed_markers(before, after):
    # Only additions, not modified approvals; no history-wide scan on a zero SHA.
    require(re.fullmatch(r"[0-9a-f]{40}", before) and before != "0" * 40 and
            re.fullmatch(r"[0-9a-f]{40}", after), "Invalid or initial push range; review manually")
    names = git("diff", "--diff-filter=A", "--name-only", before, after).splitlines()
    return [C.ROOT / n.rsplit("/", 1)[0] for n in names
            if re.fullmatch(r"content/gpt-\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]{0,79}/handoff\.json", n)]


def journal(folder, marker, *, reel_container=None):
    directory = "reel_recovery_attempts" if reel_container else "handoff_attempts"
    path = C.ROOT / "state" / directory / f"{folder.name}.json"
    require(not path.exists(), "Previous attempt is unresolved; reconcile account and state, no automatic retry")
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"content_id": marker["content_id"], "request_sha256": marker["source_request_sha256"],
              "started_at": datetime.now(C.KST).isoformat()}
    if reel_container:
        record["reel_container"] = reel_container
    dump(path, record)
    rel = path.relative_to(C.ROOT).as_posix()
    git("add", "--", rel)
    git("commit", "-m", f"Record handoff attempt: {folder.name}", "--", rel)
    # Fail closed if concurrent source staging changed main. No API POST before durable journal.
    git("push", "origin", "HEAD:main")


def recover_reel(folder, marker, post, state, ig, settings):
    original = read_json(C.ROOT / "state" / "handoff_attempts" / f"{folder.name}.json")
    require(original["content_id"] == marker["content_id"] and
            original["request_sha256"] == marker["source_request_sha256"], "Original attempt mismatch")
    started = parse_time(original["started_at"])
    caption = (folder / "out" / "caption.txt").read_text(encoding="utf-8").strip()
    row = state[folder.name]
    params = {"fields": "id,caption,media_type,media_product_type,timestamp", "limit": 50}
    feed, reels, cursors = set(), set(), set()
    while True:
        page = ig._req("GET", f"{settings.ig_user_id}/media", params)
        media = page.get("data")
        require(isinstance(media, list), "Account media unavailable")
        times = []
        for item in media:
            timestamp = parse_time(item["timestamp"])
            times.append(timestamp)
            if timestamp < started or (item.get("caption") or "").strip() != caption:
                continue
            kind = (item.get("media_type"), item.get("media_product_type"))
            if kind == ("CAROUSEL_ALBUM", "FEED"):
                feed.add(item["id"])
            elif kind == ("VIDEO", "REELS"):
                reels.add(item["id"])
        paging = page.get("paging", {})
        if not paging.get("next") or (times and min(times) < started):
            break
        cursor = paging.get("cursors", {}).get("after")
        require(cursor and cursor not in cursors, "Incomplete account media listing")
        cursors.add(cursor)
        params = {**params, "after": cursor}
    require(feed == {row["ig_carousel"]} and len(reels) <= 1, "Carousel or reel could not be reconciled")
    if reels:
        row["ig_reel"] = reels.pop()
        row.pop("_ig_reel_publish_pending", None)
        pipeline._save_state(state)
    else:
        attempt = C.ROOT / "state" / "reel_recovery_attempts" / f"{folder.name}.json"
        require(not attempt.exists() and not row.get("_ig_reel_publish_pending"),
                "Previous reel publish request needs read-only reconciliation")
        if row.get("_ig_reel_container"):
            status = ig._req("GET", row["_ig_reel_container"], {"fields": "status_code"}).get("status_code")
            require(status in {"IN_PROGRESS", "FINISHED", "ERROR", "EXPIRED"}, "Unresolved reel container")
            if status in {"ERROR", "EXPIRED"}:
                del row["_ig_reel_container"]
                pipeline._save_state(state)
        pipeline.publish_reel(folder, post, caption, ig, MediaHost(settings, False), state,
                              before_publish=lambda rid: journal(folder, marker, reel_container=rid))
    print(f"{folder.name}: carousel={row['ig_carousel']} reel={row['ig_reel']}")


def publish_companion(folder, post, settings):
    """One attempt per immutable handoff. A missing account or uncertain result never retries IG."""
    if "threads_companion" not in post:
        return
    require(not threads_policy.PAUSED and settings.threads_token and settings.threads_user_id,
            "Threads account not connected; Instagram completed, Threads held")
    state = pipeline._state()
    done = state[folder.name]
    require(all(done.get(k) for k in required_ids(post)) and
            not any(k in done for k in ("threads", "threads_reply", "_threads_pending", "_threads_reply_pending")),
            "Reconcile existing publication before Threads")
    data = post["threads_companion"]
    th = ThreadsClient(settings.threads_base, settings.threads_token, settings.threads_user_id, dry_run=False)
    me = th._req("GET", "me", {"fields": "id,username"})
    require(str(me.get("id")) == str(settings.threads_user_id) and me.get("username") == "migongmom_on_the_road",
            "Threads account mismatch")
    recent = th._req("GET", f"{th.uid}/threads", {"fields": "id,text", "limit": 25})
    require(isinstance(recent.get("data"), list) and not any(normalized(x.get("text") or "") ==
            normalized(data["body"]) for x in recent["data"]), "Missing or duplicate Threads history")
    url = MediaHost(settings, dry_run=False).url_for(folder / "out" / THREAD_IMAGE, THREAD_IMAGE)
    th.approved_companion = True

    def send(kind, creation):
        th.wait_ready(creation)
        key = "_" + kind + "_pending"
        done[key] = creation
        pipeline._save_state(state)
        rel = pipeline.STATE.relative_to(C.ROOT).as_posix()
        git("add", "--", rel)
        git("commit", "-m", f"Record {kind} publish attempt", "--", rel)
        git("push", "origin", "HEAD:main")
        result = th.publish(creation)
        require(result, "Missing Threads publication ID")
        done[kind] = result
        del done[key]
        pipeline._save_state(state)
        return result

    parent = send("threads", th.image_container(url, text=data["body"], alt_text=data["alt"]))
    if data["reply"]:
        send("threads_reply", th.reply_container(parent, data["reply"]))
    print(f"{folder.name}: threads={parent} reply={done.get('threads_reply', '-')}")


def publish(folder, live, now, allow_scheduled=False, *, allow_reel_recovery=False, publish_now=False):
    marker, post = verify(folder, now, check_expiry=False)
    state = pipeline._state()
    done = state.get(folder.name, {})
    if all(done.get(k) for k in required_ids(post)):
        if "threads_companion" in post:
            require(done.get("threads") and (not post["threads_companion"]["reply"] or done.get("threads_reply")),
                    "Instagram complete; reconcile missing Threads IDs without reposting")
        print(f"{folder.name}: already complete")
        return
    require(not old_format_closed(marker), "Old format is closed; use an own-footage bundle")
    require(not skip_reason(marker), f"Not published: {skip_reason(marker)}")
    require(not (folder / WITHDRAWN).exists(), "The owner has withdrawn this post")
    check_window(marker["mode"], parse_time(marker["approved_at"]), pipeline.slot_time(post), now)
    if marker["mode"] == "scheduled":
        # publish_now: the owner asked for this already-approved bundle to go up immediately
        # (manual dispatch --now). Everything else, including approval window, is unchanged.
        require(allow_scheduled and (publish_now or pipeline.slot_time(post) <= now), "Scheduled post not due")
    recover = marker.get("schema") == 1 and not marker.get("growth_format") and allow_reel_recovery and bool(done.get("ig_carousel")) and not done.get("ig_reel")
    require(not any(done.values()) or recover, "Partial or ambiguous prior publication; reconcile manually")
    if not live:
        print(f"{folder.name}: validated; no API call, no journal")
        return
    require(os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GITHUB_REF") == "refs/heads/main"
            and os.environ.get("LIVE_PUBLISH") == "yes", "Live handoff requires main GitHub Actions and LIVE_PUBLISH=yes")
    s = C.Settings()
    require(s.ig_token and s.ig_user_id, "Instagram Secrets missing")
    ig = InstagramClient(s.ig_base, s.ig_token, s.ig_user_id, dry_run=False)
    if recover:
        recover_reel(folder, marker, post, state, ig, s)
        publish_companion(folder, post, s)
        return
    require(not (C.ROOT / "state" / "handoff_attempts" / f"{folder.name}.json").exists(),
            "Previous attempt requires reconciliation")
    recent = ig._req("GET", f"{s.ig_user_id}/media", {"fields": "id,caption,media_type,media_product_type", "limit": 25})
    caption = normalized((folder / "out" / "caption.txt").read_text(encoding="utf-8"))
    require(isinstance(recent.get("data"), list), "Recent media response is unavailable")
    require(not any(normalized(x.get("caption") or "") == caption for x in recent["data"]),
            "Matching recent Instagram caption; reconcile before posting")
    journal(folder, marker)
    res = pipeline.publish_post(folder, s, dry_run=False, handoff_authorized=True)
    require(all(res.get(k) for k in required_ids(post)), "Missing Instagram publication IDs")
    print(f"{folder.name}: carousel={res.get('ig_carousel', '-')} reel={res.get('ig_reel', '-')}")
    publish_companion(folder, post, s)


def missed(root, now):
    """Bundles whose slot is open and that no run has attempted yet.

    GitHub may drop a scheduled run without a trace. A started attempt is never listed, so
    partial work still needs a person.
    """
    state_file = root / "state" / "published.json"
    state = read_json(state_file) if state_file.exists() else {}
    names = []
    for path in sorted((root / "content").glob(f"gpt-*/{MARKER}")):
        folder = path.parent
        try:
            marker, post = read_json(path), pipeline.load_post(folder)
            if marker["mode"] != "scheduled":
                continue
            slot = pipeline.slot_time(post)
            if (not slot <= now < slot + timedelta(hours=3) or skip_reason(marker) or (folder / WITHDRAWN).exists()
                    or (root / "state" / "handoff_attempts" / f"{folder.name}.json").exists()
                    or any(state.get(folder.name, {}).values())):
                continue
            if marker["slot"] != post["slot"] or marker["sha256"].get("post.json") != digest(folder / "post.json"):
                print(f"::warning::{folder.name}: edited after approval; publishing is held", file=sys.stderr)
                continue
        except Exception as e:
            print(f"::warning::{folder.name}: unreadable ({type(e).__name__})", file=sys.stderr)
            continue
        names.append(folder.name)
    return names


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("stage")
    st.add_argument("source", type=Path)
    sy = sub.add_parser("sync")
    sy.add_argument("source_root", type=Path)
    sub.add_parser("missed")
    for name in ("changes", "due", "one"):
        a = sub.add_parser(name)
        a.add_argument("--live", action="store_true")
        if name == "changes":
            a.add_argument("before")
            a.add_argument("after")
        if name == "one":
            a.add_argument("folder", type=Path)
            a.add_argument("--now", action="store_true",
                           help="소유자 지시로 승인된 예약 글 1건을 예약 시각 전에 지금 게시")
    args = p.parse_args(argv)
    if args.cmd == "stage":
        print("staged" if stage(args.source.resolve()) else "already staged; no change")
        return 0
    now = datetime.now(C.KST)
    if args.cmd == "sync":
        return int(bool(sync(args.source_root.resolve(), C.ROOT, now)))
    if args.cmd == "missed":
        print("\n".join(missed(C.ROOT, now)))
        return 0
    if args.cmd == "changes":
        folders = changed_markers(args.before, args.after)
    elif args.cmd == "one":
        folder = args.folder.resolve()
        require(folder.parent == C.ROOT / "content" and (folder / MARKER).is_file(), "Invalid handoff directory")
        folders = [folder]
    else:
        folders = sorted(x.parent for x in (C.ROOT / "content").glob("gpt-*/handoff.json"))
    due_count = 0
    failed = 0
    for folder in folders:
        try:
            marker = read_json(folder / MARKER)
            if args.cmd == "due" and marker["mode"] != "scheduled":
                continue
            if args.cmd in {"due", "changes"} and marker["mode"] == "scheduled":
                t = pipeline.slot_time(pipeline.load_post(folder))
                if not t <= now < t + timedelta(hours=3):
                    continue
                if skip_reason(marker):
                    print(f"{folder.name}: skipped: {skip_reason(marker)}")
                    continue
                if (folder / WITHDRAWN).exists():
                    print(f"{folder.name}: skipped: withdrawn by the owner")
                    continue
                due_count += 1
            # Only an explicitly dispatched folder or a manual rerun of a single
            # originating push may reconcile. Scheduled runs never retry partial work.
            explicit = (args.cmd == "one" or (args.cmd == "changes" and marker["mode"] == "immediate" and len(folders) == 1
                        and int(os.environ.get("GITHUB_RUN_ATTEMPT", "1")) > 1))
            # --now or an explicit manual workflow dispatch of this exact folder (post input)
            # means the owner asked for it to go up immediately.
            manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            publish(folder, args.live, now, allow_scheduled=True, allow_reel_recovery=explicit,
                    publish_now=(args.cmd == "one" and (bool(getattr(args, "now", False)) or manual)))
        except Exception as e:
            # Don't print request URLs, credentials, or private file content.
            print(f"{folder.name}: held ({type(e).__name__})")
            if isinstance(e, ValueError):
                print(str(e))
            failed += 1
    if (args.cmd == "due" and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
            and now.date().isoformat() >= C.SEVEN_SLOT_START and due_count == 0
            and not C.own_started(now.date().isoformat())
            and (now.date().isoformat() >= editorial.GROWTH_START or not editorial.one_a_day(now.date().isoformat()) or now.hour >= int(editorial.ONE_A_DAY_SLOT[:2]))):
        print("No received approval in the current publication window; check the source bridge.")
        return 1
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
