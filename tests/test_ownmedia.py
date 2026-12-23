"""Owner-shot bundle rules. Synthetic media only; no platform calls."""
import copy
import json
import subprocess
from datetime import datetime

import pytest
from PIL import Image, ImageDraw
from insta_auto import config as C, ownmedia as O, privacy

MONDAY = datetime(2026, 12, 28, 21, 0, tzinfo=C.KST)
TUESDAY = datetime(2026, 12, 29, 21, 0, tzinfo=C.KST)
CAPTION = "냉장고 이 칸, 왜 늘 꽉 찰까요?\n칸을 나누니 꺼내기 쉬워졌어요\n\n👉 같은 고민인 친구에게 보내주세요\n#냉장고정리 #살림 #육아"


def clip(number=1, kind="video", **extra):
    return {"clip_id": f"20261226-{number:02}", "kind": kind, "shot_on": "2026-12-26", "owner_shot": True,
            "left_place": True, "shows_home_area": False, "memo": "칸막이 넣고 나서 꺼내기 쉬워졌다", **extra}


def reel_plan():
    return {"schema": 2, "format": "reel", "pillar": "home", "question": "냉장고 이 칸, 왜 늘 꽉 찰까요?",
            "media": [clip()], "threads_clip_id": "20261226-01", "cards": [],
            "experience_lines": ["꺼내기 쉬워졌다"], "facts": [], "inventory": []}


def carousel_plan():
    return dict(reel_plan(), format="carousel", media=[clip(1), clip(2, "photo")], cards=[
        {"visual": "photo", "clip_id": "20261226-01"}, {"visual": "photo", "clip_id": "20261226-02"},
        {"visual": "graphic"}, {"visual": "graphic"}, {"visual": "graphic"}])


def test_valid_plans_pass():
    assert O.review(reel_plan(), CAPTION, [], MONDAY) is False
    assert O.review(carousel_plan(), CAPTION, [], TUESDAY) is False


@pytest.mark.parametrize("change, message", [
    (("media", 0, "owner_shot", False), "직접 찍은"),
    (("media", 0, "left_place", False), "장소를 떠난 뒤"),
    (("media", 0, "shows_home_area", True), "집 주변"),
    (("media", 0, "memo", ""), "메모"),
    (("media", 0, "source_url", "https://example.com/a.jpg"), "외부 사진"),
    (("media", 0, "shot_on", "2026-12-29"), "촬영일"),
    (("media", 0, "kind", "photo"), "영상"),
    (("media", []), "촬영본"),
    (("threads_clip_id", "20261226-09"), "스레드 사진"),
    (("question", " "), "질문"),
    (("pillar", "outing"), "주간표"),
    (("format", "carousel"), "주간표"),
    (("experience_lines", ["한 달 써 봤어요"]), "메모에 없는 경험"),
    (("facts", [{"name": "입장료", "value": "무료", "url": "http://example.com"}]), "공식 자료"),
])
def test_rejects(change, message):
    plan = copy.deepcopy(reel_plan())
    target = plan
    for key in change[:-2]:
        target = target[key]
    target[change[-2]] = change[-1]
    with pytest.raises(ValueError, match=message):
        O.review(plan, CAPTION, [], MONDAY)


def test_missing_safety_answer_is_not_treated_as_yes():
    for key in ("owner_shot", "left_place", "shows_home_area"):
        plan = reel_plan()
        del plan["media"][0][key]
        with pytest.raises(ValueError):
            O.review(plan, CAPTION, [], MONDAY)


def test_sunday_has_no_slot():
    with pytest.raises(ValueError, match="주간표"):
        O.review(reel_plan(), CAPTION, [], datetime(2027, 1, 3, 21, 0, tzinfo=C.KST))


def test_caption_rules_still_apply():
    for bad, message in ((CAPTION.replace("보내주세요", "보내고 저장하세요"), "한 가지만"),
                         (CAPTION + " https://example.com", "태그|캡션"),
                         ("우리 아이 31개월이에요\n" + CAPTION, "개인정보")):
        with pytest.raises(ValueError, match=message):
            O.review(reel_plan(), bad, [], MONDAY)


