"""Offline tests: synthetic fixtures, no platform or paid API calls."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
import subprocess

import pytest
from PIL import Image
from insta_auto import handoff as H, pipeline, config as C


@pytest.fixture
def bundle(tmp_path):
    src = tmp_path / "private" / "2026-12-07-test-bundle"
    root = tmp_path / "media"
    src.mkdir(parents=True)
    root.mkdir()
    now = datetime(2026, 12, 7, 12, 0, tzinfo=C.KST)
    for i, n in enumerate(H.CARDS):
        Image.new("RGB", (1080, 1080), (i * 30, 80, 120)).save(src / n, "JPEG")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=black:s=1080x1920:r=10", "-t", "0.2", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-map_metadata", "-1",
                    str(src / "reel.mp4")], check=True)
    (src / "caption.txt").write_text("검수용 제목\n검수용 설명\n\n👉 저장하고 공유해 주세요\n#테스트 #육아 #검수", encoding="utf-8")
    (src / "CREDITS.md").write_text("Synthetic offline fixture", encoding="utf-8")
    (src / "threads.txt").write_text("Private draft only", encoding="utf-8")
    request = {
        "schema": 1, "content_id": src.name, "mode": "immediate", "slot": None,
        "approved_at": now.isoformat(), **{flag: True for flag in H.FLAGS},
        "topics": [{"title": f"독립 검수 주제 {i}", "alt": f"검수용 이미지 {i}"} for i in range(5)],
        "sha256": {name: H.digest(src / name) for name in H.PUBLIC + H.PRIVATE}
    }
    H.dump(src / H.REQUEST, request)
    return src, root, now, request


def test_transfer_exact_bytes_and_no_private_draft(bundle):
    src, root, now, req = bundle
    assert H.stage(src, root, now)
    dest = root / "content" / ("gpt-" + src.name)
    marker, post = H.verify(dest, now)
    assert post["approved"] is True
    assert post["threads"] == {"enabled": False}
    assert post["reel"]["share_to_feed"] is False
    assert set(p.name for p in (dest / "out").iterdir()) == set(H.PUBLIC)
    assert not (dest / "threads.txt").exists()
    assert not (dest / "CREDITS.md").exists()
    assert all(H.digest(dest / "out" / n) == req["sha256"][n] for n in H.PUBLIC)
    assert H.stage(src, root, now) is False
    assert not (root / "state").exists()


@pytest.mark.parametrize("flag", H.FLAGS)
def test_no_unapproved_or_unreviewed_transfer(bundle, flag):
    src, root, now, req = bundle
    req[flag] = False
    H.dump(src / H.REQUEST, req)
    with pytest.raises(ValueError, match="approval"):
        H.stage(src, root, now)
    assert not (root / "content").exists()


def test_tampered_approved_asset_rejected(bundle):
    src, root, now, _ = bundle
    (src / "caption.txt").write_text("modified", encoding="utf-8")
    with pytest.raises(ValueError, match="Approved bytes changed"):
        H.stage(src, root, now)


def test_duplicate_under_different_folder_rejected(bundle):
    import shutil
    src, root, now, req = bundle
    assert H.stage(src, root, now)
    other = src.parent / "2026-12-07-different-slug"
    shutil.copytree(src, other)
    req["content_id"] = other.name
    H.dump(other / H.REQUEST, req)
    with pytest.raises(ValueError, match="Existing caption|Existing card"):
        H.stage(other, root, now)


def test_staged_bytes_are_immutable(bundle):
    src, root, now, _ = bundle
    H.stage(src, root, now)
    dest = root / "content" / ("gpt-" + src.name)
    (dest / "out" / "caption.txt").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="Public bundle changed"):
        H.verify(dest, now)


def test_scheduled_early_or_expired_request_cannot_publish(bundle, monkeypatch):
    src, root, now, req = bundle
    req.update(mode="scheduled", slot="2026-12-07 13:00")
    H.dump(src / H.REQUEST, req)
    H.stage(src, root, now)
    dest = root / "content" / ("gpt-" + src.name)
    monkeypatch.setattr(pipeline, "STATE", root / "state" / "published.json")
    monkeypatch.setattr(H, "InstagramClient", Mock(side_effect=AssertionError("unexpected network")))
    with pytest.raises(ValueError, match="Scheduled post not due"):
        H.publish(dest, True, now, allow_scheduled=True)
    with pytest.raises(ValueError, match="expired"):
        H.publish(dest, True, now + timedelta(hours=5), allow_scheduled=True)


def test_dry_run_and_legacy_paths_do_not_post(bundle, monkeypatch):
    src, root, now, _ = bundle
    H.stage(src, root, now)
    dest = root / "content" / ("gpt-" + src.name)
    monkeypatch.setattr(pipeline, "STATE", root / "state" / "published.json")
    monkeypatch.setattr(H, "InstagramClient", Mock(side_effect=AssertionError("unexpected network")))
    H.publish(dest, False, now)
    assert pipeline.due_posts(root / "content", now.replace(hour=8)) == []
    with pytest.raises(RuntimeError, match="verified handoff"):
        pipeline.publish_post(dest, C.Settings(), dry_run=False)


def test_live_publisher_rejects_local_or_partial_state(bundle, monkeypatch):
    src, root, now, _ = bundle
    H.stage(src, root, now)
    dest = root / "content" / ("gpt-" + src.name)
    state = root / "state" / "published.json"
    monkeypatch.setattr(pipeline, "STATE", state)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(ValueError, match="main GitHub Actions"):
        H.publish(dest, True, now)
    state.parent.mkdir()
    H.dump(state, {dest.name: {"ig_carousel": "123"}})
    with pytest.raises(ValueError, match="Partial"):
        H.publish(dest, True, now)


def test_recent_duplicate_and_journal_order(bundle, monkeypatch):
    src, root, now, _ = bundle
    H.stage(src, root, now)
    dest = root / "content" / ("gpt-" + src.name)
    monkeypatch.setattr(C, "ROOT", root)
    monkeypatch.setattr(pipeline, "STATE", root / "state" / "published.json")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("LIVE_PUBLISH", "yes")
    monkeypatch.setenv("IG_ACCESS_TOKEN", "synthetic-token-not-real")
    monkeypatch.setenv("IG_USER_ID", "123")
    client = Mock()
    client._req.return_value = {"data": [{"caption": (dest / "out" / "caption.txt").read_text(encoding="utf-8")}]}
    monkeypatch.setattr(H, "InstagramClient", Mock(return_value=client))
    journal, publisher = Mock(), Mock()
    monkeypatch.setattr(H, "journal", journal)
    monkeypatch.setattr(pipeline, "publish_post", publisher)
    with pytest.raises(ValueError, match="Matching recent"):
        H.publish(dest, True, now)
    journal.assert_not_called()
    publisher.assert_not_called()
    client._req.return_value = {"data": []}
    order = []
    journal.side_effect = lambda *args: order.append("journal")
    publisher.side_effect = lambda *a, **kw: order.append("publish") or {"ig_carousel": "123", "ig_reel": "456"}
    H.publish(dest, True, now)
    assert order == ["journal", "publish"]
    assert publisher.call_args.kwargs == {"dry_run": False, "handoff_authorized": True}


def test_failed_journal_never_reaches_publish(bundle, monkeypatch):
    src, root, now, _ = bundle
    H.stage(src, root, now)
    dest = root / "content" / ("gpt-" + src.name)
    monkeypatch.setattr(C, "ROOT", root)
    monkeypatch.setattr(pipeline, "STATE", root / "state" / "published.json")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("LIVE_PUBLISH", "yes")
    monkeypatch.setenv("IG_ACCESS_TOKEN", "synthetic-token-not-real")
    monkeypatch.setenv("IG_USER_ID", "123")
    client = Mock()
    client._req.return_value = {"data": []}
    monkeypatch.setattr(H, "InstagramClient", Mock(return_value=client))
    monkeypatch.setattr(H, "journal", Mock(side_effect=RuntimeError("git push failed")))
    publisher = Mock()
    monkeypatch.setattr(pipeline, "publish_post", publisher)
    with pytest.raises(RuntimeError, match="git push failed"):
        H.publish(dest, True, now)
    publisher.assert_not_called()


@pytest.mark.parametrize("scenario", ["new", "existing", "ambiguous", "wrong_feed", "prior_request", "container_error"])
def test_explicit_reel_recovery_only(bundle, monkeypatch, scenario):
    src, root, now, _ = bundle
    H.stage(src, root, now)
    folder = root / "content" / ("gpt-" + src.name)
    marker, post = H.verify(folder, now)
    monkeypatch.setattr(C, "ROOT", root)
    monkeypatch.setattr(pipeline, "STATE", root / "state" / "published.json")
    journal = root / "state" / "handoff_attempts" / (folder.name + ".json")
    journal.parent.mkdir(parents=True)
    H.dump(journal, {"content_id": marker["content_id"], "request_sha256": marker["source_request_sha256"],
                     "started_at": now.isoformat()})
    caption = (src / "caption.txt").read_text().strip()
    row = {"ig_carousel": "111"}
    feed = {"id": "111", "caption": caption, "media_type": "CAROUSEL_ALBUM", "media_product_type": "FEED",
            "timestamp": now.isoformat()}
    reel = {**feed, "id": "222", "media_type": "VIDEO", "media_product_type": "REELS"}
    entries = [feed]
    if scenario == "existing":
        entries.insert(0, reel)
    elif scenario == "ambiguous":
        entries += [reel, {**reel, "id": "555"}]
    elif scenario == "wrong_feed":
        entries = [{**feed, "id": "333"}]
    elif scenario == "prior_request":
        prior = root / "state" / "reel_recovery_attempts" / (folder.name + ".json")
        prior.parent.mkdir()
        H.dump(prior, {"reel_container": "2220"})
    elif scenario == "container_error":
        row["_ig_reel_container"] = "1234"
    state = {folder.name: row}
    ig = Mock(dry_run=False)
    ig._req.side_effect = [{"data": entries}, {"status_code": "ERROR"}]
    ig.reel_container_from_url.return_value = "2220"
    ig.publish.return_value = "222"
    settings = C.Settings(ig_user_id="1111", media_host="repo", public_base_url="https://media.example")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)  # Git checkpoint is covered by the retry tests.
    git = Mock()
    monkeypatch.setattr(H, "git", git)

    if scenario in {"ambiguous", "wrong_feed", "prior_request"}:
        with pytest.raises(ValueError):
            H.recover_reel(folder, marker, post, state, ig, settings)
        ig.reel_container_from_url.assert_not_called()
        ig.publish.assert_not_called()
        return
    def confirmed_publish(*args):
        assert H.read_json(root / "state/reel_recovery_attempts" / (folder.name + ".json"))["reel_container"] == "2220"
        assert pipeline._state()[folder.name]["_ig_reel_container"] == "2220"
        return "222"
    ig.publish.side_effect = confirmed_publish
    H.recover_reel(folder, marker, post, state, ig, settings)
    if scenario == "existing":
        ig.publish.assert_not_called()
        ig.reel_container_from_url.assert_not_called()
    else:
        ig.reel_container_from_url.assert_called_once()
        assert ig.reel_container_from_url.call_args.kwargs["share_to_feed"] is False
        ig.publish.assert_called_once_with("2220", caption, "VIDEO")
    assert pipeline._state()[folder.name]["ig_reel"] == "222"
    assert pipeline._state()[folder.name]["ig_carousel"] == "111"
    ig.image_container.assert_not_called()
    ig.carousel_container.assert_not_called()


def test_new_bundle_requires_review_and_motion(bundle):
    src,root,now,q=bundle
    now=now.replace(day=12)
    q["approved_at"]=now.isoformat()
    H.dump(src/H.REQUEST,q)
    with pytest.raises(ValueError,match="v3 review"):
        H.stage(src,root,now)
    with pytest.raises(ValueError,match="4:5"):
        H.editorial.audit(src)


def test_seven_publication_slots_and_same_slot_repair():
    day = "2026-12-16"
    slots = ("01:00", "04:00", "08:00", "11:00", "14:00", "17:00", "21:00")
    assert tuple(C.upload_slots_for(day)) == slots
    for hour in slots:
        assert pipeline.slot_time({"slot": f"{day} {hour}"}).strftime("%H:%M") == hour
    assert pipeline.slot_time({"slot": "2026-12-15 13:00"}).hour == 13
    with pytest.raises(ValueError):
        pipeline.slot_time({"slot": f"{day} 13:00"})
    slot = pipeline.slot_time({"slot": f"{day} 11:00"})
    repaired = slot + timedelta(minutes=20)
    H.check_window("scheduled", repaired, slot, repaired)
    closed = slot + timedelta(hours=3)
    with pytest.raises(ValueError):
        H.check_window("scheduled", closed, slot, closed)


def test_old_format_is_closed_from_the_start_day(bundle, monkeypatch):
    src, root, now, _ = bundle
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", now.date().isoformat())
    with pytest.raises(ValueError, match="Old format is closed"):
        H.stage(src, root, now)
    assert not (root / "content").exists()


def immediate_carousel(root, now, cards=8):
    """Schema 3: an owner-requested immediate carousel with its own card count, no reel."""
    folder = root / "content" / "gpt-2026-12-28-test-carousel"
    out = folder / "out"
    out.mkdir(parents=True)
    for i in range(1, cards + 1):
        Image.new("RGB", (1080, 1350), (i * 20, 120, 90)).save(out / f"slide_{i:02d}.jpg", "JPEG", quality=90)
    caption = "첫 줄 훅이에요\n둘째 줄 설명이에요\n\n👉 저장해 두세요\n#테스트 #육아 #검수"
    (out / "caption.txt").write_text(caption, encoding="utf-8")
    Image.new("RGB", (1080, 1080), (240, 240, 240)).save(out / "threads_01.jpg", "JPEG", quality=90)
    cap = {"hook": "첫 줄 훅이에요", "summary": "둘째 줄 설명이에요",
           "cta": "👉 저장해 두세요", "hashtags": ["#테스트", "#육아", "#검수"]}
    post = {
        "slot": "2026-12-28 01:00", "approved": True, "ai_generated": False, "feed_format": "carousel",
        "slides": [{"type": "prebuilt", "image": f"out/slide_{i:02d}.jpg", "alt": f"카드 {i} 설명"}
                   for i in range(1, cards + 1)],
        "reel": {"enabled": False}, "caption": cap, "threads": {"enabled": False},
        "coupang": {"enabled": False, "items": []},
        "handoff": {"schema": 3, "content_id": "2026-12-28-test-carousel", "mode": "immediate"},
        "threads_companion": {"alt": "카드 두 장을 나란히 놓은 그림", "product_verified": False,
                              "body": "스레드 본문이에요", "reply": ""},
    }
    H.dump(folder / "post.json", post)
    names = [f"out/slide_{i:02d}.jpg" for i in range(1, cards + 1)] + ["out/caption.txt", "out/threads_01.jpg"]
    H.dump(folder / H.MARKER, {
        "schema": 3, "content_id": "2026-12-28-test-carousel", "mode": "immediate",
        "approved_at": now.isoformat(), "slot": "2026-12-28 01:00",
        "source_request_sha256": "0" * 64, "topics": [f"주제 {i}" for i in range(cards)],
        "sha256": {**{n: H.digest(folder / n) for n in names}, "post.json": H.digest(folder / "post.json")},
    })
    return folder


def test_immediate_carousel_schema3_accepts_eight_cards_without_reel(tmp_path, monkeypatch):
    now = datetime(2026, 12, 28, 1, 10, tzinfo=C.KST)
    root = tmp_path / "media"
    folder = immediate_carousel(root, now)
    monkeypatch.setattr(pipeline, "STATE", root / "state" / "published.json")
    monkeypatch.setattr(H, "InstagramClient", Mock(side_effect=AssertionError("unexpected network")))
    marker, post = H.verify(folder, now)
    assert len(post["slides"]) == 8 and post["reel"] == {"enabled": False}
    assert H.required_ids(post) == ("ig_carousel",)
    H.publish(folder, False, now)
    (folder / "out" / "slide_08.jpg").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="Public bundle changed"):
        H.verify(folder, now)


def test_explicit_withdrawn_replacement_requires_same_slot_no_attempt(tmp_path):
    src = tmp_path / "source" / "posts" / "2026-12-29-new-outing"
    prior = src.parent / "2026-12-29-old-outing"
    prior.mkdir(parents=True)
    src.mkdir()
    root = tmp_path / "media"
    dest = root / "content" / ("gpt-" + prior.name)
    dest.mkdir(parents=True)
    request = {"content_id": prior.name, "mode": "scheduled", "slot": "2026-12-29 21:00"}
    H.dump(prior / H.REQUEST, request)
    H.dump(dest / H.MARKER, {"schema": 1, **request, "source_request_sha256": H.digest(prior / H.REQUEST)})
    new = {**request, "content_id": src.name, "resubmit_of": prior.name}
    with pytest.raises(ValueError, match="Missing"):
        H.withdrawn_replacement(src, new, root, {})
    H.dump(dest / H.WITHDRAWN, {"withdrawn": True})
    assert H.withdrawn_replacement(src, new, root, {}) == dest
    assert H.withdrawn_replacement(src, request, root, {}) is None
    with pytest.raises(ValueError, match="retain"):
        H.withdrawn_replacement(src, dict(new, slot="2026-12-30 21:00"), root, {})
    with pytest.raises(ValueError, match="publication or attempt"):
        H.withdrawn_replacement(src, new, root, {dest.name: {"ig_carousel": "123"}})
    attempts = root / "state" / "handoff_attempts"
    attempts.mkdir(parents=True)
    H.dump(attempts / (dest.name + ".json"), {})
    with pytest.raises(ValueError, match="publication or attempt"):
        H.withdrawn_replacement(src, new, root, {})
    assert (dest / H.WITHDRAWN).is_file()
