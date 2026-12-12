"""캡션(인스타)과 스레드 본문 만들기 + 규칙 검사."""
from __future__ import annotations

import re

from . import config as C


class RuleError(ValueError):
    pass


def _tags(tags: list[str]) -> list[str]:
    out = []
    for t in tags:
        t = t.strip().lstrip("#").replace(" ", "")
        if t and f"#{t}" not in out:
            out.append(f"#{t}")
    return out


def check_hashtags(tags: list[str]) -> list[str]:
    tags = _tags(tags)
    if not (C.HASHTAG_MIN <= len(tags) <= C.HASHTAG_MAX):
        raise RuleError(f"해시태그는 {C.HASHTAG_MIN}~{C.HASHTAG_MAX}개여야 합니다. 현재 {len(tags)}개")
    return tags


_CUTE_EMOJI = ["🌿", "✨", "🧸", "☁️", "🌼", "🧤", "🍀", "🫧"]
_HANDLE = "@migongmom_on_the_road"


def _has_emoji(s: str) -> bool:
    return any(ord(ch) > 0xFFFF or 0x2600 <= ord(ch) <= 0x27BF for ch in s)


def _blank_paragraph_before_handle(caption: str, handle: str = _HANDLE) -> str:
    """캡션에 인스타그램 아이디가 있으면 그 위에 빈 문단(빈 줄)을 둔다 (2026-12-12 공주 지시)."""
    if handle not in caption:
        return caption
    return re.sub(r"(?<!\n\n)(?<!^)" + re.escape(handle), "\n\n" + handle, caption, count=1)


def build_ig_caption(c: dict, coupang: bool = False) -> str:
    """훅 / 요약 / (빈 줄) 👉저장·공유 / 해시태그 캡션. 정보 목록은 여러 줄을 허용한다.

    친근하고 귀여운 말투를 전제로, 훅에 이모지가 없으면 주제마다 다른
    이모지를 하나 붙인다. 아이디를 넣을 때는 그 위에 빈 문단을 둔다.
    """
    hook = c["hook"].strip()
    if not _has_emoji(hook):
        hook = f"{hook} {_CUTE_EMOJI[sum(hook.encode('utf-8')) % len(_CUTE_EMOJI)]}"
    summary = c["summary"].strip()
    cta = c.get("cta", "👉 나중에 꺼내보게 저장해 주세요").strip()
    if not cta.startswith("👉"):
        cta = "👉 " + cta
    tags = " ".join(check_hashtags(c["hashtags"]))
    lines = [hook, summary, cta, tags]
    caption = "\n".join(lines[:2] + [""] + lines[2:])  # 규칙: 👉 줄 위에 한 줄 띄움
    handle = (c.get("handle") or c.get("instagram_id") or "").strip()
    if handle:
        if not handle.startswith("@"):
            handle = "@" + handle
        if handle not in caption:
            caption = caption + "\n\n" + handle
    caption = _blank_paragraph_before_handle(caption, handle or _HANDLE)
    if coupang:
        caption = C.COUPANG_DISCLOSURE.lstrip("*") + "\n" + caption
    if len(caption) > C.IG_CAPTION_MAX:
        raise RuleError(f"인스타 캡션은 {C.IG_CAPTION_MAX}자 이하 (현재 {len(caption)}자)")
    return caption


def threads_len(text: str) -> int:
    """스레드 500자 한도: 공식 문서상 이모지는 UTF-8 바이트 수로 센다. 보수적으로 이모지를 바이트로 계산."""
    n = 0
    for ch in text:
        n += len(ch.encode("utf-8")) if ord(ch) > 0xFFFF or 0x2600 <= ord(ch) <= 0x27BF else 1
    return n


def build_threads_text(t: dict, coupang: bool = False) -> tuple[str, str | None]:
    """스레드 본문 (각색본).

    1줄: '<주제> 정리했어요✨'
    2줄: '저장해두셨다가 <언제> 꺼내보세요🙌'  (상품이면 인포크 안내 추가)
    본문(선택), 해시태그 3~5개.
    반환: (본문, topic_tag)  — 스레드 API는 게시물당 토픽 태그 1개만 인정하므로 첫 해시태그를 topic_tag로 보낸다.
    """
    if t.get("text"):  # GPT가 쓴 스레드 본문을 그대로 쓰는 경우 (2026-12-05)
        text = t["text"].strip()
        if coupang and C.COUPANG_DISCLOSURE not in text:
            text = C.COUPANG_DISCLOSURE + "\n" + text
        if threads_len(text) > C.THREADS_TEXT_MAX:
            raise RuleError(f"스레드 본문은 500자 이하 (현재 약 {threads_len(text)}자)")
        tags = re.findall(r"#([^\s#]+)", text) or [h.lstrip("#") for h in t.get("hashtags", [])]
        topic = re.sub(r"[.&]", "", tags[0])[:50] if tags else None
        return text, topic
    first = t["title"].strip()
    if not first.endswith("정리했어요✨"):
        first = re.sub(r"\s*$", "", first) + " 정리했어요✨"
    second = f"저장해두셨다가 {t['when'].strip()} 꺼내보세요🙌"
    lines = [first, second]
    if coupang:
        lines.append("제품 링크는 프로필 인포크링크에 모아뒀어요 🔗")
    if t.get("body"):
        lines += ["", t["body"].strip()]
    tags = check_hashtags(t["hashtags"])
    lines += ["", " ".join(tags)]
    if coupang:
        lines.insert(0, C.COUPANG_DISCLOSURE)
    text = "\n".join(lines)
    if threads_len(text) > C.THREADS_TEXT_MAX:
        raise RuleError(f"스레드 본문은 500자 이하 (현재 약 {threads_len(text)}자)")
    topic = tags[0].lstrip("#")
    topic = re.sub(r"[.&]", "", topic)[:50]
    return text, topic


def check_alt(alt: str) -> str:
    alt = alt.strip()
    if not alt:
        raise RuleError("ALT 텍스트가 비어 있습니다 (규칙: ALT에 키워드 포함)")
    if len(alt) > C.IG_ALT_TEXT_MAX:
        raise RuleError(f"ALT 텍스트는 {C.IG_ALT_TEXT_MAX}자 이하")
    return alt