def test_product_checked_during_the_week_is_accepted_but_not_older():
    item = dict(id="a", kind="coupang", section="육아 살림템", name="칸막이", url="https://link.coupang.com/a/test",
                featured=True, matched=True, public_verified=True, available=True, checked="2026-12-27")
    caption = ("이 게시물은 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.\n"
               + CAPTION.replace("같은 고민인 친구에게 보내주세요", "프로필에서 확인하세요"))
    friday = datetime(2027, 1, 1, 21, 0, tzinfo=C.KST)
    plan = dict(reel_plan(), inventory=[item])
    assert O.review(plan, caption, [item["url"]], friday) is False
    item["checked"] = "2026-12-20"
    with pytest.raises(ValueError, match="재확인"):
        O.review(plan, caption, [item["url"]], friday)


def test_carousel_first_card_must_be_photo():
    plan = carousel_plan()
    plan["cards"][0] = {"visual": "graphic"}
    with pytest.raises(ValueError, match="첫 장"):
        O.review(plan, CAPTION, [], TUESDAY)


def test_carousel_needs_five_cards():
    plan = carousel_plan()
    plan["cards"].pop()
    with pytest.raises(ValueError, match="5장"):
        O.review(plan, CAPTION, [], TUESDAY)


def test_same_clip_twice_in_one_carousel_rejected():
    plan = carousel_plan()
    plan["cards"][1]["clip_id"] = "20261226-01"
    with pytest.raises(ValueError, match="두 번"):
        O.review(plan, CAPTION, [], TUESDAY)


def test_reuse_limits():
    reel, carousel = reel_plan(), carousel_plan()
    # Clip 1: one reel, one carousel; its Threads use belongs to the reel only.
    carousel["threads_clip_id"] = "20261226-02"
    O.check_reuse("b", carousel, {"a": reel})
    O.check_reuse("a", reel, {"a": reel, "b": carousel})
    with pytest.raises(ValueError, match="릴스"):
        O.check_reuse("c", dict(reel, threads_clip_id="20261226-07"), {"a": reel})
    with pytest.raises(ValueError, match="캐러셀"):
        O.check_reuse("c", dict(carousel, threads_clip_id="20261226-07"), {"b": carousel})
    with pytest.raises(ValueError, match="스레드"):
        O.check_reuse("c", dict(carousel, threads_clip_id="20261226-01"), {"a": reel})


def video(path, seconds, source="testsrc2"):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"{source}{'=' if source == 'testsrc2' else ':'}s=1080x1920:r=10", "-t", str(seconds),
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-map_metadata", "-1",
                    str(path)], check=True)


def card(path, i):
    im = Image.new("RGB", (1080, 1350), "white")
    ImageDraw.Draw(im).rectangle((100 + 150 * i, 390, 300 + 150 * i, 780), fill=(40 * i, 90, 200 - 30 * i))
    im.save(path, "JPEG")


