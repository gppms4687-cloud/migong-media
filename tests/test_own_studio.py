"""Reels and cards from the owner's phone footage. Synthetic clips only."""
import json
import subprocess
import wave

import numpy as np
import pytest
from PIL import Image
from insta_auto import own_studio as S, ownmedia as O
from insta_auto.metadata import image_metadata_report, video_metadata_report


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def footage(tmp_path_factory):
    d = tmp_path_factory.mktemp("footage")
    x264 = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p")
    # A normal upright phone clip with sound and location data.
    ff("-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30:d=6", "-f", "lavfi", "-i", "sine=1000:d=6:r=48000",
       "-af", "volume=8", *x264, "-c:a", "aac", "-metadata", "location=+37.5665+126.9780/",
       "-metadata", "creation_time=2026-12-26T10:00:00Z", d / "phone.mp4")
    ff("-i", d / "phone.mp4", "-t", "2", "-c", "copy", d / "short.mp4")
    ff("-f", "lavfi", "-i", "color=c=0x208040:s=1080x1920:r=30:d=6", *x264, d / "plain.mp4")
    # Upright picture is red over blue. Phones store it sideways and add a rotation flag.
    ff("-f", "lavfi", "-i", "color=c=blue:s=1080x1920:r=30:d=6,drawbox=0:0:1080:960:red:fill,transpose=1",
       *x264, d / "sideways.mp4")
    ff("-display_rotation", "90", "-i", d / "sideways.mp4", "-c", "copy", d / "rotated.mp4")
    ff("-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30:d=4", "-pix_fmt", "yuv420p10le", "-c:v", "libx265",
       "-preset", "ultrafast", "-x265-params", "log-level=none:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc",
       d / "hdr.mov")
    Image.linear_gradient("L").resize((3000, 4000)).convert("RGB").save(d / "photo.jpg")
    return d


def spec(*files, seconds=3.0, **extra):
    return {"pillar": "home", "question": "냉장고 이 칸, 왜 늘 꽉 찰까요?", "cta": "같은 고민인 친구에게 보내주세요",
            "scenes": [{"file": f, "start": 0.5, "seconds": seconds, "text": f"칸을 나눠요 {i}"}
                       for i, f in enumerate(files, 1)], **extra}


def frame(video, at, folder):
    path = folder / f"frame-{at}.png"
    ff("-ss", at, "-i", video, "-frames:v", 1, path)
    return Image.open(path).convert("RGB")


def probe(video, entries):
    return json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", entries, "-of", "json",
                                               str(video)]))


def test_reel_spec(footage, tmp_path):
    target = tmp_path / "reel.mp4"
    info = S.reel(spec("phone.mp4", "phone.mp4", "phone.mp4"), footage, target)
    data = probe(target, "stream=codec_type,codec_name,width,height,pix_fmt:format=duration")
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    assert (video["codec_name"], video["width"], video["height"], video["pix_fmt"]) == ("h264", 1080, 1920, "yuv420p")
    assert float(data["format"]["duration"]) == pytest.approx(9, abs=.1)
    assert info["voice"] is False and info["track"]
    O.check_reel(target)
    assert video_metadata_report(footage / "phone.mp4") and video_metadata_report(target) == {}


def test_question_is_on_the_first_frame_and_app_buttons_stay_clear(footage, tmp_path):
    target = tmp_path / "reel.mp4"
    S.reel(spec("plain.mp4", "plain.mp4", seconds=3.5), footage, target)
    for at in (0, 6.8):
        picture = np.asarray(frame(target, at, tmp_path)).astype(int)
        changed = abs(picture - picture[5, 5]).max(axis=2) > 40
        assert changed[230:1440, :850].sum() > 20000, at
        assert not changed[:230].any() and not changed[1440:].any() and not changed[:, 850:].any(), at


def test_rotated_phone_clip_is_upright(footage, tmp_path):
    target = tmp_path / "reel.mp4"
    S.reel(spec("rotated.mp4", "rotated.mp4", seconds=3.5), footage, target)
    picture = frame(target, 3, tmp_path)
    top, bottom = picture.getpixel((1000, 100)), picture.getpixel((1000, 1800))
    assert top[0] > 150 > top[2] and bottom[2] > 150 > bottom[0]


def test_hdr_clip_becomes_normal_colour(footage, tmp_path):
    target = tmp_path / "reel.mp4"
    S.reel(spec("hdr.mov", "hdr.mov", "hdr.mov"), footage, target)
    video = probe(target, "stream=codec_type,color_transfer,pix_fmt")["streams"][0]
    assert video["pix_fmt"] == "yuv420p" and video.get("color_transfer") in (None, "unknown", "bt709")


def test_short_clip_rejected(footage, tmp_path):
    with pytest.raises(ValueError, match="촬영본이 짧습니다"):
        S.reel(spec("phone.mp4", "short.mp4", "phone.mp4"), footage, tmp_path / "reel.mp4")
    assert not (tmp_path / "reel.mp4").exists()


def tone(video, folder):
    path = folder / (video.stem + ".wav")
    ff("-i", video, "-ac", 1, "-ar", 48000, "-c:a", "pcm_s16le", path)
    with wave.open(str(path)) as w:
        data = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float)
    power = abs(np.fft.rfft(data))
    hz = np.fft.rfftfreq(len(data), 1 / 48000)
    return power[(hz > 990) & (hz < 1010)].max() / power.max()


