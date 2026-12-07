"""Offline regression tests for the Instagram media deletion entry points."""
import contextlib
import io
import json
import os
import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

from insta_auto import __main__ as cli
from insta_auto.api import ApiError, InstagramClient


def response(payload, status=200):
    result = Mock(status_code=status, content=b"json")
    result.json.return_value = payload
    return result


class DeleteTargetTest(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.ig = InstagramClient("https://graph.facebook.com/v26.0", "test-only", "900",
                                  dry_run=False, session=self.session)
        self.ledger = {"winter": {"ig_carousel": "123", "ig_reel": "456",
                                  "_ig_carousel_container": "789", "threads": "111"}}
        self.link = "https://www.instagram.com/p/example/"
        self.media = {"id": "123", "owner": {"id": "900"}, "media_type": "CAROUSEL_ALBUM",
                      "media_product_type": "FEED", "permalink": self.link}

    def delete(self, media_id="123", target="winter/ig_carousel", link=None):
        return self.ig.delete_media(media_id, self.ledger, target=target,
                                    permalink=self.link if link is None else link)

    def methods(self):
        return [call.args[0] for call in self.session.request.call_args_list]

    def test_preview_and_live_use_fresh_metadata_and_send_one_delete(self):
        original = deepcopy(self.ledger)
        self.session.request.side_effect = [
            response(self.media), response(self.media), response({"success": True, "deleted_id": "123"})]
        preview = self.ig.inspect_delete_target("123", self.ledger)
        self.assertEqual(preview["target"], "winter/ig_carousel")
        self.assertEqual(preview["permalink"], self.link)
        self.assertEqual(self.methods(), ["GET"])
        self.assertEqual(self.delete(link=self.link + "?igsh=test"), "123")
        self.assertEqual(self.methods(), ["GET", "GET", "DELETE"])
        for call in self.session.request.call_args_list:
            self.assertTrue(call.args[1].endswith("/123"))
            self.assertNotIn("access_token", call.kwargs["params"])
            self.assertFalse(call.kwargs["allow_redirects"])
        self.assertEqual(self.ledger, original)

    def test_unknown_container_threads_and_wrong_content_fail_before_http(self):
        for media_id, target in [("999", "winter/ig_carousel"), ("789", "winter/ig_carousel"),
                                 ("111", "winter/ig_carousel"), ("123", "spring/ig_carousel"),
                                 ("456", "winter/ig_carousel"), ("１２３", "winter/ig_carousel")]:
            with self.subTest(media_id=media_id, target=target), self.assertRaises(ApiError):
                self.delete(media_id, target)
        self.ledger["other"] = {"ig_image": "123"}
        with self.assertRaises(ApiError):
            self.delete()
        self.session.request.assert_not_called()

    def test_mismatches_stop_after_the_lookup(self):
        for edits in [{"owner": {"id": "901"}}, {"owner": None}, {"id": "456"},
                      {"media_product_type": "AD"}, {"media_type": "IMAGE"},
                      {"permalink": "https://www.instagram.com/p/another/"}, {"permalink": None}]:
            with self.subTest(edits=edits), self.assertRaises(ApiError):
                self.session.request.reset_mock()
                self.session.request.return_value = response({**self.media, **edits})
                self.delete()
            self.assertEqual(self.methods(), ["GET"])

    def test_error_or_redirect_during_lookup_stops_deletion(self):
        for status in (400, 302):
            with self.subTest(status=status), self.assertRaises(ApiError):
                self.session.request.reset_mock()
                self.session.request.return_value = response({"error": {"code": 100}}, status)
                self.delete()
            self.assertEqual(self.methods(), ["GET"])

    def test_ambiguous_delete_response_is_never_retried(self):
        for receipt in [{"success": True}, {"success": True, "deleted_id": "456"},
                        {"success": False, "deleted_id": "123"}]:
            with self.subTest(receipt=receipt), self.assertRaises(ApiError):
                self.session.request.reset_mock()
                self.session.request.side_effect = [response(self.media), response(receipt)]
                self.delete()
            self.assertEqual(self.methods(), ["GET", "DELETE"])

    def test_instagram_login_and_invalid_link_are_rejected(self):
        with self.assertRaises(ApiError):
            self.delete(link="https://example.com/p/example/")
        self.ig.base = "https://graph.instagram.com/v26.0"
        with self.assertRaisesRegex(ApiError, "Facebook 로그인 방식"):
            self.delete()
        self.session.request.assert_not_called()

    def test_each_supported_final_receipt_verifies_its_own_type(self):
        for key, kind, product in [("ig_image", "IMAGE", "FEED"), ("ig_carousel", "CAROUSEL_ALBUM", "FEED"),
                                   ("ig_reel", "VIDEO", "REELS"), ("ig_story", "IMAGE", "STORY"),
                                   ("ig_story_video", "VIDEO", "STORY")]:
            with self.subTest(key=key):
                self.session.request.return_value = response({**self.media, "media_type": kind,
                                                             "media_product_type": product})
                result = self.ig.inspect_delete_target("123", {"folder": {key: "123"}})
                self.assertEqual(result["target"], "folder/" + key)
                self.assertEqual(result["verification"], "verified")

    def test_cli_preview_never_deletes_and_live_requires_both_confirmations(self):
        with patch.object(cli, "_state", return_value=self.ledger), \
                patch.object(cli, "InstagramClient", return_value=self.ig), \
                patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "LIVE_PUBLISH": "yes"}):
            self.session.request.return_value = response(self.media)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                cli.main(["delete-media", "123", "--check"])
            self.assertEqual(json.loads(output.getvalue())["verification"], "verified")
            for extra in [[], ["--target", "winter/ig_carousel"], ["--permalink", self.link]]:
                with self.subTest(extra=extra), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    cli.main(["delete-media", "123", "--live", *extra])
            self.assertEqual(self.methods(), ["GET"])

    def test_dry_run_only_checks_local_receipt(self):
        self.ig.dry_run = True
        self.assertEqual(self.ig.inspect_delete_target("123", self.ledger)["verification"], "ledger_only")
        self.session.request.assert_not_called()
