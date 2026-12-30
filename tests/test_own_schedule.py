"""New owner-footage timetable. Dormant until OWN_FOOTAGE_START is set."""
import json
from datetime import datetime

import pytest
from insta_auto import config as C, handoff as H, pipeline as P

START = "2026-12-28"


def test_dormant_when_start_date_is_unset(monkeypatch):
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", None)
    assert not C.own_started("2027-01-04")


def test_configured_start_day():
    assert C.OWN_FOOTAGE_START == "2027-01-02" and not C.own_started("2027-01-01") and C.own_started("2027-01-02")


def test_started_from_the_start_day(monkeypatch):
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", START)
    assert not C.own_started("2026-12-27") and C.own_started(START) and C.own_started("2027-01-04")


def test_week_alternates_format_and_pillar():
    assert C.WEEK == {0: ("reel", "home"), 1: ("carousel", "home"), 2: ("reel", "outing"),
                      3: ("carousel", "outing"), 4: ("reel", "home"), 5: ("reel", "outing")}


def test_schema2_only_mon_to_sat_21():
    v2 = {"handoff": {"schema": 2}}
    assert P.slot_time({**v2, "slot": "2026-12-28 21:00"}).hour == 21
    assert P.slot_time({**v2, "slot": "2027-01-02 21:00"}).hour == 21
    for bad in ("2026-12-28 17:00", "2027-01-03 21:00"):
        with pytest.raises(ValueError):
            P.slot_time({**v2, "slot": bad})


def test_old_manifest_stays_readable_after_start(monkeypatch):
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", START)
    assert P.slot_time({"slot": "2026-12-28 04:00"}).hour == 4


@pytest.fixture
def due(tmp_path, monkeypatch):
    """Run the scheduled command at a fixed Korean time and record what would be published."""
    monkeypatch.setattr(C, "ROOT", tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    (tmp_path / "content").mkdir()
    sent = []
    monkeypatch.setattr(H, "publish", lambda folder, *a, **k: sent.append(folder.name))

    def run(now):
        fixed = datetime.strptime(now, "%Y-%m-%d %H:%M").replace(tzinfo=C.KST)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed
        monkeypatch.setattr(H, "datetime", Clock)
        return H.main(["due"]), sent
    return run


def old_bundle(root, slot):
    folder = root / "content" / ("gpt-" + slot[:10] + "-old")
    folder.mkdir()
    H.dump(folder / H.MARKER, {"schema": 1, "content_id": folder.name[4:], "mode": "scheduled", "slot": slot})
    H.dump(folder / "post.json", {"slot": slot, "handoff": {"schema": 1}})
    return folder


def test_old_bundle_after_start_is_skipped_not_failed(due, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", START)
    old_bundle(tmp_path, "2026-12-28 21:00")
    assert due("2026-12-28 21:10") == (0, [])
    assert "skipped: old format after start" in capsys.readouterr().out


def test_old_bundle_before_start_still_runs(due, tmp_path, monkeypatch):
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", START)
    folder = old_bundle(tmp_path, "2026-12-27 21:00")
    assert due("2026-12-27 23:50") == (0, [folder.name])


def test_empty_slot_after_start_is_not_a_failure(due, monkeypatch):
    assert due("2026-12-28 21:10")[0] == 1
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", START)
    assert due("2026-12-28 21:10")[0] == 0
    assert due("2026-12-27 21:10")[0] == 1


def test_old_format_cannot_be_dispatched_by_hand_after_start(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", START)
    folder = old_bundle(tmp_path_content(tmp_path), "2026-12-28 21:00")
    post = H.read_json(folder / "post.json")
    marker = dict(H.read_json(folder / H.MARKER), approved_at="2026-12-28T20:00:00+09:00")
    monkeypatch.setattr(H, "verify", lambda *a, **k: (marker, post))
    monkeypatch.setattr(P, "STATE", tmp_path / "state.json")
    now = datetime(2026, 12, 28, 21, 10, tzinfo=C.KST)
    with pytest.raises(ValueError, match="Old format is closed"):
        H.publish(folder, False, now, allow_scheduled=True)


def tmp_path_content(root):
    (root / "content").mkdir()
    return root


def test_unmanaged_post_after_start_is_not_due(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "STATE", tmp_path / "state.json")
    (tmp_path / "hand").mkdir()
    (tmp_path / "hand" / "post.json").write_text(json.dumps({"slot": "2026-12-28 21:00", "approved": True}))
    now = datetime(2026, 12, 28, 21, 10, tzinfo=C.KST)
    assert P.due_posts(tmp_path, now) == [tmp_path / "hand"]
    monkeypatch.setattr(C, "OWN_FOOTAGE_START", START)
    assert P.due_posts(tmp_path, now) == []