def texts(folder, plan):
    (folder / "caption.txt").write_text(CAPTION, encoding="utf-8")
    (folder / "threads.txt").write_text("칸막이 하나 넣었는데 꺼내기 쉬워졌어요", encoding="utf-8")
    (folder / "CREDITS.md").write_text("대표 촬영", encoding="utf-8")
    (folder / "editorial.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    Image.new("RGB", (1080, 1350), "#ddeeff").save(folder / "threads_01.jpg", "JPEG")
    return folder


@pytest.fixture
def no_faces(monkeypatch):
    monkeypatch.setattr(privacy, "faces", lambda im: [])


@pytest.fixture(scope="module")
def moving(tmp_path_factory):
    path = tmp_path_factory.mktemp("reel") / "moving.mp4"
    video(path, 7)
    return path


def reel_folder(folder, moving):
    (folder / "reel.mp4").write_bytes(moving.read_bytes())
    return texts(folder, reel_plan())


def carousel_folder(folder):
    for i in range(1, 6):
        card(folder / f"slide_{i:02}.jpg", i)
    return texts(folder, carousel_plan())


@pytest.mark.parametrize("seconds, ok", [(6.5, False), (7, True), (20, True), (20.5, False)])
def test_reel_length_7_to_20(tmp_path, no_faces, seconds, ok):
    video(tmp_path / "reel.mp4", seconds)
    texts(tmp_path, reel_plan())
    if ok:
        O.check_files(tmp_path, reel_plan())
    else:
        with pytest.raises(ValueError, match="7~20초"):
            O.check_files(tmp_path, reel_plan())


def test_static_first_two_seconds_rejected(tmp_path, no_faces):
    video(tmp_path / "reel.mp4", 7, "color=c=black")
    texts(tmp_path, reel_plan())
    with pytest.raises(ValueError, match="첫 2초"):
        O.check_files(tmp_path, reel_plan())


def test_carousel_files_pass_and_similar_photos_do_not(tmp_path, no_faces):
    carousel_folder(tmp_path)
    O.check_files(tmp_path, carousel_plan())
    # Graphic cards may share a layout; photo cards may not repeat a scene.
    (tmp_path / "slide_04.jpg").write_bytes((tmp_path / "slide_03.jpg").read_bytes())
    with pytest.raises(ValueError, match="같은 카드"):
        O.check_files(tmp_path, carousel_plan())
    card(tmp_path / "slide_04.jpg", 4)
    with Image.open(tmp_path / "slide_01.jpg") as im:
        im.save(tmp_path / "slide_02.jpg", "JPEG", quality=60)
    with pytest.raises(ValueError, match="같은 장면"):
        O.check_files(tmp_path, carousel_plan())


def test_similar_graphic_cards_are_allowed(tmp_path, no_faces):
    carousel_folder(tmp_path)
    with Image.open(tmp_path / "slide_03.jpg") as im:
        im.save(tmp_path / "slide_04.jpg", "JPEG", quality=60)
    O.check_files(tmp_path, carousel_plan())


def test_location_data_in_photo_rejected(tmp_path, no_faces):
    carousel_folder(tmp_path)
    exif = Image.Exif()
    exif[0x010F] = "Phone"
    Image.new("RGB", (1080, 1350)).save(tmp_path / "threads_01.jpg", "JPEG", exif=exif)
    with pytest.raises(ValueError, match="촬영 정보"):
        O.check_files(tmp_path, carousel_plan())


def test_face_in_reel_card_or_threads_rejected(tmp_path, monkeypatch, moving):
    reel, carousel = tmp_path / "reel", tmp_path / "carousel"
    reel.mkdir(), carousel.mkdir()
    reel_folder(reel, moving), carousel_folder(carousel)
    monkeypatch.setattr(privacy, "faces", lambda im: [(0, 0, 9, 9)] if im.size == (1080, 1920) else [])
    with pytest.raises(ValueError, match="릴스에 얼굴"):
        O.check_files(reel, reel_plan())
    third = Image.open(carousel / "slide_03.jpg").convert("RGB").tobytes()
    monkeypatch.setattr(privacy, "faces", lambda im: [(0, 0, 9, 9)] if im.convert("RGB").tobytes() == third else [])
    with pytest.raises(ValueError, match="slide_03.jpg에 얼굴"):
        O.check_files(carousel, carousel_plan())
    threads = Image.open(carousel / "threads_01.jpg").convert("RGB").tobytes()
    monkeypatch.setattr(privacy, "faces", lambda im: [(0, 0, 9, 9)] if im.convert("RGB").tobytes() == threads else [])
    with pytest.raises(ValueError, match="threads_01.jpg에 얼굴"):
        O.check_files(carousel, carousel_plan())


def test_personal_info_in_threads_rejected(tmp_path, no_faces):
    carousel_folder(tmp_path)
    (tmp_path / "threads.txt").write_text("문의는 010-1234-5678", encoding="utf-8")
    with pytest.raises(ValueError, match="개인정보"):
        O.check_files(tmp_path, carousel_plan())


def test_asset_names():
    common = {"caption.txt", "threads.txt", "threads_01.jpg", "CREDITS.md", "editorial.json"}
    assert set(O.asset_names("reel")) == common | {"reel.mp4"}
    assert set(O.asset_names("carousel", True)) == common | {f"slide_{i:02}.jpg" for i in range(1, 6)} | {
        "threads-reply.txt"}
    with pytest.raises(ValueError):
        O.asset_names("single_image")


def test_digest_changes_with_any_file(tmp_path):
    carousel_folder(tmp_path)
    names = O.asset_names("carousel")
    first = O.bundle_digest(tmp_path, names)
    assert first == O.bundle_digest(tmp_path, names[::-1])
    for name in names:
        original = (tmp_path / name).read_bytes()
        (tmp_path / name).write_bytes(original + b" ")
        assert O.bundle_digest(tmp_path, names) != first, name
        (tmp_path / name).write_bytes(original)
    assert O.bundle_digest(tmp_path, names) == first
