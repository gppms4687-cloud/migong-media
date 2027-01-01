import unittest
from unittest.mock import patch
from tools.check_publication import get_account, verify_receipts, ACCOUNT


class CheckPublication(unittest.TestCase):
    def test_account_mismatch_fails_before_quota(self):
        with patch("tools.check_publication.read", return_value={"id":"other","username":ACCOUNT}) as get:
            with self.assertRaisesRegex(RuntimeError, "identity mismatch"):
                get_account("https://graph.threads.net/v1.0", "dummy", "expected", "Threads")
            self.assertEqual(get.call_count, 1)

    def test_connected_account_reads_quota_and_media(self):
        with patch("tools.check_publication.read", side_effect=[
            {"id":"1","username":ACCOUNT},
            {"data":[{"quota_usage":1,"config":{"quota_total":100}}]},
            {"data":[]},
        ]) as get:
            self.assertEqual(get_account("https://graph.threads.net/v1.0", "dummy", "1", "Threads"), {"data":[]})
            self.assertEqual(get.call_count, 3)

    def test_receipts_require_media_type_and_permalink(self):
        row = {"ig_carousel":"1","ig_reel":"2"}
        recent = {"data":[
            {"id":"1","permalink":"https://www.instagram.com/p/abc/","timestamp":"2026-12-29T00:00:00+0000","media_type":"CAROUSEL_ALBUM","media_product_type":"FEED"},
            {"id":"2","permalink":"https://www.instagram.com/reel/def/","timestamp":"2026-12-29T00:00:00+0000","media_type":"VIDEO","media_product_type":"REELS"}
        ]}
        self.assertTrue(verify_receipts(row, "Instagram", recent))
        recent["data"][1]["media_product_type"] = "FEED"
        self.assertFalse(verify_receipts(row, "Instagram", recent))
        self.assertFalse(verify_receipts({}, "Threads", {"data":[]}))


class OwnFootageReceipts(unittest.TestCase):
    def test_own_reel_receipt_needs_only_the_reel(self):
        row = {"ig_reel": "2", "threads": "3"}
        recent = {"data": [
            {"id": "2", "permalink": "https://www.instagram.com/reel/def/", "timestamp": "2026-12-29T00:00:00+0000",
             "media_type": "VIDEO", "media_product_type": "REELS"},
        ]}
        self.assertTrue(verify_receipts(row, "Instagram", recent, own_format="reel"))
        self.assertFalse(verify_receipts(row, "Instagram", recent))

    def test_own_carousel_receipt_needs_only_the_carousel(self):
        row = {"ig_carousel": "1"}
        recent = {"data": [
            {"id": "1", "permalink": "https://www.instagram.com/p/abc/", "timestamp": "2026-12-29T00:00:00+0000",
             "media_type": "CAROUSEL_ALBUM", "media_product_type": "FEED"},
        ]}
        self.assertTrue(verify_receipts(row, "Instagram", recent, own_format="carousel"))
