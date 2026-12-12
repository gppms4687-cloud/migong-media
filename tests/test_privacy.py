import shutil
from datetime import date
from pathlib import Path

import pytest
from PIL import Image

from insta_auto import privacy as P, editorial as E

FACE = Path(__file__).resolve().parents[1] / "content/gpt-2026-12-11-child-airway-illustrated/out/slide_01.jpg"
OK = dict(source_url="https://www.pexels.com/photo/1/", license="Pexels License", commercial_use=True,
          people_allowed=True, checked="2026-12-12")


def plan(**kw):
    base = dict(category="나들이", photos=[OK] * 5, inventory=[])
    base.update(kw)
    return base


def test_personal_info_keeps_general_age_guidance():
    assert P.personal_info("31개월 전후 아이와 집콕놀이", "#30개월놀이", "어린이집 하원 후 들르기 좋은 곳") == []
    assert P.personal_info("우리 아이 31개월 놀이") == ["운영자 아이의 나이"]
    assert P.personal_info("울딸 해님어린이집 하원길") == ["운영자 아이의 어린이집·학교"]
    assert P.personal_info("101동 1203호") == ["동·호수 주소"]
    assert P.personal_info("문의 010-1234-5678") == ["전화번호"]


def test_faces_allowed_only_with_checked_rights():
    assert P.faces_allowed(plan(), 1)
    assert not P.faces_allowed(plan(photos=[]), 1)
    assert not P.faces_allowed(plan(photos=[dict(OK, people_allowed=False)] * 5), 1)
    assert not P.faces_allowed(plan(photos=[dict(OK, source_url="http://x")] * 5), 1)
    assert not P.faces_allowed(plan(photos=[dict(OK, own_photo=True)] * 5), 1)
    assert not P.faces_allowed(plan(category="안전건강"), 1)
    assert not P.faces_allowed(plan(sponsored=True), 1)
    assert not P.faces_allowed(plan(inventory=[dict(featured=True, kind="coupang")]), 1)


@pytest.mark.skipif(not FACE.exists(), reason="sample card missing")
def test_clean_photo_mosaics_unchecked_faces(tmp_path):
    src = tmp_path / "a.jpg"
    shutil.copyfile(FACE, src)
    with Image.open(src) as im:
        assert P.faces(im)
    assert P.clean_photo(src, plan(), 1) == 0
    assert P.clean_photo(src, plan(photos=[]), 1) == 1
    with Image.open(src) as im:
        assert P.faces(im) == []


@pytest.mark.skipif(not FACE.exists(), reason="sample card missing")
def test_check_cards_blocks_unchecked_face(tmp_path):
    for i in range(1, 6):
        Image.new("RGB", (1080, 1350), "white").save(tmp_path / f"slide_{i:02}.jpg")
    shutil.copyfile(FACE, tmp_path / "slide_01.jpg")
    names = [f"slide_{i:02}.jpg" for i in range(1, 6)]
    P.check_cards(tmp_path, plan(), names)
    with pytest.raises(ValueError, match="얼굴"):
        P.check_cards(tmp_path, plan(photos=[]), names)


def test_lifestyle_prices_need_official_dated_source():
    day = date(2026, 12, 12)
    good = dict(category="생활정보", prices=[dict(name="호텔 케이크", price="98,000원",
                url="https://hotel.example.com/cake", official=True, checked="2026-12-12")])
    E.check_prices(good, day)
    for bad in ({}, dict(prices=[dict(good["prices"][0], checked="2026-12-01")]),
                dict(prices=[dict(good["prices"][0], official=False)])):
        with pytest.raises(ValueError):
            E.check_prices(dict(good, **bad) if bad else dict(category="생활정보"), day)
    assert {"나들이", "여행", "생활정보", "여행·생활용품"} <= set(E.WEIGHTS)
