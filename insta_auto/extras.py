"""스토리 이미지, 쿠팡 링크 검사·인포크 썸네일, DM 협찬 정리."""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image

from . import config as C
from .metadata import save_clean_jpeg
from .render import cover_crop, reel_frame

COUPANG_LINK = re.compile(r"^https://(link\.coupang\.com/a/|link\.coupang\.com/re/|coupa\.ng/)\S+$")
DEAL_WORDS = re.compile(r"협찬|공구|공동구매|제휴|광고|원고료|체험단|제품\s*제공|브랜드|콜라보|collab|sponsor|PR", re.I)


def render_story(slide_path: Path, out: Path, caption: str | None = None) -> Path:
    """표지를 9:16(1080x1920) 스토리 이미지로. 피드 이미지는 API상 4:5~1.91:1만 되므로 9:16은 스토리/릴스로 간다."""
    img = reel_frame(Image.open(slide_path).convert("RGB"), caption)
    assert img.size == C.REEL_SIZE
    return save_clean_jpeg(img, out)


def check_coupang(link: str | None) -> list[str]:
    """쿠팡 파트너스 단축 링크 형식 확인. 일반 coupang.com 상품 URL을 넣으면 수수료가 추적되지 않는다."""
    if not link:
        return ["coupang.partners_link 가 비어 있습니다"]
    if not COUPANG_LINK.match(link.strip()):
        return [f"쿠팡 파트너스 링크 형식이 아닙니다 (link.coupang.com/a/... 형태여야 함): {link}"]
    return []


def render_inpock_thumb(src: Path, out: Path) -> Path:
    """인포크 상품 썸네일 900x900 (메타데이터 제거)."""
    return save_clean_jpeg(cover_crop(Image.open(src), (900, 900)), out)


def write_inpock_sheet(post: dict, out_dir: Path, thumbs: list[Path]) -> Path:
    """인포크는 공개 API가 없어 수동 등록 → 복사해서 붙일 체크리스트를 만든다."""
    lines = ["# 인포크 등록 체크리스트 (수동)", ""]
    items = post.get("coupang", {}).get("items") or [
        {"name": post.get("coupang", {}).get("name", "상품"), "link": post["coupang"].get("partners_link")}]
    for i, it in enumerate(items):
        lines += [f"## {i + 1}. {it.get('name', '상품')}",
                  f"- 링크: {it.get('link')}",
                  f"- 썸네일: {thumbs[i].name if i < len(thumbs) else '(없음)'}",
                  f"- 문구: {C.COUPANG_DISCLOSURE}", ""]
    p = out_dir / "inpock.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def summarize_deal_dms(convs: list[dict], my_id: str | None = None) -> list[dict]:
    """협찬/공구 관련 DM만 골라 요약 (자동 답장 없음 — 규칙: 정리해 보고 → 승인 후 회신)."""
    found = []
    for c in convs:
        for m in (c.get("messages") or {}).get("data", []):
            text = m.get("message") or ""
            sender = (m.get("from") or {})
            if my_id and sender.get("id") == my_id:
                continue
            if DEAL_WORDS.search(text):
                found.append({"conversation": c.get("id"), "from": sender.get("username") or sender.get("id"),
                              "at": m.get("created_time"), "text": text[:300]})
    return found
