"""Regression tests for publication receipts and retries. All external I/O is mocked."""
import json
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from insta_auto import config as C, handoff, pipeline
from insta_auto.api import ApiError, InstagramClient


class PublishRetryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "content" / "pack"
        out = self.folder / "out"
        out.mkdir(parents=True)
        for i in range(1, 6):
            (out / f"slide_{i:02}.jpg").touch()
        (out / "caption.txt").write_text("approved")
        (out / "reel.mp4").touch()
        self.post = {
            "approved": True, "slot": "2026-12-08 10:30",
            "slides": [{"alt": f"card {i}"} for i in range(5)],
            "reel": {"enabled": True, "upload_method": "video_url", "share_to_feed": True},
            "threads": {"enabled": True},
        }
        (self.folder / "post.json").write_text(json.dumps(self.post))
        self.now = datetime(2026, 12, 8, 10, 31, tzinfo=C.KST)
        self.ig = Mock(dry_run=False, calls=[])
        self.ig.image_container.side_effect = [str(i) for i in range(1, 6)]
        self.ig.carousel_container.return_value = "10"
        self.ig.reel_container_from_url.return_value = "20"
        self.threads = Mock(calls=[])
        for item in (
            patch.object(C, "ROOT", self.root),
            patch.object(pipeline, "STATE", self.root / "state" / "published.json"),
            patch.object(pipeline, "InstagramClient", return_value=self.ig),
            patch.object(pipeline, "MediaHost"),
            patch.object(pipeline, "ThreadsClient", return_value=self.threads),
            patch.dict(pipeline.os.environ, {"GITHUB_ACTIONS": "true"}),
            patch.object(pipeline.subprocess, "run"),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.git = pipeline.subprocess.run

    def publish(self):
        return pipeline.publish_post(self.folder, C.Settings(), dry_run=False)

    def due(self):
        return pipeline.due_posts(self.folder.parent, self.now)

    def test_five_cards_then_reel_retry_only_and_complete(self):
        self.ig.wait_ready.side_effect = [None] * 6 + [ApiError("processing interrupted")]
        self.ig.publish.return_value = "101"
        with self.assertRaisesRegex(ApiError, "processing interrupted"):
            self.publish()
        self.assertEqual(self.ig.image_container.call_count, 5)
        self.ig.carousel_container.assert_called_once_with(["1", "2", "3", "4", "5"], "approved", None)
        self.assertEqual(self.due(), [self.folder])
        self.ig.wait_ready.side_effect = None
        self.ig._req.return_value = {"status_code": "FINISHED"}

        def reel_publish(*args):
            row = pipeline._state()[self.folder.name]
            self.assertEqual(row["ig_carousel"], "101")
            self.assertEqual(row["_ig_reel_publish_pending"], "20")
            self.assertEqual(self.git.call_args.args[0], ["git", "push", "origin", "HEAD:main"])
            return "202"

        self.ig.publish.side_effect = reel_publish
        row = self.publish()
        self.assertEqual((row["ig_carousel"], row["ig_reel"]), ("101", "202"))
        self.assertNotIn("_ig_reel_publish_pending", row)
        self.assertEqual(self.ig.publish.call_count, 2)
        self.ig.reel_container_from_url.assert_called_once()
        self.assertIs(self.ig.reel_container_from_url.call_args.kwargs["share_to_feed"], False)
        self.assertEqual(self.due(), [])
        self.publish()
        self.assertEqual(self.ig.publish.call_count, 2)
        self.assertEqual(self.threads.method_calls, [])

    def test_uncertain_feed_and_reel_are_not_resent(self):
        for seeded, key in (({}, "ig_carousel"), ({"ig_carousel": "101"}, "ig_reel")):
            with self.subTest(key=key):
                pipeline._save_state({self.folder.name: seeded})
                self.ig.publish.reset_mock()
                self.ig.publish.side_effect = TimeoutError("response lost")
                with self.assertRaises(TimeoutError):
                    self.publish()
                with self.assertRaisesRegex(ApiError, "requires reconciliation"):
                    self.publish()
                self.ig.publish.assert_called_once()
                self.assertIn(f"_{key}_publish_pending", pipeline._state()[self.folder.name])

    def test_failed_checkpoint_blocks_media_publish(self):
        self.git.side_effect = [None, None, subprocess.CalledProcessError(1, ["git", "push"])]
        with self.assertRaises(subprocess.CalledProcessError):
            self.publish()
        self.ig.publish.assert_not_called()

    def test_terminal_reel_container_is_replaced_without_reposting_feed(self):
        pipeline._save_state({self.folder.name: {"ig_carousel": "101", "_ig_reel_container": "old"}})
        self.ig._req.return_value = {"status_code": "EXPIRED"}
        self.ig.publish.return_value = "202"
        self.assertEqual(self.publish()["ig_reel"], "202")
        self.ig.carousel_container.assert_not_called()
        self.ig.publish.assert_called_once_with("20", "approved", "VIDEO")

    def test_handoff_with_pending_reel_only_reconciles_from_account_listing(self):
        original = self.root / "state" / "handoff_attempts" / f"{self.folder.name}.json"
        original.parent.mkdir(parents=True)
        marker = {"content_id": "pack", "source_request_sha256": "digest"}
        original.write_text(json.dumps({"content_id": "pack", "request_sha256": "digest",
                                        "started_at": self.now.isoformat()}))
        row = {"ig_carousel": "101", "_ig_reel_publish_pending": "20"}
        state = {self.folder.name: row}
        feed = {"id": "101", "caption": "approved", "timestamp": self.now.isoformat(),
                "media_type": "CAROUSEL_ALBUM", "media_product_type": "FEED"}
        reel = {**feed, "id": "202", "media_type": "VIDEO", "media_product_type": "REELS"}
        settings = C.Settings(ig_user_id="12")
        self.ig._req.side_effect = [{"data": [feed]}, {"data": [reel, feed]}]
        with self.assertRaisesRegex(ValueError, "read-only reconciliation"):
            handoff.recover_reel(self.folder, marker, self.post, state, self.ig, settings)
        handoff.recover_reel(self.folder, marker, self.post, state, self.ig, settings)
        self.assertEqual(pipeline._state()[self.folder.name], {"ig_carousel": "101", "ig_reel": "202"})
        self.ig.publish.assert_not_called()
        self.ig.reel_container_from_url.assert_not_called()

    def test_manual_scheduled_handoff_can_use_explicit_recovery_path(self):
        folder = self.folder.resolve()
        (folder / handoff.MARKER).touch()
        with patch("sys.argv", ["handoff", "one", str(folder)]), \
                patch.object(handoff, "read_json", return_value={"mode": "scheduled"}), \
                patch.object(handoff, "publish") as publish:
            self.assertEqual(handoff.main(), 0)
        self.assertTrue(publish.call_args.kwargs["allow_scheduled"])
        self.assertTrue(publish.call_args.kwargs["allow_reel_recovery"])

    def test_reel_and_carousel_api_payloads_keep_feed_visibility_separate(self):
        client = InstagramClient("https://invalid.test", None, "1", session=Mock())
        client.carousel_container(["1", "2", "3", "4", "5"], "caption")
        client.reel_container_from_url("https://invalid.test/reel.mp4", "caption", share_to_feed=False)
        client.reel_container_resumable(self.folder / "out" / "reel.mp4", "caption", share_to_feed=False)
        self.assertNotIn("share_to_feed", client.calls[0]["params"])
        for call in client.calls[1:3]:
            self.assertEqual(call["params"]["share_to_feed"], "false")
        client.http.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
