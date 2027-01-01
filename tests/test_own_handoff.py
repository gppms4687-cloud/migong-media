"""Transfer and publishing of owner-shot bundles. All platform calls are faked."""
import json
import subprocess
from datetime import datetime, timedelta

import pytest
from PIL import Image
from insta_auto import api, config as C, handoff as H, ownmedia as O, pipeline as P, privacy
from test_ownmedia import CAPTION, card, carousel_folder, carousel_plan, reel_folder, reel_plan, video

START = "2026-12-28"
APPROVED = "2026-12-28T10:00:00+09:00"
MONDAY = datetime(2026, 12, 28, 21, 5, tzinfo=C.KST)
TUESDAY = MONDAY + timedelta(days=1)


@pytest.fixture(scope="module")
def moving(tmp_path_factory):
    path = tmp_path_factory.mktemp("reel") / "moving.mp4"
    video(path, 7)
    return path


@pytest.fixture
def world(tmp_path, monkeypatch, moving):
    monkeypatch.setattr(privacy, "faces", lambda im: [])
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", START)
    topics, media = tmp_path / "topics", tmp_path / "media"
    (topics / "posts").mkdir(parents=True)
    media.mkdir()
    monkeypatch.setattr(C, "ROOT", media)
    monkeypatch.setattr(P, "STATE", media / "state" / "published.json")

    def make(fmt="reel", content_id=None, title=None, plan=None, **request):
        day = {"reel": "2026-12-28", "carousel": "2026-12-29"}[fmt]
        folder = topics / "posts" / (content_id or f"{day}-{fmt}")
        folder.mkdir()
        reel_folder(folder, moving) if fmt == "reel" else carousel_folder(folder)
        Image.new("RGB", (1080, 1350), {"reel": "#ddeeff", "carousel": "#ffeedd"}[fmt]).save(
            folder / "threads_01.jpg", "JPEG")
        plan = plan or (reel_plan() if fmt == "reel" else dict(carousel_plan(), threads_clip_id="20261226-02"))
        (folder / "editorial.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        (folder / "caption.txt").write_text(CAPTION.replace("칸을", f"{fmt} 칸을"), encoding="utf-8")
        write(folder, fmt, day, title or f"{fmt} 정리", request)
        return folder

    def write(folder, fmt, day, title, extra=()):
        names = O.bundle_names(folder, fmt)
        digest = O.bundle_digest(folder, names)
        week = topics / "approvals" / f"{START}.json"
        week.parent.mkdir(exist_ok=True)
        record = H.read_json(week) if week.exists() else {"schema": 1, "week": START, "items": {}}
        record["items"][folder.name] = {"digest": digest, "approved_at": APPROVED, "owner_words": "다 좋아"}
        H.dump(week, record)
        optional = ["fact-check.json"] if (folder / "fact-check.json").exists() else []
        H.dump(folder / H.REQUEST, {
            "schema": 2, "content_id": folder.name, "format": fmt, "mode": "scheduled", "slot": f"{day} 21:00",
            "title": title, "alts": [] if fmt == "reel" else [f"설명 {i}" for i in range(1, 6)],
            "approved_at": APPROVED, "week": START, "bundle_digest": digest,
            "sha256": {n: H.digest(folder / n) for n in names + optional},
            "threads_companion": {"alt": "정리한 칸", "product_verified": False}, "affiliate_links": [], **dict(extra)})
    make.write = write
    make.topics, make.media = topics, media
    return make


def staged(world, folder):
    return world.media / "content" / ("gpt-" + folder.name)


def edit(path, **changes):
    H.dump(path, {**H.read_json(path), **changes})


def test_reel_and_carousel_stage(world):
    reel, carousel = world("reel"), world("carousel")
    assert H.stage(reel, world.media, MONDAY) and H.stage(carousel, world.media, MONDAY)
    common = {"caption.txt", "threads_01.jpg"}
    for source, files in ((reel, common | {"reel.mp4"}), (carousel, common | set(O.CARDS))):
        folder = staged(world, source)
        assert {p.name for p in (folder / "out").iterdir()} == files
        assert {p.name for p in folder.iterdir()} == {"out", "post.json", "handoff.json"}
        public = (folder / "post.json").read_text(encoding="utf-8") + (folder / "handoff.json").read_text(encoding="utf-8")
        assert "꺼내기 쉬워졌다" not in public and "다 좋아" not in public  # private memo and owner's words
        H.verify(folder, MONDAY)
        assert H.stage(source, world.media, MONDAY) is False
    post = P.load_post(staged(world, reel))
    assert (post["feed_format"], post["reel"]["share_to_feed"], post["pillar"]) == ("reel_only", True, "home")
    post = P.load_post(staged(world, carousel))
    assert (post["feed_format"], post["reel"]["enabled"], len(post["slides"])) == ("carousel", False, 5)
    assert H.required_ids(post) == ("ig_carousel",) and H.required_ids({"handoff": {"schema": 1}}) == (
        "ig_carousel", "ig_reel")


def test_dormant_rejects_schema2(world, monkeypatch):
    folder = world()
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", None)
    with pytest.raises(ValueError, match="Own-footage schedule not started"):
        H.stage(folder, world.media, MONDAY)
    assert not (world.media / "content").exists()


def test_rejects_without_own_record(world):
    folder = world()
    plan = reel_plan()
    del plan["media"][0]["owner_shot"]
    (folder / "editorial.json").write_text(json.dumps(plan), encoding="utf-8")
    world.write(folder, "reel", START, "기록 없음")
    with pytest.raises(ValueError, match="직접 찍은"):
        H.stage(folder, world.media, MONDAY)


def test_rejects_without_weekly_approval(world):
    folder = world()
    week = world.topics / "approvals" / f"{START}.json"
    record = H.read_json(week)
    H.dump(week, {**record, "items": {}})
    with pytest.raises(ValueError, match="승인하지 않은"):
        H.stage(folder, world.media, MONDAY)
    week.unlink()
    with pytest.raises(ValueError, match="주간 승인 없음"):
        H.stage(folder, world.media, MONDAY)


def test_request_cannot_claim_another_approval_time(world):
    folder = world(approved_at="2026-12-28T09:00:00+09:00")
    with pytest.raises(ValueError, match="approval"):
        H.stage(folder, world.media, MONDAY)


def test_changed_file_is_rejected_even_with_a_new_request_hash(world):
    folder = world()
    (folder / "threads.txt").write_text("승인 뒤 바꾼 글", encoding="utf-8")
    q = H.read_json(folder / H.REQUEST)
    q["sha256"]["threads.txt"] = H.digest(folder / "threads.txt")
    q["bundle_digest"] = O.bundle_digest(folder, O.bundle_names(folder, "reel"))
    H.dump(folder / H.REQUEST, q)
    with pytest.raises(ValueError, match="승인 뒤 변경"):
        H.stage(folder, world.media, MONDAY)


def test_rejects_third_party_bundle(world):
    plan = reel_plan()
    plan["media"][0]["source_url"] = "https://example.org/photo.jpg"
    with pytest.raises(ValueError, match="외부 사진"):
        H.stage(world(plan=plan), world.media, MONDAY)


def test_immediate_mode_rejected(world):
    with pytest.raises(ValueError, match="scheduled only"):
        H.stage(world(mode="immediate", slot=None), world.media, MONDAY)


def test_fact_check_is_required_and_stays_private(world):
    plan = dict(reel_plan(), facts=[{"name": "입장료", "value": "무료", "url": "https://example.org/fee"}])
    folder = world(plan=plan)
    with pytest.raises(ValueError, match="게시 당일"):
        H.stage(folder, world.media, MONDAY)
    H.dump(folder / "fact-check.json", {"checked": START, "items": [dict(plan["facts"][0], unchanged=True)]})
    with pytest.raises(ValueError, match="게시 당일"):  # present but not part of the request
        H.stage(folder, world.media, MONDAY)
    world.write(folder, "reel", START, "입장료")
    H.stage(folder, world.media, MONDAY)
    assert not list(staged(world, folder).rglob("fact-check.json"))


def test_clip_used_in_another_request_is_rejected(world):
    world()
    second = world(content_id="2026-12-28-second", title="다른 제목")
    with pytest.raises(ValueError, match="이미 다른"):
        H.stage(second, world.media, MONDAY)


def test_same_title_or_caption_held(world):
    first = world()
    H.stage(first, world.media, MONDAY)
    plan = dict(carousel_plan(), threads_clip_id="20261226-02")
    same_title = world("carousel", title="reel  정리", plan=plan)
    with pytest.raises(ValueError, match="Existing topic title"):
        H.stage(same_title, world.media, MONDAY)
    (same_title / "caption.txt").write_bytes((first / "caption.txt").read_bytes())
    world.write(same_title, "carousel", "2026-12-29", "새 제목")
    with pytest.raises(ValueError, match="Existing caption"):
        H.stage(same_title, world.media, MONDAY)
    (same_title / "caption.txt").write_text(CAPTION, encoding="utf-8")
    world.write(same_title, "carousel", "2026-12-29", "새 제목")
    old = world.media / "content" / "older" / "out"
    old.mkdir(parents=True)
    (old / "slide_01.jpg").write_bytes((same_title / "slide_03.jpg").read_bytes())
    with pytest.raises(ValueError, match="Existing card bytes"):
        H.stage(same_title, world.media, MONDAY)
    card(old / "slide_01.jpg", 0)
    assert H.stage(same_title, world.media, MONDAY)


class Platform:
    """Fake Meta answers. Records every request that would leave this machine."""

    def __init__(self, monkeypatch):
        self.calls, self.fail_publish = [], False
        numbers = iter(range(1000, 9000))

        def answer(client, method, path, params=None, **kw):
            params = params or {}
            self.calls.append((type(client).__name__, method, path, params))
            if path == "me":
                return {"id": "77", "username": "migongmom_on_the_road"}
            if method == "GET" and path.endswith(("/media", "/threads")):
                return {"data": []}
            if method == "GET":
                return {"status_code": "FINISHED", "status": "FINISHED"}
            if path.endswith("media_publish") and self.fail_publish:
                raise api.ApiError("timeout")
            return {"id": str(next(numbers))}
        monkeypatch.setattr(api.InstagramClient, "_req", answer)
        monkeypatch.setattr(api.ThreadsClient, "_req", answer)
        monkeypatch.setattr(api.time, "sleep", lambda s: None)
        real = subprocess.run
        self.git = []

        def run(args, *a, **k):
            if args[0] == "git":
                self.git.append(args[1:])
                return subprocess.CompletedProcess(args, 0, "", "")
            return real(args, *a, **k)
        monkeypatch.setattr(subprocess, "run", run)
        for key, value in {"GITHUB_ACTIONS": "true", "GITHUB_REF": "refs/heads/main", "LIVE_PUBLISH": "yes",
                           "IG_ACCESS_TOKEN": "synthetic", "IG_USER_ID": "55", "THREADS_ACCESS_TOKEN": "synthetic",
                           "THREADS_USER_ID": "77", "MEDIA_HOST": "repo", "PUBLIC_BASE_URL": "https://media.example"}.items():
            monkeypatch.setenv(key, value)

    def posts(self, client, ending):
        return [p for c, m, path, p in self.calls if c == client and m == "POST" and path.endswith(ending)]


@pytest.fixture
def platform(world, monkeypatch):
    return Platform(monkeypatch)


def go(folder, now=MONDAY):
    H.publish(folder, True, now, allow_scheduled=True)


def test_reel_goes_to_profile_grid(world, platform):
    source = world()
    H.stage(source, world.media, MONDAY)
    go(staged(world, source))
    created = platform.posts("InstagramClient", "/media")
    assert [p["share_to_feed"] for p in created] == ["true"]
    # The old format keeps its reels off the grid.
    ig = api.InstagramClient("https://graph.example", "synthetic", "55", dry_run=False)
    folder = staged(world, source)
    P.publish_reel(folder.with_name("old"), {"reel": {"share_to_feed": True, "upload_method": "video_url"},
                                             "handoff": {"schema": 1}}, "글", ig, P.MediaHost(C.Settings(), True), {})
    assert platform.posts("InstagramClient", "/media")[-1]["share_to_feed"] == "false"


def test_owner_directed_reel_off_grid(world, platform):
    source = world()
    H.stage(source, world.media, MONDAY)
    folder = staged(world, source)
    post = H.read_json(folder / "post.json")
    post["reel"]["share_to_feed"] = False
    H.dump(folder / "post.json", post)
    marker = H.read_json(folder / "handoff.json")
    marker["sha256"]["post.json"] = H.digest(folder / "post.json")
    H.dump(folder / "handoff.json", marker)
    H.verify(folder, MONDAY)
    go(folder)
    created = platform.posts("InstagramClient", "/media")
    assert [p["share_to_feed"] for p in created] == ["false"]


def test_threads_follows_single_instagram_id(world, platform):
    for fmt, now, key in (("reel", MONDAY, "ig_reel"), ("carousel", TUESDAY, "ig_carousel")):
        source = world(fmt)
        H.stage(source, world.media, now)
        go(staged(world, source), now)
        row = P._state()["gpt-" + source.name]
        assert row[key] and row["threads"] and set(row) & {"ig_reel", "ig_carousel"} == {key}
    assert len(platform.posts("ThreadsClient", "threads_publish")) == 2
    assert len(platform.posts("InstagramClient", "media_publish")) == 2


def test_completed_reel_is_not_posted_twice(world, platform):
    source = world()
    H.stage(source, world.media, MONDAY)
    go(staged(world, source))
    before = len(platform.calls)
    go(staged(world, source))
    assert len(platform.calls) == before


def test_uncertain_reel_is_held(world, platform):
    source = world()
    H.stage(source, world.media, MONDAY)
    platform.fail_publish = True
    with pytest.raises(api.ApiError):
        go(staged(world, source))
    platform.fail_publish = False
    count = len(platform.posts("InstagramClient", "media_publish"))
    with pytest.raises(ValueError, match="reconcile"):
        go(staged(world, source))
    with pytest.raises(ValueError, match="reconcile"):
        H.publish(staged(world, source), True, MONDAY, allow_scheduled=True, allow_reel_recovery=True)
    assert len(platform.posts("InstagramClient", "media_publish")) == count
    assert platform.posts("ThreadsClient", "threads_publish") == []


def test_old_bundle_does_not_block_new_slot(world, monkeypatch, capsys):
    old = world.media / "content" / "gpt-2026-12-28-old"
    old.mkdir(parents=True)
    H.dump(old / H.MARKER, {"schema": 1, "content_id": old.name[4:], "mode": "scheduled", "slot": f"{START} 21:00",
                            "topics": []})
    H.dump(old / "post.json", {"slot": f"{START} 21:00", "handoff": {"schema": 1}})
    source = world()
    assert H.stage(source, world.media, MONDAY)
    sent = []
    monkeypatch.setattr(H, "publish", lambda folder, *a, **k: sent.append(folder.name))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return MONDAY
    monkeypatch.setattr(H, "datetime", Clock)
    assert H.main(["due"]) == 0 and sent == ["gpt-" + source.name]
    # Clearing the start date turns the new way off again, without a failure notice.
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", None)
    sent.clear()
    assert H.main(["due"]) == 0 and sent == [old.name]
    assert "skipped" in capsys.readouterr().out


def test_two_new_bundles_cannot_share_a_slot(world):
    H.stage(world(), world.media, MONDAY)
    plan = json.loads(json.dumps(reel_plan()).replace("20261226-01", "20261226-05"))
    second = world(content_id="2026-12-28-second", title="다른 제목", plan=plan)
    (second / "caption.txt").write_text(CAPTION.replace("칸을", "선반을"), encoding="utf-8")
    world.write(second, "reel", START, "다른 제목")
    with pytest.raises(ValueError, match="Existing scheduled slot"):
        H.stage(second, world.media, MONDAY)


def test_public_bundle_cannot_be_changed_after_transfer(world):
    source = world()
    H.stage(source, world.media, MONDAY)
    folder = staged(world, source)
    (folder / "out" / "caption.txt").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="Public bundle changed"):
        H.verify(folder, MONDAY)


