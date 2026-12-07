import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from insta_auto import config, pipeline


class ReelOnlyTest(unittest.TestCase):
    def test_only_reel_is_sent_and_its_id_completes_the_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            post = root / "winter"
            out = post / "out"
            out.mkdir(parents=True)
            (out / "caption.txt").write_text("겨울 정보", encoding="utf-8")
            (out / "reel.mp4").touch()
            manifest = {"slot": "2026-12-07 16:30", "approved": True, "slides": [],
                        "feed_format": "reel_only", "reel": {"enabled": True, "share_to_feed": False}}
            (post / "post.json").write_text(json.dumps(manifest), encoding="utf-8")
            now = datetime(2026, 12, 7, 16, 31, tzinfo=config.KST)
            with patch.object(pipeline, "STATE", root / "state.json"):
                self.assertEqual(pipeline.due_posts(root, now), [post])
                result = pipeline.publish_post(post, config.Settings(), dry_run=True)
                self.assertEqual(set(result), {"ig_reel", "_calls"})
                pipeline._save_state({post.name: {"ig_reel": "123"}})
                self.assertEqual(pipeline.due_posts(root, now), [])
                retry = pipeline.publish_post(post, config.Settings(), dry_run=True)
                self.assertEqual(retry, {"ig_reel": "123", "_calls": 0})
