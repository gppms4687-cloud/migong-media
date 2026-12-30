"""Shared offline contract for approved private manifests and finished files."""
import json
import re
import subprocess
from datetime import date, timedelta
from urllib.parse import urlsplit, unquote

from PIL import Image, ImageChops, ImageOps, ImageStat

# 2026-12-12 공주 결정: 아이와 주말 나들이·해외여행 계정, 여행·생활용품과 생활정보 포함.
# 0인 분류는 기존 승인분 호환용이며 새로 추천하지 않는다.
WEIGHTS = {"나들이": 30, "여행": 25, "생활정보": 20, "여행·생활용품": 15, "혜택": 5, "안전건강": 5,
           "육아용품": 0, "유아식": 0}
NAVER = "네이버 쇼핑 커넥트 활동으로 구매 시 수수료를 제공받을 수 있습니다."
SECTIONS = ("나들이·예약", "여행", "육아 필수템", "육아 살림템", "유아식·간식")


# 4주 시험(2026-12-23 공주 결정): 시작일부터 하루 1번 21:00, 아이랑 갈 만한 곳(나들이)만 올린다.
# 시험이 끝나도 공주가 정할 때까지 하루 1번을 유지한다. None이면 시험 전 방식이다.
ONE_A_DAY_START = "2026-12-28"
ONE_A_DAY_SLOT = "21:00"
ONE_A_DAY_CATEGORY = "나들이"

# 2026-12-30 owner-approved growth trial. Existing unmarked approvals retain legacy rules.
GROWTH_START = "2026-12-30"
GROWTH_SLOTS = {"01:00": "reel", "04:00": "reel", "08:00": "carousel",
                "11:00": "reel", "14:00": "reel", "17:00": "carousel", "21:00": "reel"}


def growth_format_for(slot):
    value = slot if isinstance(slot, str) else slot.strftime("%Y-%m-%d %H:%M")
    return GROWTH_SLOTS.get(value[11:]) if value[:10] >= GROWTH_START else None


def check_growth(plan, slot, fmt):
    need(fmt in ("reel", "carousel") and fmt == growth_format_for(slot), "Growth slot/format mismatch")
    # Retain the original outing/photo-safety gate; only relax the hour for new approvals.
    check_one_a_day(plan, slot.replace(hour=21, minute=0))
    need(type(plan.get("short_form", False)) is bool and
         (not plan.get("short_form") or (fmt == "reel" and not plan.get("long_form"))),
         "Short-format experiment is for reels only")


def one_a_day(day):
    return ONE_A_DAY_START is not None and day >= ONE_A_DAY_START


def need(ok, message):
    if not ok:
        raise ValueError(message)


def check_prices(plan, day):
    """생활정보: every price is checked at the official source on or the day before posting."""
    prices = plan.get("prices")
    need(isinstance(prices, list) and prices, "생활정보 가격 출처 필요")
    for x in prices:
        u = urlsplit(str(x.get("url", "")))
        need(str(x.get("name", "")).strip() and str(x.get("price", "")).strip() and u.scheme == "https"
             and u.hostname and x.get("official") is True, "가격 공식 출처 확인")
        need(day - timedelta(days=1) <= date.fromisoformat(x["checked"]) <= day, "가격 확인일 확인")


def check_photo_policy(plan):
    """An actual product match is a separate decision from permission to reuse."""
    if plan.get("photo_policy") != "actual_product":
        return
    photos = plan.get("photos")
    need(isinstance(photos, list) and len(photos) == 5, "각 카드의 상품 사진 기록 필요")
    for photo in photos:
        need(isinstance(photo, dict), "상품 사진 기록 확인")
        source = urlsplit(str(photo.get("source_url", "")))
        need(source.scheme == "https" and source.hostname, "상품 사진 원문 확인")
        need(isinstance(photo.get("product_id"), str) and photo["product_id"].strip()
             and photo.get("product_match") is True, "상품과 사진 일치 확인")
        need(photo.get("people_allowed") is not True, "상품 사진의 식별 가능한 인물은 가려야 합니다")