def test_original_sound_removed(footage, tmp_path):
    target = tmp_path / "reel.mp4"
    S.reel(spec("phone.mp4", "phone.mp4", "phone.mp4"), footage, target)
    assert tone(footage / "phone.mp4", tmp_path) > .9 and tone(target, tmp_path) < .05


@pytest.mark.parametrize("files, seconds", [(2, 3.0), (5, 4.5)])
def test_total_outside_7_20_rejected(footage, tmp_path, files, seconds):
    with pytest.raises(ValueError, match="7~20초"):
        S.reel(spec(*["phone.mp4"] * files, seconds=seconds), footage, tmp_path / "reel.mp4")


def test_one_scene_and_outside_files_rejected(footage, tmp_path):
    with pytest.raises(ValueError, match="두 장면"):
        S.reel(spec("phone.mp4", seconds=8), footage, tmp_path / "reel.mp4")
    with pytest.raises(ValueError, match="파일 이름"):
        S.reel(spec("../phone.mp4", "phone.mp4", "phone.mp4"), footage, tmp_path / "reel.mp4")


def test_long_caption_is_refused_instead_of_shrunk(footage, tmp_path):
    long = spec("phone.mp4", "phone.mp4", "phone.mp4")
    long["scenes"][1]["text"] = "아주 긴 자막 " * 20
    with pytest.raises(ValueError, match="문구 길이"):
        S.reel(long, footage, tmp_path / "reel.mp4")


def cards():
    rows = [["1칸", "자주 꺼내는 것"], ["2칸", "반찬통"], ["3칸", "소스"]]
    return {"pillar": "outing", "question": "겨울 외출 가방, 뭐부터 챙길까요?", "cta": "나갈 때 다시 보게 저장해요", "cards": [
        {"visual": "photo", "file": "photo.jpg", "heading": "겨울 외출 가방, 뭐부터 챙길까요?", "rows": []},
        {"visual": "photo", "file": "phone.mp4", "at": 1.0, "heading": "먼저 넣는 것", "rows": rows},
        {"visual": "graphic", "heading": "다음에 넣는 것", "rows": rows},
        {"visual": "graphic", "heading": "빼도 되는 것", "rows": rows[:2]},
        {"visual": "graphic", "heading": "나가기 전 확인", "rows": rows}]}


def test_card_photo_and_graphic(footage, tmp_path):
    data = cards()
    seen = []
    for i in range(1, 6):
        im = S.card(data, footage, i)
        assert im.size == (1080, 1350)
        account = np.asarray(im.crop(S.ACCOUNT_BOX).convert("L"))
        assert account.min() < 140 < account.max()  # the account name is drawn there
        seen.append(im.tobytes())
    assert len(set(seen)) == 5
    # The first photo card shows the owner's picture, not an empty frame.
    assert np.asarray(S.card(data, footage, 1).crop((100, 390, 980, 780)).convert("L")).std() > 10


def test_photo_taken_sideways_is_upright(footage, tmp_path):
    im = Image.new("RGB", (1600, 1200), "blue")
    im.paste("red", (0, 0, 800, 1200))
    exif = Image.Exif()
    exif[0x0112] = 6  # shown rotated 90 degrees clockwise: the left side is the top
    im.save(tmp_path / "turned.jpg", exif=exif)
    S.threads_image(tmp_path / "turned.jpg", tmp_path / "threads_01.jpg")
    with Image.open(tmp_path / "threads_01.jpg") as out:
        assert out.size == (1080, 1350) and image_metadata_report(tmp_path / "threads_01.jpg") == {}
        assert out.getpixel((540, 100))[0] > 200 and out.getpixel((540, 1250))[2] > 200


def test_unreadable_photo_has_a_clear_message(tmp_path):
    (tmp_path / "IMG_1.HEIC").write_bytes(b"not a jpeg")
    with pytest.raises(ValueError, match="JPG"):
        S.threads_image(tmp_path / "IMG_1.HEIC", tmp_path / "threads_01.jpg")


def test_command_makes_every_file(footage, tmp_path):
    path = tmp_path / "spec.json"
    path.write_text(json.dumps({**cards(), "threads": {"file": "phone.mp4", "at": 2.0}}, ensure_ascii=False),
                    encoding="utf-8")
    S.main([str(path), "--source", str(footage), "--out", str(tmp_path / "out")])
    assert {p.name for p in (tmp_path / "out").iterdir()} == {*O.CARDS, "threads_01.jpg"}
    for name in [*O.CARDS, "threads_01.jpg"]:
        assert image_metadata_report(tmp_path / "out" / name) == {}
    path.write_text(json.dumps({**spec(*["phone.mp4"] * 3), "threads": {"file": "photo.jpg"}}, ensure_ascii=False),
                    encoding="utf-8")
    S.main([str(path), "--source", str(footage), "--out", str(tmp_path / "reel")])
    assert {p.name for p in (tmp_path / "reel").iterdir()} == {"reel.mp4", "reel.music.json", "threads_01.jpg"}


def test_photo_comment_is_removed(tmp_path):
    Image.new("RGB", (1200, 1600), "red").save(tmp_path / "note.jpg", comment=b"shot at home")
    assert image_metadata_report(tmp_path / "note.jpg")
    S.threads_image(tmp_path / "note.jpg", tmp_path / "threads_01.jpg")
    assert image_metadata_report(tmp_path / "threads_01.jpg") == {}
