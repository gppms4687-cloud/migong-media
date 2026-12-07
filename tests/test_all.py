"""실제 계정에 아무것도 보내지 않는 테스트 (dry-run / 가짜 HTTP)."""
import json
import shutil
from types import SimpleNamespace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image

from insta_auto import config as C
from insta_auto import pipeline
from insta_auto.api import InstagramClient, ThreadsClient
from insta_auto.captions import RuleError, build_ig_caption, build_threads_text
from insta_auto.comments import draft_reply
from insta_auto.metadata import image_metadata_report, strip_image

EXAMPLE = C.ROOT / "content" / "2026-12-03_0730_example"


@pytest.fixture
def post_dir(tmp_path, monkeypatch):
    d = tmp_path / "content" / "2026-12-03_0730_t"
    shutil.copytree(EXAMPLE, d, ignore=shutil.ignore_patterns("out"))
    monkeypatch.setattr(pipeline, "STATE", tmp_path / "state.json")
    return d


def test_strip_removes_exif_gps_icc(tmp_path):
    src = tmp_path / "in.jpg"
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"
    exif[0x8825] = {1: "N", 2: (37.0, 23.0, 0.0)}  # GPS
    from PIL import ImageCms

    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (50, 40), "red").save(src, exif=exif.tobytes(), icc_profile=icc)
    assert image_metadata_report(src)  # 원본엔 메타데이터 있음
    out = strip_image(src, tmp_path / "out.jpg")
    assert image_metadata_report(out) == {}


def test_caption_4_lines_and_hashtag_rule():
    c = {"hook": "훅", "summary": "요약", "hashtags": ["a", "b", "c"]}
    cap = build_ig_caption(c)
    assert len(cap.split("\n")) == 5 and cap.split("\n")[2] == "" and cap.split("\n")[3].startswith("👉")
    with pytest.raises(RuleError):
        build_ig_caption({**c, "hashtags": ["a", "b"]})
    with pytest.raises(RuleError):
        build_ig_caption({**c, "hashtags": list("abcdef")})


def test_coupang_disclosure_added():
    c = {"hook": "훅", "summary": "요약", "hashtags": ["a", "b", "c"]}
    assert C.COUPANG_DISCLOSURE in build_ig_caption(c, coupang=True)
    text, _ = build_threads_text({"title": "x", "when": "y", "hashtags": ["a", "b", "c"]}, coupang=True)
    assert C.COUPANG_DISCLOSURE in text and "인포크" in text


def test_threads_format():
    text, topic = build_threads_text({"title": "겨울 간식", "when": "장보기 전에", "hashtags": ["유아간식", "b", "c"]})
    lines = text.split("\n")
    assert lines[0] == "겨울 간식 정리했어요✨"
    assert lines[1] == "저장해두셨다가 장보기 전에 꺼내보세요🙌"
    assert topic == "유아간식"


def test_build_check_and_dry_run_publish(post_dir):
    out = pipeline.build(post_dir)
    slides = sorted(out.glob("slide_*.jpg"))
    assert len(slides) == 3
    assert all(Image.open(p).size == (1080, 1080) for p in slides)
    assert (out / "reel.mp4").exists()
    assert [p for p in pipeline.check(post_dir) if "캐러셀 장수" not in p] == []  # 예시는 3장
    res = pipeline.publish_post(post_dir, C.Settings(), dry_run=True)
    assert {"ig_carousel", "ig_reel"} <= res.keys() and "threads" not in res
    assert not pipeline.STATE.exists()  # dry-run은 기록도 남기지 않음


def test_due_requires_approval(post_dir):
    now = datetime(2026, 12, 3, 7, 40, tzinfo=C.KST)
    assert pipeline.due_posts(post_dir.parent, now) == []
    pj = post_dir / "post.json"
    data = json.loads(pj.read_text(encoding="utf-8"))
    data["approved"] = True
    pj.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert pipeline.due_posts(post_dir.parent, now) == [post_dir]
    assert pipeline.due_posts(post_dir.parent, now - timedelta(hours=1)) == []  # 예약시간 전
    assert pipeline.due_posts(post_dir.parent, now + timedelta(hours=4)) == []  # 유예시간 지남


def test_bad_slot_rejected():
    with pytest.raises(ValueError):
        pipeline.slot_time({"slot": "2026-12-03 10:00"})