def withdraw(world, folder, value=None):
    week = world.topics / "approvals" / f"{START}.json"
    record = H.read_json(week)
    record["items"][folder.name]["withdrawn"] = {"at": APPROVED, "owner_words": "올리지 마"} if value is None else value
    H.dump(week, record)


def test_one_run_transfers_every_open_request_and_reports_the_bad_one(world):
    bad = world(threads_companion={"alt": "", "product_verified": False})
    good = world("carousel")
    assert H.sync(world.topics, world.media, MONDAY) == 1
    assert staged(world, good).is_dir() and not staged(world, bad).exists()
    assert H.sync(world.topics, world.media, MONDAY + timedelta(hours=4)) == 0  # closed slots stay quiet


def test_sync_is_quiet_without_new_requests_and_loud_while_dormant(world, monkeypatch):
    assert H.sync(world.topics, world.media, MONDAY) == 0
    folder = world()
    assert H.sync(world.topics, world.media, MONDAY) == 0
    assert H.sync(world.topics, world.media, MONDAY) == 0
    other = world("carousel")
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", None)
    assert H.sync(world.topics, world.media, MONDAY) == 1
    assert staged(world, folder).is_dir() and not staged(world, other).exists()


def test_withdrawn_post_is_not_published(world, platform, capsys, monkeypatch):
    folder = world()
    H.sync(world.topics, world.media, MONDAY)
    withdraw(world, folder)
    assert H.sync(world.topics, world.media, MONDAY) == 0
    public = staged(world, folder)
    assert "올리지 마" not in (public / H.WITHDRAWN).read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="withdrawn"):
        go(public)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return MONDAY
    monkeypatch.setattr(H, "datetime", Clock)
    assert H.main(["due", "--live"]) == 0 and "withdrawn" in capsys.readouterr().out
    assert platform.posts("InstagramClient", "/media") == []
    withdraw(world, folder, False)  # approved again
    H.sync(world.topics, world.media, MONDAY)
    go(public)
    assert len(platform.posts("InstagramClient", "media_publish")) == 1


