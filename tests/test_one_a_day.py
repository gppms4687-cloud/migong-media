"""Four-week trial: one outing post a day at 21:00."""
from datetime import datetime

import pytest
from insta_auto import config as C, editorial as E, handoff as H
from test_own_schedule import due, old_bundle  # noqa: F401
from test_handoff import bundle  # noqa: F401

START = "2026-12-28"
PHOTO = {"source_url": "https://example.org/photo", "license": "CC BY 4.0", "commercial_use": True}


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=C.KST)


@pytest.fixture(autouse=True)
def started(monkeypatch):
    monkeypatch.setattr(E, "ONE_A_DAY_START", START)


def plan(**change):
    return {"category": "나들이", "photos": [dict(PHOTO, source_url=f"https://example.org/photo/{i}") for i in range(5)], **change}


def test_only_2100_outings_from_the_start_day():
    E.check_one_a_day(plan(), at("2026-12-28 21:00"))
    E.check_one_a_day({"category": "여행"}, at("2026-12-27 17:00"))
    with pytest.raises(ValueError, match="21:00"):
        E.check_one_a_day(plan(), at("2026-12-28 17:00"))
    with pytest.raises(ValueError, match="나들이"):
        E.check_one_a_day(plan(category="생활정보"), at("2026-12-28 21:00"))


@pytest.mark.parametrize("change", [{"license": None}, {"license": " "}, {"license": "CC BY-NC 4.0"},
                                    {"license": "CC BY-ND 4.0"}, {"license": "공공누리 제2유형"},
                                    {"commercial_use": None}, {"source_url": "http://example.org/a"}])
def test_photos_need_a_recorded_permission(change):
    bad = plan()
    bad["photos"][3].update(change)
    with pytest.raises(ValueError, match="사진 4"):
        E.check_one_a_day(bad, at("2026-12-28 21:00"))
    with pytest.raises(ValueError, match="사진 기록 5건"):
        E.check_one_a_day(plan(photos=[]), at("2026-12-28 21:00"))


def test_own_photo_and_public_licence_pass():
    ok = plan()
    ok["photos"][0] = {"own_photo": True, "original_sha256": "a" * 64}
    ok["photos"][1]["license"] = "공공누리 제1유형"
    E.check_one_a_day(ok, at("2026-12-28 21:00"))


def test_other_slots_are_skipped_and_silent(due, tmp_path, capsys):
    old_bundle(tmp_path, "2026-12-28 17:00")
    assert due("2026-12-28 17:10") == (0, [])
    assert "skipped: outside the one-a-day schedule" in capsys.readouterr().out
    assert due("2026-12-28 11:10")[0] == 0


def test_missing_2100_post_is_still_reported(due, tmp_path):
    assert due("2026-12-28 21:10")[0] == 1
    assert due("2026-12-27 17:10")[0] == 1
    folder = old_bundle(tmp_path, "2026-12-28 21:00")
    assert due("2026-12-28 21:10") == (0, [folder.name])


def test_owner_requested_immediate_post_is_not_limited():
    assert H.skip_reason({"schema": 1, "mode": "immediate", "slot": "2026-12-28 01:00"}) is None


@pytest.mark.parametrize("mode", ["scheduled", "immediate"])
def test_transfer_checks_scheduled_bundles_only(bundle, monkeypatch, mode):
    src, root, now, q = bundle
    now = now.replace(day=16)
    H.dump(src / "editorial.json", plan())
    q.update(editorial_version=3, mode=mode, slot="2026-12-16 21:00" if mode == "scheduled" else None,
             approved_at=now.isoformat())
    q["sha256"]["editorial.json"] = H.digest(src / "editorial.json")
    H.dump(src / H.REQUEST, q)
    seen = []
    monkeypatch.setattr(E, "check_one_a_day", lambda p, slot: seen.append((p["category"], slot.hour)))
    monkeypatch.setattr(E, "review", lambda *a: H.require(False, "stop here"))
    with pytest.raises(ValueError, match="stop here"):
        H.stage(src, root, now)
    assert seen == ([("나들이", 21)] if mode == "scheduled" else [])