def test_live_client_sends_expected_requests(monkeypatch):
    from insta_auto import threads_policy
    monkeypatch.setattr(threads_policy, "PAUSED", False)  # protocol test uses FakeSession
    sent = []

    class FakeResp:
        status_code = 200
        content = b"1"

        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b

    class FakeSession:
        def request(self, method, url, params=None, timeout=None, **kw):
            sent.append((method, url, dict(params)))
            if method == "GET":
                return FakeResp({"status_code": "FINISHED"})
            if method == "DELETE":
                return FakeResp({"success": True, "deleted_id": url.rsplit("/", 1)[-1]})
            return FakeResp({"id": f"id{len(sent)}"})

    ig = InstagramClient("https://graph.instagram.com/v26.0", "TOKEN", "123", dry_run=False, session=FakeSession())
    kid = ig.image_container("https://x/1.jpg", alt_text="alt", carousel_item=True)
    ig.publish(ig.carousel_container([kid, kid], "cap"))
    assert sent[0][1] == "https://graph.instagram.com/v26.0/123/media"
    assert sent[0][2]["is_carousel_item"] == "true" and sent[0][2]["alt_text"] == "alt"
    assert sent[1][2]["media_type"] == "CAROUSEL"
    assert sent[2][1].endswith("/123/media_publish")

    sent.clear()
    ig_fb = InstagramClient("https://graph.facebook.com/v26.0", "TOKEN", "123", dry_run=False, session=FakeSession())
    assert ig_fb.delete_media("17929921104203052") == "17929921104203052"
    assert sent[0][0] == "DELETE"
    assert sent[0][1] == "https://graph.facebook.com/v26.0/17929921104203052"

    with pytest.raises(Exception, match="Facebook 로그인 방식"):
        InstagramClient("https://graph.instagram.com/v26.0", "TOKEN", "123").delete_media("17929921104203052")

    th = ThreadsClient("https://graph.threads.net/v1.0", "TOKEN", "9", dry_run=False, session=FakeSession())
    sent.clear()
    th.publish("c1")
    assert sent[0][1] == "https://graph.threads.net/v1.0/9/threads_publish"


def test_live_publish_is_github_actions_only(monkeypatch):
    from insta_auto.__main__ import _live

    args = SimpleNamespace(live=True)
    settings = SimpleNamespace(live_publish=True)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(SystemExit, match="GitHub Actions"):
        _live(args, settings)

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert _live(args, settings) is True


def test_live_publish_still_requires_repository_switch(monkeypatch):
    from insta_auto.__main__ import _live

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(SystemExit, match="LIVE_PUBLISH=yes"):
        _live(SimpleNamespace(live=True), SimpleNamespace(live_publish=False))


def test_no_dry_run_without_token():
    from insta_auto.api import ApiError

    with pytest.raises(ApiError):
        InstagramClient("https://graph.instagram.com/v26.0", None, "1", dry_run=False).publish("x")


def test_reply_draft_only():
    assert "인포크" in draft_reply("이거 얼마예요?")
    assert draft_reply("ㅎㅎ")


def test_coupang_link_check():
    from insta_auto.extras import check_coupang

    assert check_coupang("https://link.coupang.com/a/abc123") == []
    assert check_coupang("https://www.coupang.com/vp/products/123")
    assert check_coupang(None)


def test_story_and_inpock_thumb(tmp_path):
    from insta_auto.extras import render_inpock_thumb, render_story

    src = tmp_path / "s.jpg"
    Image.new("RGB", (1080, 1080), "pink").save(src)
    assert Image.open(render_story(src, tmp_path / "st.jpg")).size == (1080, 1920)
    assert Image.open(render_inpock_thumb(src, tmp_path / "t.jpg")).size == (900, 900)


def test_deal_dm_filter():
    from insta_auto.extras import summarize_deal_dms

    convs = [{"id": "c1", "messages": {"data": [
        {"from": {"id": "me"}, "message": "협찬 감사합니다"},
        {"from": {"id": "b", "username": "brand"}, "message": "안녕하세요 유아식 브랜드 협찬 제안드려요"},
        {"from": {"id": "x"}, "message": "사진 예뻐요"}]}}]
    out = summarize_deal_dms(convs, "me")
    assert len(out) == 1 and out[0]["from"] == "brand"


def test_auth_url():
    from insta_auto.api import InstagramLogin

    u = InstagramLogin("123", "sec", "https://localhost/cb").authorize_url()
    assert u.startswith("https://www.instagram.com/oauth/authorize?") and "instagram_business_content_publish" in u


def test_story_dry_run(post_dir):
    pj = post_dir / "post.json"
    data = json.loads(pj.read_text(encoding="utf-8"))
    data["story"] = {"enabled": True}
    pj.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    pipeline.build(post_dir)
    assert (post_dir / "out" / "story.jpg").exists()
    assert "ig_story" in pipeline.publish_post(post_dir, C.Settings(), dry_run=True)


def test_threads_raw_text():
    from insta_auto.captions import build_threads_text
    text, topic = build_threads_text({"text": "반찬 칸 정리했어요✨\n저장해두셨다가 꺼내보세요🙌\n#유아반찬 #냉장고정리"}, False)
    assert topic == "유아반찬" and text.startswith("반찬 칸")
