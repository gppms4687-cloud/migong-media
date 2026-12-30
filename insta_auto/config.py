"""설정값과 운영 규칙.

비밀값(토큰 등)은 코드에 넣지 않고 환경변수(.env 또는 GitHub Secrets)에서만 읽는다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

try:  # .env 파일이 있으면 읽는다 (없어도 동작)
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent
KST = ZoneInfo("Asia/Seoul")

# ── 운영 규칙 (프로젝트 메모리 기준) ─────────────────────────────
SEVEN_SLOT_START = "2026-12-16"
UPLOAD_SLOTS_KST = ("01:00", "04:00", "08:00", "11:00", "14:00", "17:00", "21:00")
PREVIOUS_UPLOAD_SLOTS_KST = ("01:00", "09:00", "13:00", "17:00", "21:00")


def upload_slots_for(day):
    return UPLOAD_SLOTS_KST if day >= SEVEN_SLOT_START else PREVIOUS_UPLOAD_SLOTS_KST


# 직접 찍은 것만 올리는 새 방식(2026-12-23 공주 결정). 2026-12-30 승인으로 2027-01-02부터 켠다.
OWN_FOOTAGE_START: str | None = "2027-01-02"
OWN_SLOT_KST = "21:00"
# 요일(월=0) → (형식, 분야). 일요일은 쉰다.
WEEK = {0: ("reel", "home"), 1: ("carousel", "home"), 2: ("reel", "outing"),
        3: ("carousel", "outing"), 4: ("reel", "home"), 5: ("reel", "outing")}


def own_started(day: str) -> bool:
    return OWN_FOOTAGE_START is not None and day >= OWN_FOOTAGE_START


LEGACY_SLOTS_KST = ("07:30", "10:30", "13:30", "16:30", "19:30")
CAROUSEL_SIZE = (1080, 1350)  # 4:5 매거진형 피드
FEED_SIZES = {(1080, 1080), (1080, 1350)}  # 게시 허용: 정사각형·4:5 둘 다
REEL_SIZE = (1080, 1920)  # 9:16
MIN_MARGIN_PX = 5  # 규칙상 최소 여백 (2026-12-04 변경: 20→5). 실제 렌더링은 SAFE_MARGIN_PX 사용
SAFE_MARGIN_PX = 64
HASHTAG_MIN, HASHTAG_MAX = 3, 5
CAROUSEL_ITEMS_MIN, CAROUSEL_ITEMS_MAX = 5, 5  # 정규 캐러셀 5장

COUPANG_DISCLOSURE = "이 게시물은 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다."  # 사용자 지정 문구

# ── 공식 API 제약 (README의 출처 참고) ─────────────────────────
IG_CAPTION_MAX = 2200
IG_HASHTAG_MAX = 30
IG_ALT_TEXT_MAX = 1000
IG_CAROUSEL_MAX = 10  # 레퍼런스는 20, 게시 가이드는 10 → 안전하게 10
THREADS_TEXT_MAX = 500
THREADS_CAROUSEL_MIN, THREADS_CAROUSEL_MAX = 2, 20

# 색상 — B 미니멀 (2026-12-12, 초안 1 v3-minimal 기준). 이름은 호환성 때문에 유지한다.
CREAM = (255, 255, 255)  # 흰 바탕
INK = (32, 34, 38)  # #202226
GREY = (120, 124, 128)  # #787C80
SAGE = (90, 130, 110)  # #5A826E
HAIRLINE = (230, 230, 230)  # #E6E6E6
PASTELS = [(255, 255, 255), (247, 248, 247), (255, 255, 255), (244, 247, 245), (255, 255, 255)]


def _env(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def find_font(bold: bool = True) -> str:
    """한글 폰트 경로. FONT_PATH(_REGULAR) 환경변수 → fonts/ 폴더 순서로 찾는다."""
    env = _env("FONT_PATH_BOLD" if bold else "FONT_PATH_REGULAR") or _env("FONT_PATH")
    if env and Path(env).exists():
        return env
    fonts = sorted(p for p in (ROOT / "fonts").glob("*") if p.suffix.lower() in {".ttf", ".otf", ".woff", ".ttc"})
    if fonts:
        want = ("bold", "700", "black", "extrabold") if bold else ("regular", "400", "medium")
        for p in fonts:
            if any(w in p.name.lower() for w in want):
                return str(p)
        return str(fonts[0])
    raise FileNotFoundError(
        "한글 폰트가 없습니다. Noto Sans KR(구글 폰트)을 내려받아 fonts/ 폴더에 넣거나 FONT_PATH를 지정하세요."
    )


def _clean_token(v: str | None) -> str | None:
    """메모장에 붙여 넣을 때 섞이기 쉬운 공백·따옴표·괄호·줄바꿈 제거."""
    if not v:
        return v
    return v.strip().strip('"\'()<>[]').replace(" ", "").replace("\n", "").replace("\r", "") or None


@dataclass
class Settings:
    # Instagram
    ig_user_id: str | None = field(default_factory=lambda: _env("IG_USER_ID"))
    ig_token: str | None = field(default_factory=lambda: _clean_token(_env("IG_ACCESS_TOKEN")))
    # instagram = 인스타그램 로그인 방식(graph.instagram.com), facebook = 페이스북 로그인 방식(graph.facebook.com)
    ig_login_type: str = field(default_factory=lambda: _env("IG_LOGIN_TYPE", "instagram"))
    graph_version: str = field(default_factory=lambda: _env("GRAPH_API_VERSION", "v26.0"))
    # Threads
    threads_user_id: str | None = field(default_factory=lambda: _env("THREADS_USER_ID"))
    threads_token: str | None = field(default_factory=lambda: _clean_token(_env("THREADS_ACCESS_TOKEN")))
    threads_version: str = field(default_factory=lambda: _env("THREADS_API_VERSION", "v1.0"))
    # 미디어 공개 URL 호스팅
    media_host: str = field(default_factory=lambda: _env("MEDIA_HOST", "static"))  # static | repo | s3
    public_base_url: str | None = field(default_factory=lambda: _env("PUBLIC_BASE_URL"))
    s3_bucket: str | None = field(default_factory=lambda: _env("S3_BUCKET"))
    s3_endpoint: str | None = field(default_factory=lambda: _env("S3_ENDPOINT_URL"))
    s3_prefix: str = field(default_factory=lambda: _env("S3_PREFIX", "insta-auto"))
    # 안전장치: 이 값이 정확히 "yes" 일 때만 실제 게시
    live_publish: bool = field(default_factory=lambda: _env("LIVE_PUBLISH", "no") == "yes")

    @property
    def ig_base(self) -> str:
        login = self.ig_login_type
        # 토큰 앞글자로 방식 자동 판별: IG… = 인스타 로그인, EAA… = 페이스북 로그인
        if self.ig_token and self.ig_token.startswith("EAA"):
            login = "facebook"
        elif self.ig_token and self.ig_token.startswith("IG"):
            login = "instagram"
        self.ig_login_type = login
        host = "graph.instagram.com" if login == "instagram" else "graph.facebook.com"
        return f"https://{host}/{self.graph_version}"

    @property
    def threads_base(self) -> str:
        return f"https://graph.threads.net/{self.threads_version}"
