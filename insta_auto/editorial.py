"""Shared offline contract for approved private manifests and finished files."""
import json
import re
import subprocess
from datetime import date, timedelta
from urllib.parse import urlsplit

from PIL import Image

WEIGHTS = {"안전건강": 30, "나들이": 30, "혜택": 20, "육아용품": 15, "유아식": 5}
NAVER = "네이버 쇼핑 커넥트 활동으로 구매 시 수수료를 제공받을 수 있습니다."
SECTIONS = ("나들이·예약", "여행", "육아 필수템", "육아 살림템", "유아식·간식")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def review(plan, caption, links, day):
    need(plan["category"] in WEIGHTS, "영유아 카테고리 확인")
    for key in ("parent_relevance", "cute_design", "readability", "rights", "motion",
                "subtitle_sync", "facts", "single_cta"):
        need(plan.get(key) is True, f"검수 미완료 {key}")
    if plan.get("event_end"):
        need(date.fromisoformat(plan["event_end"]) >= day + timedelta(days=2), "행사 종료 임박")
    lines = [s.strip() for s in caption.splitlines() if s.strip()]
    need(len(lines) >= 4 and lines[-2].startswith("👉"), "캡션 구성 확인")
    need(3 <= len(set(lines[-1].split())) <= 5 and
         all(re.fullmatch(r"#[\w]+", t) for t in lines[-1].split()), "태그 확인")
    need(not re.search(r"https?://|www\.|(?:^|\n)\s*(자료|출처|이미지|확인일)\s*[·:：]", caption), "공개 캡션 확인")
    need(sum(k in lines[-2] for k in ("저장", "공유", "프로필", "보내")) == 1, "행동 유도 한 가지만")
    items = plan.get("inventory", [])
    used = [x for x in items if x.get("featured")]
    need(len({x["id"] for x in items}) == len(items) == len({x["url"] for x in items}), "인포크 중복")
    need(sum(x["kind"] != "free" for x in items) <= 10, "상품 한도 10개")
    for x in items:
        u = urlsplit(x["url"])
        need(x["kind"] in ("free", "product", "naver", "coupang") and u.scheme == "https" and
             u.hostname and x["id"].strip() and x["section"] in SECTIONS and x["name"].strip(), "인포크 항목 확인")
        if x["kind"] == "free":
            need(x.get("official") is True, "무료 공식 링크 확인")
        if x.get("expires"):
            need(date.fromisoformat(x["expires"]) >= day, "종료 링크 정리 필요")
    for x in used:
        need(x.get("matched") is True and x.get("public_verified") is True and
             x.get("available") is True and day - timedelta(days=1) <= date.fromisoformat(x["checked"]) <= day,
             "인포크 실제 등록 및 연결 재확인")
    if re.search("프로필|인포크|링크", caption):
        need(used, "미등록 링크 안내 금지")
    need(sorted(links) == sorted(x["url"] for x in used if x["kind"] == "coupang"), "쿠팡 연결 불일치")
    naver = any(x["kind"] == "naver" for x in used)
    need((NAVER in lines) == naver and (not naver or lines[int(bool(links))] == NAVER), "네이버 고지 위치 확인")
    if links:
        need("쿠팡 파트너스" in lines[0], "쿠팡 첫 줄 고지")
    return naver


def audit(folder, long_form=False):
    for i in range(1, 6):
        with Image.open(folder / f"slide_{i:02}.jpg") as im:
            need(im.format == "JPEG" and im.size == (1080, 1350), "4:5 카드 필요")
    video = str(folder / "reel.mp4")
    stream = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=width,height,codec_name,duration", "-of", "json", video]))["streams"][0]
    need((stream["width"], stream["height"], stream["codec_name"]) == (1080, 1920, "h264"), "릴스 규격")
    lo, hi = (45, 60) if long_form else (20, 30)
    need(lo - .05 <= float(stream["duration"]) <= hi + .05, "릴스 길이 확인")
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", video, "-t", "2",
        "-vf", "fps=5,scale=54:96,format=gray", "-f", "rawvideo", "-"])
    size = 54 * 96
    frames = [raw[i:i+size] for i in range(0, len(raw), size)]
    changes = [sum(abs(a-b) > 8 for a,b in zip(f,g)) for f,g in zip(frames,frames[1:])]
    need(sum(n > 30 for n in changes) >= 3, "첫 2초 움직임 부족")