def photo_origin_keys(photo):
    """Identity of the actual original, not the finished card or edited crop.

    Prefer the direct image URL over a landing page. Ignore query/fragment
    variants (crop, tracking and signed URLs). Wikimedia thumbnail and file
    URLs reduce to the same file name. A recorded raw original hash catches
    mirrors and locally cropped copies when the producer preserves provenance.
    """
    need(isinstance(photo, dict), "사진 원본 기록 확인")
    keys = set()
    source = photo.get("image_url") or photo.get("source_url")
    if source:
        u = urlsplit(str(source))
        need(u.scheme == "https" and u.hostname, "사진 원본 URL 확인")
        path = unquote(u.path).rstrip("/")
        host = u.hostname.lower()
        if host in ("commons.wikimedia.org", "upload.wikimedia.org"):
            parts = path.split("/")
            if "File:" in path:
                path = path.split("File:", 1)[1]
                host = "wikimedia-file"
            elif "commons" in parts and len(parts) >= 2:
                path = parts[-2] if "thumb" in parts else parts[-1]
                host = "wikimedia-file"
        keys.add(("url", host + "/" + path.lstrip("/").replace(" ", "_")))
    raw = photo.get("original_sha256")
    if raw is not None:
        need(isinstance(raw, str) and re.fullmatch(r"[a-fA-F0-9]{64}", raw), "사진 원본 SHA-256 확인")
        keys.add(("sha256", raw.lower()))
    return keys


def check_photo_origins(plan, previous_plans=()):
    """Reject repeated original photos even if crops/final JPEGs differ."""
    photos = plan.get("photos")
    need(isinstance(photos, list) and len(photos) == 5, "사진 기록 5건 필요")
    seen = {}
    for i, photo in enumerate(photos, 1):
        keys = photo_origin_keys(photo)
        need(keys, f"사진 {i}: 원본 URL 또는 촬영 원본 SHA-256 필요")
        need(photo.get("own_photo") is not True or any(k[0] == "sha256" for k in keys),
             f"사진 {i}: 본인 촬영 원본 SHA-256 필요")
        for key in keys:
            need(key not in seen, f"원본 사진 중복: 카드 {seen.get(key)}, {i}. 서로 다른 원본을 선택하세요.")
            seen[key] = i
    for prior in previous_plans:
        for photo in prior.get("photos") or []:
            # Old records need not be complete. Never exempt a current match.
            try:
                keys = photo_origin_keys(photo)
            except (ValueError, TypeError):
                continue
            for key in keys:
                need(key not in seen, f"이전 승인 원본 사진 재사용: 카드 {seen.get(key)}. 새 사진을 선택하세요.")


def check_one_a_day(plan, slot):
    """Trial rules for scheduled bundles: hour, topic and a recorded permission for every photo."""
    if not one_a_day(slot.date().isoformat()):
        return
    need(slot.strftime("%H:%M") == ONE_A_DAY_SLOT, f"시험 기간에는 {ONE_A_DAY_SLOT}에만 올립니다")
    need(plan.get("category") == ONE_A_DAY_CATEGORY, f"시험 기간에는 {ONE_A_DAY_CATEGORY} 주제만 올립니다")
    photos = plan.get("photos")
    need(isinstance(photos, list) and len(photos) == 5, "사진 기록 5건 필요")
    for i, photo in enumerate(photos, 1):
        if photo.get("own_photo") is True:
            continue
        source = urlsplit(str(photo.get("source_url") or ""))
        licence = str(photo.get("license") or "").strip()
        need(source.scheme == "https" and source.hostname and licence and photo.get("commercial_use") is True
             and not re.search(r"\b(NC|ND)\b|제\s*[234]\s*유형", licence, re.I),
             f"사진 {i}: 상업적 이용과 편집이 허락된 사진인지 확인하세요")
    check_photo_origins(plan)


def review(plan, caption, links, day):
    from insta_auto import privacy
    need(plan["category"] in WEIGHTS, "카테고리 확인")
    privacy.check_text(caption)
    if plan["category"] == "생활정보":
        check_prices(plan, day)
    check_photo_policy(plan)
    for key in ("parent_relevance", "cute_design", "readability", "motion",
                "subtitle_sync", "facts", "single_cta"):
        need(plan.get(key) is True, f"검수 미완료 {key}")
    if plan.get("event_end"):
        need(date.fromisoformat(plan["event_end"]) >= day + timedelta(days=2), "행사 종료 임박")
    return review_links(plan, review_caption(caption), links, day)


