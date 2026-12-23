"""게시물 1건 = content/<폴더>/post.json.

build   : 원본 메타데이터 제거 → 캐러셀/릴스 렌더링 → 캡션·스레드 본문 생성 → out/ 에 저장
check   : 규칙 검사 (크기, 장수, 캡션 4줄, 해시태그 3~5, ALT, 출처, 메타데이터 잔존 여부, 업로드 시간)
publish : approved=true 이고 예약 시간이 된 게시물만 인스타(캐러셀+릴스)·스레드에 게시
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image

from . import config as C
from . import editorial, threads_policy
from .api import ApiError, InstagramClient, ThreadsClient
from .captions import build_ig_caption, build_threads_text, check_alt
from .hosting import MediaHost
from .metadata import image_metadata_report, strip_image, video_metadata_report
from .extras import check_coupang, render_inpock_thumb, render_story, write_inpock_sheet
from .render import render_carousel, render_reel, reel_subtitles

log = logging.getLogger("insta_auto")
STATE = C.ROOT / "state" / "published.json"


def load_post(post_dir: Path) -> dict:
    return json.loads((post_dir / "post.json").read_text(encoding="utf-8"))


def slot_time(post: dict) -> datetime:
    dt = datetime.strptime(post["slot"], "%Y-%m-%d %H:%M").replace(tzinfo=C.KST)
    if (post.get("handoff") or {}).get("schema") == 2:
        if dt.weekday() not in C.WEEK or dt.strftime("%H:%M") != C.OWN_SLOT_KST:
            raise ValueError(f"새 방식은 월~토 {C.OWN_SLOT_KST}에만 올립니다: {post['slot']}")
        return dt
    # Keep past manifests readable without admitting old times for new requests.
    legacy = dt.strftime("%Y-%m-%d %H:%M") <= "2026-12-09 13:30" and dt.strftime("%H:%M") in C.LEGACY_SLOTS_KST
    slots = C.upload_slots_for(dt.date().isoformat())
    if not legacy and dt.strftime("%H:%M") not in slots:
        raise ValueError(f"업로드 시간은 {slots} 중 하나여야 합니다: {post['slot']}")
    return dt


# ── build ────────────────────────────────────────────────
def build(post_dir: Path) -> Path:
    post = load_post(post_dir)
    out = post_dir / "out"
    clean = out / "clean_src"
    # 1) 원본 사진의 EXIF/XMP/ICC/GPS 제거본을 만들어 그것만 사용
    for index, s in enumerate(post["slides"],1):
        if s.get("image"):
            src = post_dir / s["image"]
            dst = clean / f"source_{index:02}.jpg"
            strip_image(src, dst)
            s["image"] = str(dst.relative_to(post_dir))
            if "editorial" in post:
                # 사용 조건이 확인되지 않은 사진은 얼굴만 모자이크해 카드와 릴스에 쓴다.
                from . import privacy
                if privacy.clean_photo(dst, post["editorial"], index):
                    log.info("슬라이드 %d 사진의 얼굴을 모자이크했습니다.", index)
        if s.get("clip") and "editorial" in post:
            from . import privacy
            if not privacy.faces_allowed(post["editorial"], index):
                privacy.need(privacy.clip_faces(post_dir / s["clip"]) == 0,
                             f"{index}번 영상에 얼굴이 보입니다. 사용 조건을 확인하거나 사진으로 바꾸세요.")
    if post.get("slot","") >= "2026-12-11" and "editorial" not in post:
        raise ValueError("신규 제작은 editorial 검수표 필요")
    # 2) 캐러셀
    slides = render_carousel(post, post_dir, out)
    # 3) 릴스 (같은 주제, 번호 자막)
    reel_cfg = post.get("reel", {})
    if reel_cfg.get("enabled", True):
        if "editorial" in post:
            from .studio import reel
            reel(post, post_dir, out / "reel.mp4")
        else:
            render_reel(slides, reel_subtitles(post), out / "reel.mp4", reel_cfg.get("seconds_per_slide", 3.0))
    # 3-1) 스토리 9:16 (선택)
    if post.get("story", {}).get("enabled"):
        render_story(slides[0], out / "story.jpg", post["story"].get("text"))
    # 4) 글
    coupang = post.get("coupang", {}).get("enabled", False)
    if coupang:  # 인포크 수동 등록용 900x900 썸네일 + 체크리스트
        items = post["coupang"].get("items") or []
        thumbs = [render_inpock_thumb(post_dir / it["image"], out / f"inpock_{i + 1}.jpg")
                  for i, it in enumerate(items) if it.get("image")]
        write_inpock_sheet(post, out, thumbs)
    cap = dict(post["caption"])
    if post.get("ai_generated"):
        cap["hook"] = "AI 가상인물 포함 게시물\n" + cap["hook"]
    if "editorial" in post:
        plan = post["editorial"]
        from .studio import inventory_sheet
        inventory_sheet(plan, post_dir, out)
        if any(x.get("featured") and x["kind"] == "naver" for x in plan.get("inventory", [])):
            cap["hook"] = editorial.NAVER + "\n" + cap["hook"]
        (out/"editorial.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "caption.txt").write_text(build_ig_caption(cap, coupang), encoding="utf-8")
    if threads_policy.enabled(post):
        text, topic = build_threads_text(post["threads"], coupang)
        (out / "threads.txt").write_text(text + f"\n\n[topic_tag: {topic}]", encoding="utf-8")
    log.info("빌드 완료: %s", out)
    return out


# ── check ────────────────────────────────────────────────
def check(post_dir: Path) -> list[str]:
    """문제 목록 반환 (빈 리스트면 통과). 육안 검수는 사람이 out/ 폴더를 열어 직접 한다."""
    post = load_post(post_dir)
    out = post_dir / "out"
    problems: list[str] = []
    try:
        slot_time(post)
    except Exception as e:
        problems.append(str(e))
    slides = sorted(out.glob("slide_*.jpg"))
    own = (post.get("handoff") or {}).get("schema") == 2
    if own and post.get("feed_format") == "reel_only":
        if slides or post["slides"]:
            problems.append("릴스 묶음에는 카드가 없어야 합니다.")
    elif post.get("feed_format") == "single_image":
        if len(slides) != 1 or len(post["slides"]) != 1:
            problems.append("단일 이미지 게시물은 피드 사진과 ALT가 각각 한 개여야 합니다.")
    elif not C.CAROUSEL_ITEMS_MIN <= len(slides) <= C.CAROUSEL_ITEMS_MAX:
        problems.append(f"캐러셀 장수 {len(slides)} (규칙: {C.CAROUSEL_ITEMS_MIN}~{C.CAROUSEL_ITEMS_MAX}장)")
    for p in slides:
        with Image.open(p) as im:
            if im.size not in C.FEED_SIZES or im.format != "JPEG":
                problems.append(f"{p.name}: {im.size} {im.format} (1080x1080 또는 1080x1350 JPEG 필요)")
        if (rep := image_metadata_report(p)):
            problems.append(f"{p.name}: 메타데이터 남음 {rep}")
    alts = [s.get("alt") for s in post["slides"]]
    for i, a in enumerate(alts, 1):
        try:
            check_alt(a or "")
        except Exception as e:
            problems.append(f"{i}번 슬라이드 ALT: {e}")
    reel = out / "reel.mp4"
    if post.get("feed_format") == "reel_only" and not own:
        cfg = post.get("reel", {})
        if not cfg.get("enabled", True) or cfg.get("as", "reels") != "reels" or cfg.get("share_to_feed", False):
            problems.append("릴스 단독 게시에는 릴스 활성화와 피드 공유 해제가 필요합니다.")
    if post.get("reel", {}).get("enabled", True):
        if not reel.exists():
            problems.append("reel.mp4 없음 (build 먼저 실행)")
        elif (tags := video_metadata_report(reel)):
            problems.append(f"reel.mp4 메타데이터 남음: {tags}")
        elif post.get("reel", {}).get("as", "reels") == "story":
            import subprocess
            try:
                dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                            "default=nw=1:nk=1", str(reel)], capture_output=True, text=True).stdout)
                if dur > 60:
                    problems.append(f"스토리 영상은 60초 이하여야 합니다 (지금 {dur:.0f}초)")
            except (ValueError, FileNotFoundError):
                pass
    try:
        build_ig_caption(post["caption"], post.get("coupang", {}).get("enabled", False))
        if threads_policy.enabled(post):
            build_threads_text(post["threads"], post.get("coupang", {}).get("enabled", False))
    except Exception as e:
        problems.append(str(e))
    cp = post.get("coupang", {})
    if cp.get("enabled"):
        for it in cp.get("items") or [{"link": cp.get("partners_link")}]:
            problems += check_coupang(it.get("link"))
    if not post.get("handoff") and ("editorial" in post or post["slot"] >= "2026-12-11"):
        try:
            editorial.need(len(slides) == len(alts) == 5 and len({s["heading"].strip() for s in post["slides"]}) == 5,
                           "서로 다른 카드 5장 필요")
            cfg = post.get("reel", {})
            editorial.need(cfg.get("enabled",True) and not cfg.get("share_to_feed") and
                           cfg.get("as","reels") == "reels" and post.get("feed_format","carousel") == "carousel", "게시 형식")
            editorial.review(post["editorial"], (out/"caption.txt").read_text(encoding="utf-8"),
                             [x["link"] for x in cp.get("items", [])] if cp.get("enabled") else [], slot_time(post).date())
            editorial.audit(out, post["editorial"].get("long_form",False))
        except Exception as exc:
            problems.append("v3 검수 " + str(exc))
    if post.get("location"):
        problems.append("규칙상 위치태그는 넣지 않습니다 (location 필드 제거)")
    return problems


# ── publish ──────────────────────────────────────────────
def _state() -> dict:
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def _save_state(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def _publish_media(ig, state, post_id, key, container, caption, media_type):
    """Persist the attempt before sending media_publish, including across Actions runners."""
    row = state[post_id]
    pending_key = f"_{key}_publish_pending"
    if row.get(pending_key):
        raise ApiError(f"{key}: previous publish outcome requires reconciliation")
    if not ig.dry_run:
        row[pending_key] = container
        _save_state(state)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            relative = STATE.relative_to(C.ROOT).as_posix()
            for args in (
                ("add", "--", relative),
                ("commit", "-m", f"Record {key} publish attempt", "--", relative),
                ("push", "origin", "HEAD:main"),
            ):
                subprocess.run(["git", *args], cwd=C.ROOT, check=True, capture_output=True)
    media_id = ig.publish(container, caption, media_type)
    if not media_id:
        raise ApiError(f"{key}: missing publication ID")
    row[key] = media_id
    row.pop(pending_key, None)
    if not ig.dry_run:
        _save_state(state)


def publish_reel(folder, post, caption, ig, host, state, *, before_publish=None):
    """Publish only the reel. Retain its container even if processing fails."""
    done = state.setdefault(folder.name, {})
    if done.get("ig_reel"):
        return
    if done.get("_ig_reel_publish_pending"):
        raise ApiError("ig_reel: previous publish outcome requires reconciliation")
    reel = folder / "out" / "reel.mp4"
    cfg = post.get("reel", {})
    # Only owner-shot reels (schema 2) appear on the profile grid.
    own = (post.get("handoff") or {}).get("schema") == 2
    options = {"cover_url": cfg.get("cover_url"), "ai_generated": post.get("ai_generated"),
               "share_to_feed": own and cfg.get("share_to_feed") is True}
    rid = done.get("_ig_reel_container")
    phase = "checking saved container"
    try:
        if rid and not ig.dry_run and not post.get("handoff"):
            status = ig._req("GET", rid, {"fields": "status_code"}).get("status_code")
            if status in {"ERROR", "EXPIRED"}:
                rid = None
            elif status not in {"IN_PROGRESS", "FINISHED"}:
                raise ApiError("ig_reel: saved container requires reconciliation")
        if not rid:
            phase = "creating container"
            if cfg.get("upload_method") == "video_url" or (post.get("handoff") and host.s.media_host == "repo"):
                rid = ig.reel_container_from_url(host.url_for(reel, f"{folder.name}/reel.mp4"), caption, **options)
            else:
                rid = ig.reel_container_resumable(reel, caption, **options)
            if not ig.dry_run:
                done["_ig_reel_container"] = rid
                _save_state(state)
        phase = "processing video"
        ig.wait_ready(rid, timeout_s=900, every_s=60, first_wait_s=30)
        if before_publish:
            before_publish(rid)
        phase = "publishing ready container"
        _publish_media(ig, state, folder.name, "ig_reel", rid, caption, "VIDEO")
    except ApiError:
        log.error("Reel failed while %s (container %s)", phase, rid if str(rid).isdigit() else "unavailable")
        raise


def publish_post(post_dir: Path, s: C.Settings, dry_run: bool = True, *, handoff_authorized: bool = False) -> dict:
    post = load_post(post_dir)
    if post.get("handoff") and not dry_run and not handoff_authorized:
        raise RuntimeError("GPT handoff live publication requires the verified handoff command")
    if post.get("handoff") and not dry_run and post.get("approved") is not True:
        raise RuntimeError("Unapproved GPT handoff")
    out = post_dir / "out"
    pid = post_dir.name
    st = _state()
    done = st.setdefault(pid, {})
    coupang = post.get("coupang", {}).get("enabled", False)
    ai = post.get("ai_generated")  # 실사풍 AI 이미지면 true → is_ai_generated 로 전달
    host = MediaHost(s, dry_run)
    ig = InstagramClient(s.ig_base, s.ig_token, s.ig_user_id, dry_run)
    th = ThreadsClient(s.threads_base, s.threads_token, s.threads_user_id, dry_run)
    slides = sorted(out.glob("slide_*.jpg"))
    reel_only = post.get("feed_format") == "reel_only"
    urls = []
    if not reel_only or threads_policy.enabled(post):
        urls = [host.url_for(p, f"{pid}/{p.name}") for p in slides]
    alts = [s_.get("alt") for s_ in post["slides"]]
    caption = (out / "caption.txt").read_text(encoding="utf-8")

    single = post.get("feed_format") == "single_image"
    feed_key = "ig_image" if single else "ig_carousel"
    container_key = "_ig_image_container" if single else "_ig_carousel_container"
    if not reel_only and not done.get(feed_key):
        if done.get(f"_{feed_key}_publish_pending"):
            raise ApiError(f"{feed_key}: previous publish outcome requires reconciliation")
        cid = done.get(container_key)
        if not cid:
            if single:
                cid = ig.image_container(urls[0], alt_text=alts[0], caption=caption, ai_generated=ai)
            else:
                kids = [ig.image_container(u, alt_text=a, carousel_item=True) for u, a in zip(urls, alts)]
                for k in kids:
                    ig.wait_ready(k, every_s=15, first_wait_s=10)
                cid = ig.carousel_container(kids, caption, ai)
            ig.wait_ready(cid, every_s=15, first_wait_s=10)
            if not dry_run:
                done[container_key] = cid
                st[pid] = done
                _save_state(st)
        else:
            ig.wait_ready(cid, every_s=15, first_wait_s=10)
        _publish_media(ig, st, pid, feed_key, cid, caption, "IMAGE" if single else "CAROUSEL_ALBUM")

    reel = out / "reel.mp4"
    # 2026-12-05 오전 변경: 영상은 다시 릴스가 기본(reel.as="reels"). 스토리는 reel.as="story"일 때만.
    reel_as = post.get("reel", {}).get("as", "reels")
    if reel.exists() and post.get("reel", {}).get("enabled", True) and reel_as == "story" \
            and "ig_story_video" not in done:
        vid = ig.story_video_container(host.url_for(reel, f"{pid}/reel.mp4"))
        ig.wait_ready(vid, timeout_s=900, every_s=30, first_wait_s=30)
        done["ig_story_video"] = ig.publish(vid)
        if not dry_run:
            st[pid] = done
            _save_state(st)

    if reel.exists() and post.get("reel", {}).get("enabled", True) and reel_as == "reels" and not done.get("ig_reel"):
        publish_reel(post_dir, post, caption, ig, host, st)

    story = out / "story.jpg"
    if story.exists() and post.get("story", {}).get("enabled") and "ig_story" not in done:
        sid = ig.story_container(host.url_for(story, f"{pid}/story.jpg"))
        ig.wait_ready(sid)
        done["ig_story"] = ig.publish(sid)
        if not dry_run:
            st[pid] = done
            _save_state(st)

    if "threads" not in done and threads_policy.enabled(post) and not s.threads_token and not dry_run:
        log.warning("스레드 토큰(THREADS_ACCESS_TOKEN)이 없어 스레드 게시는 건너뜁니다.")
    elif "threads" not in done and threads_policy.enabled(post):
      try:
          text, topic = build_threads_text(post["threads"], coupang)
          imgs = urls[: C.THREADS_CAROUSEL_MAX]
          if len(imgs) >= 2:
              kids = [th.image_container(u, carousel_item=True) for u in imgs]
              for k in kids:
                  th.wait_ready(k)
              cid = th.carousel_container(kids, text, topic)
          else:
              cid = th.image_container(imgs[0], text=text, topic_tag=topic)
          th.wait_ready(cid)
          done["threads"] = th.publish(cid)
          if not dry_run:
              st[pid] = done
              _save_state(st)
      except Exception as e:  # 스레드 실패가 인스타 게시를 막지 않게
        log.warning("스레드 게시 실패(인스타는 정상): %s", e)

    done["_calls"] = len(ig.calls) + len(th.calls)
    return done


def due_posts(content_dir: Path, now: datetime, grace: timedelta = timedelta(hours=3)) -> list[Path]:
    """approved=true, 예약시간 ≤ 현재 < 예약시간+grace, 아직 게시 안 된 것.
    GitHub Actions 예약 실행은 몇 분~수십 분 늦을 수 있어 grace를 둔다."""
    st = _state()
    due = []
    format_keys = {"single_image": "ig_image", "reel_only": "ig_reel"}
    for pj in sorted(content_dir.glob("*/post.json")):
        post = json.loads(pj.read_text(encoding="utf-8"))
        if not post.get("approved") or post.get("handoff"):
            # Managed packages have their own approval, expiry and durable attempt journal.
            continue
        try:
            t = slot_time(post)
        except ValueError as e:  # 지금 규칙에 없는 시간대 게시물은 건너뛰고 기록만
            log.warning("건너뜀 %s: %s", pj.parent.name, e)
            continue
        if C.own_started(t.date().isoformat()):
            log.warning("건너뜀 %s: 새 방식 시작 뒤에는 승인 묶음만 게시", pj.parent.name)
            continue
        done = st.get(pj.parent.name, {})
        required = {format_keys.get(post.get("feed_format"), "ig_carousel")}
        reel = post.get("reel", {})
        if reel.get("enabled", True):
            required.add("ig_story_video" if reel.get("as", "reels") == "story" else "ig_reel")
        if threads_policy.enabled(post):
            required.add("threads")
        if t <= now < t + grace and any(not done.get(key) for key in required):
            due.append(pj.parent)
    return due
