"""dm_poll 단위 테스트. 실제 API·DM 발송 없음."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dm_poll  # noqa: E402

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
RULE = {
    "topic_no": 21, "keyword": "무료", "media_ids": ["m1"],
    "dm_text": "정리본이에요 https://example.com/list",
    "public_reply_text": "DM 보내드렸어요", "enabled": True,
}


def comment(cid, text, ts="2026-12-12T10:00:00+00:00", username="someone"):
    return {"id": cid, "text": text, "timestamp": ts, "username": username,
            "from": {"id": "999", "username": username}}


class FakeClient:
    def __init__(self, fail=None):
        self.sent = []
        self.public = []
        self.fail = fail

    def send_private_reply(self, cid, text):
        if self.fail == "uncertain":
            raise dm_poll.UncertainSend("timeout")
        if self.fail == "ratelimit":
            raise dm_poll.ApiError("limit", code=613, status=400)
        self.sent.append((cid, text))
        return {"message_id": "x"}

    def send_public_reply(self, cid, text):
        self.public.append((cid, text))
        return {"id": "y"}


def run(client, comments, state=None, dry_run=False, rules=None, public=False):
    media = [{"id": "m1", "caption": "제목", "comments": comments}]
    state = state if state is not None else {"sent_comment_ids": {}, "uncertain_comment_ids": {}}
    stats = dm_poll.run(client, rules or [dict(RULE)], state, dry_run=dry_run, now=NOW,
                        own_username="migongmom_on_the_road", own_id="111",
                        max_send=20, recent_limit=25, public_reply_enabled=public,
                        fixture_media=media)
    return stats, state


class DmPollTest(unittest.TestCase):
    def test_keyword_match_trim_case(self):
        self.assertTrue(dm_poll.keyword_matches(" 무료요 ", "무료"))
        self.assertTrue(dm_poll.keyword_matches("FREE", "free"))
        self.assertFalse(dm_poll.keyword_matches("좋아요", "무료"))

    def test_sends_once_and_records_state(self):
        client = FakeClient()
        stats, state = run(client, [comment("c1", "무료"), comment("c2", "좋아요")])
        self.assertEqual(stats["sent"], 1)
        self.assertEqual(client.sent[0][0], "c1")
        self.assertIn("c1", state["sent_comment_ids"])
        # 다시 실행해도 같은 댓글에는 보내지 않는다.
        stats2, _ = run(client, [comment("c1", "무료")], state=state)
        self.assertEqual(stats2["sent"], 0)
        self.assertEqual(len(client.sent), 1)

    def test_dry_run_sends_nothing(self):
        client = FakeClient()
        stats, state = run(client, [comment("c1", "무료")], dry_run=True)
        self.assertEqual(stats["would_send"], 1)
        self.assertEqual(client.sent, [])
        self.assertEqual(state["sent_comment_ids"], {})

    def test_skips_own_old_and_disabled(self):
        client = FakeClient()
        comments = [
            comment("c1", "무료", username="migongmom_on_the_road"),
            comment("c2", "무료", ts="2026-12-01T10:00:00+00:00"),  # 7일 초과
        ]
        stats, _ = run(client, comments)
        self.assertEqual(stats["sent"], 0)
        disabled = dict(RULE, enabled=False)
        stats, _ = run(client, [comment("c3", "무료")], rules=[disabled])
        self.assertEqual(stats["sent"], 0)

    def test_placeholder_rule_refused(self):
        client = FakeClient()
        bad = dict(RULE, dm_text="링크 {정리본링크}")
        stats, _ = run(client, [comment("c1", "무료")], rules=[bad])
        self.assertEqual(stats["sent"], 0)
        self.assertEqual(client.sent, [])

    def test_uncertain_stops_and_never_retries(self):
        client = FakeClient(fail="uncertain")
        stats, state = run(client, [comment("c1", "무료"), comment("c2", "무료")])
        self.assertEqual(stats["sent"], 0)
        self.assertIn("c1", state["uncertain_comment_ids"])
        self.assertNotIn("c2", state["uncertain_comment_ids"])
        ok = FakeClient()
        stats2, _ = run(ok, [comment("c1", "무료")], state=state)
        self.assertEqual(stats2["sent"], 0)

    def test_rate_limit_stops(self):
        client = FakeClient(fail="ratelimit")
        stats, state = run(client, [comment("c1", "무료"), comment("c2", "무료")])
        self.assertEqual(stats["sent"], 0)
        self.assertIn("한도", stats["stopped"])
        self.assertEqual(state["uncertain_comment_ids"], {})

    def test_public_reply_only_when_enabled(self):
        client = FakeClient()
        run(client, [comment("c1", "무료")], public=False)
        self.assertEqual(client.public, [])
        client2 = FakeClient()
        run(client2, [comment("c1", "무료")], public=True)
        self.assertEqual(len(client2.public), 1)


if __name__ == "__main__":
    unittest.main()
