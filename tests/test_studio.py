import json
from pathlib import Path
import pytest
from PIL import Image
from insta_auto import pipeline, editorial as E, handoff as H


def plan():
    return dict(category="나들이",parent_relevance=True,cute_design=True,readability=True,
        rights=True,motion=True,subtitle_sync=True,facts=True,single_cta=True)


def make(d):
    d.mkdir(exist_ok=True)
    slides=[]
    for i in range(1,6):
        Image.linear_gradient("L").rotate(i*10).convert("RGB").save(d/f"{i}.jpg")
        slides.append(dict(heading=f"체험 공간 {i}",hook="예약 전에 확인하세요",image=f"{i}.jpg",
            credit="오프라인 검수용",alt=f"검수 이미지 {i}",facts=[["대상","가족"],["비용","무료"],["예약","사전 예약"]],
            tip="운영 시간을 확인해 주세요",subtitle=f"체험 공간 {i} 사전 예약"))
    post=dict(slot="2026-12-12 09:00",series="주말 나들이 다섯 곳",editorial=plan(),
        slides=slides,card_cta="주말에 보게 저장해요",reel={"enabled":True},
        caption=dict(hook="주말에 어디 갈까요?",summary="나들이 후보를 모았어요",cta="저장해 두세요",
                     hashtags=["가족","육아","외출"]))
    (d/"post.json").write_text(json.dumps(post))
    return post


def test_render(tmp_path,monkeypatch):
    import os
    if not os.getenv("FONT_PATH") and Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc").exists():
        monkeypatch.setenv("FONT_PATH","/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")
    make(tmp_path)
    pipeline.build(tmp_path)
    assert pipeline.check(tmp_path)==[]


def test_inventory_and_disclosures():
    from datetime import date
    from insta_auto.captions import build_ig_caption
    day = date(2026,12,12)
    items = [dict(id=str(i),kind="product",section="여행",name=f"상품{i}",url=f"https://example.org/{i}") for i in range(11)]
    p = dict(plan(), inventory=items)
    cap = dict(hook="어디 갈까요?", summary="주말 나들이",cta="프로필에서 확인하세요",hashtags=["여행","아이","주말"])
    raw = build_ig_caption(cap)
    with pytest.raises(ValueError,match="10개"):
        E.review(p,raw,[],day)
    items[-1].update(kind="free",official=True)
    with pytest.raises(ValueError,match="미등록"):
        E.review(p,raw,[],day)
    items[0].update(featured=True,matched=True,public_verified=True,available=True,checked="2026-12-12",kind="naver")
    with pytest.raises(ValueError,match="네이버"):
        E.review(p,raw,[],day)
    assert E.review(p,E.NAVER+"\n"+raw,[],day)
    items[0].update(kind="coupang",url="https://link.coupang.com/a/test")
    raw=build_ig_caption(cap,True)
    assert raw.splitlines()[0]==H.DISCLOSURE
    E.review(p,raw,[items[0]["url"]],day)
    items[0]["checked"]="2026-12-01"
    with pytest.raises(ValueError,match="재확인"):
        E.review(p,raw,[items[0]["url"]],day)


def test_offline_korean_voice(tmp_path):
    from insta_auto.voice import synthesize
    import wave
    path=tmp_path/"voice.wav"
    synthesize(["아이랑 가 볼까요?", "저장해 두세요."],3,path)
    with wave.open(str(path)) as w:
        assert w.getnframes()==w.getframerate()*6
        for _ in range(2):
            assert any(w.readframes(3*w.getframerate()))
