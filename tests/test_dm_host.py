"""The DM tool must reach the same host as the publisher for the same key."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import dm_poll
from insta_auto import config as C


@pytest.mark.parametrize("token", ["EAAfake", "IGfake", "other"])
@pytest.mark.parametrize("login", ["instagram", "facebook"])
def test_same_address_as_the_publisher(monkeypatch, token, login):
    monkeypatch.setenv("IG_ACCESS_TOKEN", token)
    monkeypatch.setenv("IG_LOGIN_TYPE", login)
    monkeypatch.setenv("GRAPH_API_VERSION", "v26.0")
    settings = C.Settings()
    assert dm_poll.GraphClient("1", token, login, "v26.0").base == settings.ig_base
