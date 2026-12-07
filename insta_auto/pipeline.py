"""게시물 1건 = content/<폴더>/post.json.

build   : 원본 메타데이터 제거 → 캐러셀/릴스 렌더링 → 캡션·스레드 본문 생성 → out/ 에 저장
check   : 규칙 검사 (크기, 장수, 캡션 4줄, 해시태그 3~5, ALT, 출처, 메타데이터 잔존 여부, 업로드 시간)
publish : 승인된 5주제 캐러셀 즉시 게시 / 명시 예약만 실행 / 채널별 완료 관리
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image

from . import config as C
from . import publish_guard as G
from .publisher_v2 import Adapter
from .captions import build_ig_caption, build_threads_text, check_alt
from .metadata import image_metadata_report, strip_image, video_metadata_report
from .extras import check_coupang, render_inpock_thumb, render_story, write_inpock_sheet
from .render import render_carousel, render_reel, reel_subtitles

log = logging.getLogger("insta_auto")
STATE = C.ROOT / "state" / "published.json"


def load_post(post_dir: Path) -> dict:
    return json.loads((post_dir / "post.json").read_text(encoding="utf-8"))


def slot_time(post: dict) -> datetime | None:
    return G.slot_time(post)


# ── build ────────────────────────────────────────────────
def build(post_dir: Path) -> Path:
    post = load_post(post_dir)
    out = post_dir / "out"
    clean = out / "clean_src"
    # 1) 원본 사진의 EXIF/XMP/ICC/GPS 제거본을 만들어 그것만 사용
    for s in post["slides"]:
        if s.get("image") and s.get("type") != "prebuilt":
            src = post_dir / s["image"]
            dst = clean / (Path(s["image"]).stem + ".jpg")
            strip_image(src, dst)
            s["image"] = str(dst.relative_to(post_dir))
    # 2) 캐러셀
    slides = render_carousel(post, post_dir, out)
    # 3) 릴스 (같은 주제, 번호 자막)
    reel_cfg = post.get("reel", {})
    if reel_cfg.get("enabled", True) and not reel_cfg.get("prebuilt"):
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
    (out / "caption.txt").write_text(build_ig_caption(post["caption"], coupang), encoding="utf-8")
    effective = slot_time(post) if post.get("policy_version") == 2 else None
    if "threads" in G.required(post, effective or datetime.now(C.KST)):
        text, topic = build_threads_text(post["threads"], coupang)
        (out / "threads.txt").write_text(text + f"\n\n[topic_tag: {topic}]", encoding="utf-8")
    log.info("빌드 완료: %s", out)
    return out


# ── check ────────────────────────────────────────────────
def check(post_dir: Path, *, require_threads=None) -> list[str]:
    """문제 목록 반환 (빈 리스트면 통과). 육안 검수는 사람이 out/ 폴더를 열어 직접 한다."""
    post = load_post(post_dir)
    out = post_dir / "out"
    problems: list[str] = []
    try:
        G.structure(post)
        if require_threads is None:
            require_threads = "threads" in G.required(post, slot_time(post) or datetime.now(C.KST))
    except Exception as e:
        problems.append(str(e))
    slides = sorted(out.glob("slide_*.jpg"))
    if [p.name for p in slides] != list(G.SLIDES):
        problems.append("slide_01.jpg~slide_05.jpg 정확히 5장 필요")
    sizes = set()
    for p in slides:
        with Image.open(p) as im:
            sizes.add(im.size)
            if im.size not in C.FEED_SIZES or im.format != "JPEG":
                problems.append(f"{p.name}: {im.size} {im.format} (1080x1080 또는 1080x1350 JPEG 필요)")
        if (rep := image_metadata_report(p)):
            problems.append(f"{p.name}: 메타데이터 남음 {rep}")
    if len(sizes) > 1:
        problems.append("캐러셀 5장의 이미지 비율은 동일해야 합니다.")
    alts = [s.get("alt") for s in post["slides"]]
    for i, a in enumerate(alts, 1):
        try:
            check_alt(a or "")
        except Exception as e:
            problems.append(f"{i}번 슬라이드 ALT: {e}")
    reel = out / "reel.mp4"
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
        if require_threads:
            build_threads_text(post["threads"], post.get("coupang", {}).get("enabled", False))
    except Exception as e:
        problems.append(str(e))
    cp = post.get("coupang", {})
    if cp.get("enabled"):
        for it in cp.get("items") or [{"link": cp.get("partners_link")}]:
            problems += check_coupang(it.get("link"))
    if post.get("location"):
        problems.append("규칙상 위치태그는 넣지 않습니다 (location 필드 제거)")
    return problems


# ── publish (policy v2) ───────────────────────────────────
def _state() -> dict:
    return G.read_state(STATE)


def _save_state(st: dict) -> None:
    G.atomic_state(STATE, st)


def publish_post(post_dir: Path, s: C.Settings, dry_run: bool = True, *, now=None) -> dict:
    post_dir = post_dir.resolve()
    if not dry_run:
        if not s.live_publish:
            raise G.Hold("LIVE_PUBLISH=yes 필요")
        if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("PUBLISH_CHECKPOINT") != "git-main":
            raise G.Hold("실제 게시는 전용 Actions workflow에서만 허용")
        if post_dir.parent != (C.ROOT / "content").resolve():
            raise G.Hold("content/ 직속 게시물 폴더만 허용")
    if post_dir.name in _state():
        raise G.Hold("기존 게시 폴더는 자동 재게시하지 않습니다")
    post = load_post(post_dir)
    if post.get("approved") is not True:
        raise G.Hold("approved=true 필요")
    now = now or datetime.now(C.KST)
    entry = _state().get(G.bundle_id(post))
    plan = G.active_plan(entry) if entry else G.required(post, slot_time(post) or now)
    if problems := check(post_dir, require_threads="threads" in plan):
        raise G.Hold("규칙 검사 실패: " + "; ".join(problems))
    history = Path(os.environ.get("HISTORY_CSV", str(C.ROOT / ".topic-source" / "history.csv")))
    return G.publish(post_dir, STATE, history, Adapter(post_dir, s, dry_run),
                     now=now, dry_run=dry_run,
                     checkpoint=None if dry_run else G.git_checkpoint)


def due_posts(content_dir: Path, now: datetime, grace: timedelta = timedelta(hours=3)) -> list[Path]:
    return G.due_posts(content_dir, STATE, now, grace)