def test_withdrawn_before_transfer_never_reaches_the_public_repository(world):
    folder = world()
    withdraw(world, folder)
    assert H.sync(world.topics, world.media, MONDAY) == 0
    assert not staged(world, folder).exists()
    with pytest.raises(ValueError, match="취소"):
        H.stage(folder, world.media, MONDAY)


def test_replacement_can_use_the_slot_of_a_withdrawn_post(world):
    first = world()
    H.sync(world.topics, world.media, MONDAY)
    withdraw(world, first)
    second = world(content_id="2026-12-28-second", title="reel 정리")
    assert H.sync(world.topics, world.media, MONDAY) == 0
    assert staged(world, second).is_dir()


def test_withdrawal_after_publishing_is_reported(world, platform):
    folder = world()
    H.sync(world.topics, world.media, MONDAY)
    go(staged(world, folder))
    withdraw(world, folder)
    assert H.sync(world.topics, world.media, MONDAY) == 1


def test_owner_now_dispatch_publishes_approved_bundle_before_its_slot(world, platform):
    source = world()  # slot 2026-12-28 21:00
    H.stage(source, world.media, MONDAY)
    public = staged(world, source)
    early = MONDAY - timedelta(hours=5)
    with pytest.raises(ValueError, match="Scheduled post not due"):
        H.publish(public, True, early, allow_scheduled=True)
    H.publish(public, True, early, allow_scheduled=True, publish_now=True)
    row = P._state()["gpt-" + source.name]
    assert row["ig_reel"] and row["threads"]
    calls = len(platform.calls)
    # Already complete, so the original slot cannot publish the same bundle again.
    H.publish(public, True, MONDAY, allow_scheduled=True)
    assert len(platform.calls) == calls


def test_now_flag_only_comes_from_explicit_one_dispatch(world, monkeypatch):
    source = world()
    H.stage(source, world.media, MONDAY)
    public = staged(world, source)
    seen = []
    monkeypatch.setattr(H, "publish", lambda folder, *a, **k: seen.append(k))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return MONDAY
    monkeypatch.setattr(H, "datetime", Clock)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    assert H.main(["one", str(public), "--now"]) == 0
    assert seen[-1]["publish_now"] is True
    assert H.main(["one", str(public)]) == 0
    assert seen[-1]["publish_now"] is False
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")  # explicit manual dispatch of this folder
    assert H.main(["one", str(public)]) == 0
    assert seen[-1]["publish_now"] is True
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    assert H.main(["one", str(public)]) == 0
    assert seen[-1]["publish_now"] is False
