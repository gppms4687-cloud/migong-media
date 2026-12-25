"""A dropped scheduled run is found again; nothing already attempted is."""
from datetime import datetime, timedelta

import pytest

from insta_auto import config as C, handoff as H

SLOT = "2026-12-24 11:00"
OPEN = datetime(2026, 12, 24, 12, 5, tzinfo=C.KST)
NAME = "gpt-2026-12-24-sample"


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "content" / NAME
    folder.mkdir(parents=True)
    H.dump(folder / "post.json", {"slot": SLOT, "approved": True})
    H.dump(folder / H.MARKER, {"schema": 1, "mode": "scheduled", "slot": SLOT,
                               "sha256": {"post.json": H.digest(folder / "post.json")}})
    return tmp_path


def test_unattempted_post_is_found_only_inside_its_window(root):
    slot = datetime(2026, 12, 24, 11, 0, tzinfo=C.KST)
    assert H.missed(root, slot - timedelta(minutes=1)) == []
    assert H.missed(root, slot) == [NAME]
    assert H.missed(root, OPEN) == [NAME]
    assert H.missed(root, slot + timedelta(hours=3)) == []


def test_attempted_or_published_post_is_left_alone(root):
    attempts = root / "state" / "handoff_attempts"
    attempts.mkdir(parents=True)
    H.dump(attempts / f"{NAME}.json", {})
    assert H.missed(root, OPEN) == []
    (attempts / f"{NAME}.json").unlink()
    H.dump(root / "state" / "published.json", {NAME: {"ig_carousel": "1"}})
    assert H.missed(root, OPEN) == []


def test_withdrawn_post_is_left_alone(root):
    H.dump(root / "content" / NAME / H.WITHDRAWN, {"withdrawn": True})
    assert H.missed(root, OPEN) == []


def test_post_edited_after_approval_is_warned_and_not_retried(root, capsys):
    H.dump(root / "content" / NAME / "post.json", {"slot": SLOT, "approved": True, "caption": "changed"})
    assert H.missed(root, OPEN) == []
    captured = capsys.readouterr()
    assert "edited after approval" in captured.err and captured.out == ""
