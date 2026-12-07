"""Checks the real pause setting with local state and no network."""
from unittest.mock import Mock

import pytest

from insta_auto import threads_policy
from insta_auto.api import ApiError, ThreadsClient


def test_paused_client_never_creates_or_publishes_even_with_credentials():
    assert threads_policy.PAUSED
    session = Mock()
    client = ThreadsClient("https://invalid.test", "fake", "123", False, session=session)
    for call in (lambda: client.image_container("unused"), lambda: client.carousel_container(["1", "2"], "text"),
                 lambda: client.publish("existing-container")):
        with pytest.raises(ApiError, match="일시 중지"):
            call()
    session.request.assert_not_called()


def test_new_bundles_exclude_threads_with_or_without_opt_in():
    from insta_auto import publish_guard as guard
    for fields in ({}, {'enabled': True}, {'enabled': False}):
        post = {'threads': fields, 'reel': {'enabled': False}}
        assert guard.required(post, guard.THREADS_START) == ['ig_carousel']


def test_frozen_threads_retry_is_suspended_and_receipts_preserved(tmp_path):
    from insta_auto import publish_guard as guard
    record = {'_plan': ['ig_carousel', 'threads'], 'ig_carousel': '123',
              '_attempts': {'threads': {'container': '456'}}}
    state = tmp_path / 'state.json'
    guard.atomic_state(state, {'bundle:old': record})
    assert guard.pending_report(state) == {}
    assert guard.retryable(record) == []
    result = guard.result(record, 'bundle:old')
    assert result['paused'] == ['threads']
    assert result['published'] == {'ig_carousel': '123'} and result['ambiguous'] == ['threads']
    assert guard.read_state(state)['bundle:old'] == record