def review_caption(caption):
    """Public caption structure shared by every bundle. Returns its non-empty lines."""
    lines = [s.strip() for s in caption.splitlines() if s.strip()]
    need(len(lines) >= 4 and lines[-2].startswith("👉"), "캡션 구성 확인")
    need(3 <= len(set(lines[-1].split())) <= 5 and
         all(re.fullmatch(r"#[\w]+", t) for t in lines[-1].split()), "태그 확인")
    need(not re.search(r"https?://|www\.|(?:^|\n)\s*(자료|출처|이미지|확인일)\s*[·:：]", caption), "공개 캡션 확인")
    need(sum(k in lines[-2] for k in ("저장", "공유", "프로필", "보내", "팔로우")) == 1, "행동 유도 한 가지만")
    return lines


def review_links(plan, lines, links, day, fresh_days=1):
    """Match products, links and disclosures. Returns whether a Naver disclosure applies."""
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
             x.get("available") is True and day - timedelta(days=fresh_days) <= date.fromisoformat(x["checked"]) <= day,
             "인포크 실제 등록 및 연결 재확인")
    if re.search("프로필|인포크|링크", "\n".join(lines)):
        need(used, "미등록 링크 안내 금지")
    need(sorted(links) == sorted(x["url"] for x in used if x["kind"] == "coupang"), "쿠팡 연결 불일치")
    naver = any(x["kind"] == "naver" for x in used)
    need((NAVER in lines) == naver and (not naver or lines[int(bool(links))] == NAVER), "네이버 고지 위치 확인")
    if links:
        need("쿠팡 파트너스" in lines[0], "쿠팡 첫 줄 고지")
    return naver


def card_photo(path):
    # Inside the studio card's 952 x 664 photo at (64, 128) (2026-12-16 style).
    # Exclude rounded corners, captions, badges and the shared card frame.
    with Image.open(path) as card:
        need(card.size == (1080, 1350), f"카드 규격 확인: {path.name}")
        photo = card.crop((100, 390, 980, 780)).convert("RGB")
        return photo.resize((32, 20), Image.Resampling.LANCZOS)


def same_photo(first, second):
    # Compare coarse spatial detail and color. Re-encoding, mild cropping and
    # brightness edits need not produce byte-identical JPEGs.
    diff = ImageChops.difference(first, second)
    if sum(ImageStat.Stat(diff).mean) / 3 > 24:
        return False
    a = ImageOps.autocontrast(first.convert("L"))
    b = ImageOps.autocontrast(second.convert("L"))
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0] <= 14


def check_card_photos(folder, previous_folders):
    current = []
    for i in range(1, 6):
        path = folder / f"slide_{i:02}.jpg"
        photo = card_photo(path)
        for previous, other in current:
            need(not same_photo(photo, other),
                 f"카드 사진 중복: {path.name}, {previous.name}. 소주제에 맞는 다른 장면을 선택하세요.")
        current.append((path, photo))
    for previous_folder in previous_folders:
        for previous in previous_folder.glob("slide_*.jpg"):
            other = card_photo(previous)
            for path, photo in current:
                need(not same_photo(photo, other),
                     f"이전 게시물 사진 재사용: {path.name}, {previous}. 새 사진을 선택하세요.")


def reel_seconds(video):
    """Check the reel format and return its length."""
    stream = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=width,height,codec_name,duration", "-of", "json", str(video)]))["streams"][0]
    need((stream["width"], stream["height"], stream["codec_name"]) == (1080, 1920, "h264"), "릴스 규격")
    return float(stream["duration"])


def check_motion(video):
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(video), "-t", "2",
        "-vf", "fps=5,scale=54:96,format=gray", "-f", "rawvideo", "-"])
    size = 54 * 96
    frames = [raw[i:i+size] for i in range(0, len(raw), size)]
    changes = [sum(abs(a-b) > 8 for a,b in zip(f,g)) for f,g in zip(frames,frames[1:])]
    need(sum(n > 30 for n in changes) >= 3, "첫 2초 움직임 부족")


def audit(folder, long_form=False, short_form=False):
    for i in range(1, 6):
        with Image.open(folder / f"slide_{i:02}.jpg") as im:
            need(im.format == "JPEG" and im.size == (1080, 1350), "4:5 카드 필요")
    video = folder / "reel.mp4"
    seconds = reel_seconds(video)
    lo, hi = (10, 18) if short_form else ((45, 60) if long_form else (20, 30))
    need(lo - .05 <= seconds <= hi + .05, "릴스 길이 확인")
    check_motion(video)
