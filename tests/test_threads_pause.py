"""Checks the real pause setting with local state and no network."""
import json
from datetime import datetime
from unittest.mock import Mock

import pytest

from insta_auto import config as C, pipeline, threads_policy
from insta_auto.api import ApiError, ThreadsClient


def test_paused_client_never_creates_or_publishes_even_with_credentials(monkeypatch):
    monkeypatch.setattr(threads_policy, "PAUSED", True)
    assert threads_policy.PAUSED
    session = Mock()
    client = ThreadsClient("https://invalid.test", "fake", "123", False, session=session)
    client.approved_companion = True
    for call in (lambda: client.image_container("unused"), lambda: client.carousel_container(["1", "2"], "text"),
                 lambda: client.publish("existing-container")):
        with pytest.raises(ApiError, match="일시 중지"):
            call()
    session.request.assert_not_called()


def test_only_missing_threads_is_neither_due_nor_sent_on_manual_retry(tmp_path, monkeypatch):
    folder = tmp_path / 'approved'
    out = folder / 'out'
    out.mkdir(parents=True)
    post = {'approved': True, 'slot': '2026-12-07 10:30', 'feed_format': 'single_image',
            'threads': {'enabled': True}, 'slides': [{'alt': 'card'}], 'reel': {'enabled': False}}
    (folder / 'post.json').write_text(json.dumps(post))
    (out / 'caption.txt').write_text('approved')
    state = tmp_path / 'published.json'
    monkeypatch.setattr(pipeline, 'STATE', state)
    now = datetime(2026, 12, 7, 10, 30, tzinfo=C.KST)
    assert pipeline.due_posts(tmp_path, now) == [folder]
    state.write_text(json.dumps({folder.name: {'ig_image': '123'}}))
    before = state.read_bytes()
    assert pipeline.due_posts(tmp_path, now) == []
    def forbidden(*args, **kwargs):
        pytest.fail('Paused Threads reached the API')
    monkeypatch.setattr(ThreadsClient, '_req', forbidden)
    result = pipeline.publish_post(folder, C.Settings(threads_token='fake'), dry_run=False)
    assert result['ig_image'] == '123' and 'threads' not in result and result['_calls'] == 0
    assert state.read_bytes() == before
