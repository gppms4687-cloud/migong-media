"""내 게시물에 달린 댓글에 대한 '답글 초안'만 만든다. 자동으로 게시하지 않는다.

다른 사람 게시물에 자동으로 좋아요/댓글/팔로우를 하는 기능은 넣지 않았다.
(인스타그램 이용약관은 자동화된 방식의 계정 활동을 금지한다. README 참고)
"""
from __future__ import annotations

import re

TEMPLATES = {
    "where": "궁금해하셔서 기뻐요! 장소·운영 정보는 캐러셀 {n}번째 장에 출처와 함께 정리해 뒀어요. 방문 전 공식 안내 한 번 더 확인해 주세요 😊",
    "price": "가격은 시기·옵션마다 달라져서 프로필 링크(인포크)에서 최신 가격으로 확인해 보시는 게 정확해요 🙏",
    "thanks": "따뜻한 댓글 감사해요 💛 도움이 되셨다니 다행이에요. 저장해 두셨다가 필요할 때 꺼내보세요!",
    "age": "저희 아이는 31개월이라 그 기준으로 정리했어요. 아이마다 달라서 연령 안내는 공식 정보를 꼭 함께 확인해 주세요 😊",
    "default": "댓글 감사해요! 말씀해 주신 부분 참고해서 다음 정리 때 더 자세히 다뤄볼게요 💛",
}

RULES = [
    ("where", r"어디|위치|주소|장소|몇\s*번"),
    ("price", r"얼마|가격|최저가|링크|구매"),
    ("age", r"개월|몇\s*살|연령|나이"),
    ("thanks", r"감사|고마|유용|좋아요|최고|저장"),
]


def draft_reply(comment: str, slide_hint: int = 2) -> str:
    for key, pat in RULES:
        if re.search(pat, comment):
            return TEMPLATES[key].format(n=slide_hint)
    return TEMPLATES["default"]
