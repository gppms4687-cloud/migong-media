"""Rules for schema 2 bundles: only media the owner shot (2026-12-23 공주 결정).

A bundle is one reel or one five-card carousel, always with one Threads post.
editorial.json records where every shot came from. The answers are written by
the person who prepares the bundle; code can only refuse missing or bad ones.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

from . import config as C, editorial, privacy
from .editorial import need
from .metadata import image_metadata_report, video_metadata_report

CARDS = [f"slide_{i:02}.jpg" for i in range(1, 6)]
THREAD_IMAGE = "threads_01.jpg"
REEL_SECONDS = (7, 20)
CLIP_KEYS = {"clip_id", "kind", "shot_on", "owner_shot", "left_place", "shows_home_area", "memo"}
CLIP_ID = re.compile(r"\d{8}-\d{2}")
CARD_SIZE = (1080, 1350)


def asset_names(fmt: str, reply: bool = False) -> list[str]:
    need(fmt in ("reel", "carousel"), "형식은 reel 또는 carousel")
    media = ["reel.mp4"] if fmt == "reel" else list(CARDS)
    names = media + ["caption.txt", "threads.txt", THREAD_IMAGE, "CREDITS.md", "editorial.json"]
    return names + ["threads-reply.txt"] if reply else names


def bundle_digest(folder: Path, names: list[str]) -> str:
    """One hash for everything the owner looked at. Any later change breaks the approval."""
    total = hashlib.sha256()
    for name in sorted(names):
        with (folder / name).open("rb") as f:
            total.update(f"{name}:{hashlib.file_digest(f, 'sha256').hexdigest()}\n".encode())
    return total.hexdigest()


def bundle_names(folder: Path, fmt: str) -> list[str]:
    return asset_names(fmt, reply=(folder / "threads-reply.txt").exists())


def affiliate_links(plan: dict) -> list[str]:
    return [x["url"] for x in plan.get("inventory", []) if x.get("featured") and x.get("kind") == "coupang"]


def week_of(day: date) -> str:
    return (day - timedelta(days=day.weekday())).isoformat()


def withdrawn_ids(root: Path) -> set[str]:
    """Posts the owner approved and later stopped, from the private approvals folder."""
    found = set()
    for path in (root / "approvals").glob("*.json"):
        items = json.loads(path.read_text(encoding="utf-8")).get("items") or {}
        found |= {name for name, item in items.items() if item.get("withdrawn")}
    return found


def check_weekly(approval: dict | None, content_id: str, digest: str, slot: datetime) -> datetime:
    """The owner approved exactly these files for this day, before the slot. Returns the approval time."""
    need(isinstance(approval, dict) and approval.get("schema") == 1, "주간 승인 없음")
    need(approval.get("week") == week_of(slot.date()), "다른 주의 승인입니다")
    item = (approval.get("items") or {}).get(content_id)
    need(isinstance(item, dict), f"{content_id}: 대표가 승인하지 않은 게시물입니다")
    need(not item.get("withdrawn"), f"{content_id}: 대표가 게시를 취소했습니다")
    need(str(item.get("owner_words") or "").strip(), "대표가 한 말이 기록되지 않았습니다")
    need(item.get("digest") == digest, f"{content_id}: 승인 뒤 변경됐습니다. 다시 승인받으세요")
    need(content_id[:10] == slot.date().isoformat(), "승인받은 날짜와 게시 날짜가 다릅니다")
    approved_at = datetime.fromisoformat(item["approved_at"])
    need(approved_at.tzinfo is not None, "승인 시각에 시간대가 필요합니다")
    need(approved_at <= slot, f"{content_id}: 이미 지난 시각입니다. 올리지 않습니다")
    return approved_at.astimezone(C.KST)


def check_facts_today(plan: dict, check: dict | None, slot: datetime) -> None:
    """Prices, hours and featured products are looked up again on the posting day."""
    wanted = [(x["name"], x["url"], x["value"]) for x in plan["facts"]]
    wanted += [(x["name"], x["url"], None) for x in plan.get("inventory", []) if x.get("featured")]
    if not wanted:
        return
    message = "게시 당일 다시 확인한 기록(fact-check.json)이 필요합니다"
    need(isinstance(check, dict) and check.get("checked") == slot.date().isoformat(), message)
    seen = {(x.get("name"), x.get("url"), x.get("value")) for x in check.get("items", []) if x.get("unchanged") is True}
    for name, url, value in wanted:
        need((name, url, value) in seen, f"{message}: {name}")


def _check_clip(clip, day: date) -> None:
    need(isinstance(clip, dict) and set(clip) <= CLIP_KEYS, "외부 사진이나 모르는 항목은 쓸 수 없습니다")
    name = str(clip.get("clip_id", ""))
    need(CLIP_ID.fullmatch(name) and clip.get("kind") in ("video", "photo"), "촬영본 번호와 종류 확인")
    need(clip.get("owner_shot") is True, f"{name}: 대표가 직접 찍은 것만 쓸 수 있습니다")
    need(clip.get("left_place") is True, f"{name}: 그 장소를 떠난 뒤에만 올립니다")
    need(clip.get("shows_home_area") is False, f"{name}: 집 주변이 보이는 촬영본은 쓸 수 없습니다")
    need(isinstance(clip.get("memo"), str) and clip["memo"].strip(), f"{name}: 대표 메모 필요")
    need(date.fromisoformat(str(clip.get("shot_on"))) <= day, f"{name}: 촬영일 확인")


def _check_cards(plan, clips) -> None:
    cards = plan.get("cards")
    if plan["format"] == "reel":
        need(cards == [], "릴스 묶음에는 카드가 없어야 합니다")
        return
    need(isinstance(cards, list) and len(cards) == 5, "캐러셀은 카드 5장")
    need(all(isinstance(c, dict) and c.get("visual") in ("photo", "graphic") for c in cards), "카드 종류 확인")
    need(cards[0]["visual"] == "photo", "첫 장은 직접 찍은 사진")
    used = [c.get("clip_id") for c in cards if c["visual"] == "photo"]
    need(all(x in clips for x in used), "카드 사진의 촬영본 기록 필요")
    need(len(set(used)) == len(used), "한 캐러셀에서 같은 장면을 두 번 쓸 수 없습니다")


def _check_facts(facts) -> None:
    need(isinstance(facts, list), "facts 목록 필요")
    for x in facts:
        need(isinstance(x, dict), "사실 기록 확인")
        url = urlsplit(str(x.get("url", "")))
        need(str(x.get("name", "")).strip() and str(x.get("value", "")).strip()
             and url.scheme == "https" and url.hostname, "가격·운영시간은 공식 자료 주소가 필요합니다")


def review(plan: dict, caption: str, links: list, slot: datetime) -> bool:
    """Check the written record for the slot. Returns whether a Naver disclosure applies."""
    need(isinstance(plan, dict) and plan.get("schema") == 2, "새 방식 기록(schema 2) 필요")
    need(C.WEEK.get(slot.weekday()) == (plan.get("format"), plan.get("pillar")),
         f"주간표와 다릅니다: {slot:%Y-%m-%d}은 {C.WEEK.get(slot.weekday(), '쉬는 날')}")
    question = plan.get("question")
    need(isinstance(question, str) and question.strip() and "\n" not in question.strip(), "질문 한 줄 필요")
    media = plan.get("media")
    need(isinstance(media, list) and media, "촬영본 기록 필요")
    for clip in media:
        _check_clip(clip, slot.date())
    clips = {clip["clip_id"] for clip in media}
    need(len(clips) == len(media), "촬영본 번호 중복")
    need(plan["format"] != "reel" or any(x["kind"] == "video" for x in media), "릴스에는 직접 찍은 영상 필요")
    need(plan.get("threads_clip_id") in clips, "스레드 사진의 촬영본 기록 필요")
    _check_cards(plan, clips)
    _check_facts(plan.get("facts"))
    lines = plan.get("experience_lines")
    need(isinstance(lines, list) and all(isinstance(x, str) and x.strip() and any(x in m["memo"] for m in media)
                                         for x in lines), "메모에 없는 경험은 쓸 수 없습니다")
    privacy.check_text(caption, question)
    # The weekly approval freezes this record, so products may have been checked up to
    # seven days earlier. fact-check.json repeats the check on the posting day.
    return editorial.review_links(plan, editorial.review_caption(caption), links, slot.date(), fresh_days=7)


def _uses(plan) -> dict[str, set]:
    if plan["format"] == "reel":
        used = {"릴스": {x["clip_id"] for x in plan["media"] if x["kind"] == "video"}}
    else:
        used = {"캐러셀": {c["clip_id"] for c in plan["cards"] if c["visual"] == "photo"}}
    return {**used, "스레드": {plan["threads_clip_id"]}}


def check_reuse(content_id: str, plan: dict, others: dict[str, dict]) -> None:
    """One shot: at most one reel, one carousel and one Threads post."""
    mine = _uses(plan)
    for other_id, other in others.items():
        if other_id == content_id:
            continue
        theirs = _uses(other)
        for place, clips in mine.items():
            repeated = clips & theirs.get(place, set())
            need(not repeated, f"{', '.join(sorted(repeated))}: 이미 다른 {place}에 쓴 촬영본입니다 ({other_id})")


def check_image(path: Path, sizes=(CARD_SIZE,)) -> None:
    with Image.open(path) as im:
        need(im.format == "JPEG" and im.size in sizes, f"{path.name}: 규격 확인")
        need(not image_metadata_report(path), f"{path.name}: 촬영 정보가 남아 있습니다")
        need(not privacy.faces(im), f"{path.name}에 얼굴이 보입니다")


def check_reel(path: Path) -> None:
    lo, hi = REEL_SECONDS
    seconds = editorial.reel_seconds(path)
    need(lo - .05 <= seconds <= hi + .05, f"릴스는 {lo}~{hi}초 (지금 {seconds:.1f}초)")
    need(not video_metadata_report(path), f"{path.name}: 촬영 정보가 남아 있습니다")
    editorial.check_motion(path)
    need(privacy.clip_faces(path, every=0.5) == 0, "릴스에 얼굴이 보입니다")


def check_files(folder: Path, plan: dict) -> None:
    """Check the finished media itself, not what the record says about it."""
    privacy.check_text((folder / "threads.txt").read_text(encoding="utf-8"))
    if plan["format"] == "reel":
        check_reel(folder / "reel.mp4")
    else:
        paths = [folder / name for name in CARDS]
        for path in paths:
            check_image(path)
        need(len({p.read_bytes() for p in paths}) == 5, "같은 카드가 두 장 있습니다")
        photos = [(p, editorial.card_photo(p)) for p, c in zip(paths, plan["cards"]) if c["visual"] == "photo"]
        for i, (path, photo) in enumerate(photos):
            for other, previous in photos[:i]:
                need(not editorial.same_photo(photo, previous), f"같은 장면입니다: {other.name}, {path.name}")
    check_image(folder / THREAD_IMAGE, {CARD_SIZE, (1080, 1080)})
