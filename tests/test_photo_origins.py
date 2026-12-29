"""Offline regression for repeated original images (including crop/URL variants)."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from insta_auto import editorial as E


def plan():
    return {"category": "나들이", "photos": [
        {"source_url": f"https://example.org/place/{i}", "license": "CC BY 4.0",
         "commercial_use": True, "original_sha256": f"{i:064x}"}
        for i in range(5)]}


class PhotoOrigins(unittest.TestCase):
    def test_five_different_photos_and_current_trial(self):
        E.check_one_a_day(plan(), datetime(2026, 12, 29, 21, tzinfo=ZoneInfo("Asia/Seoul")))
        E.check_photo_origins(plan())

    def test_same_source_with_different_crops(self):
        p = plan()
        for i, photo in enumerate(p["photos"]):
            photo.update(source_url=f"https://example.org/market.jpg?crop={i}")
        with self.assertRaisesRegex(ValueError, "원본 사진 중복"):
            E.check_photo_origins(p)

    def test_wikimedia_original_and_thumbnail(self):
        p = plan()
        p["photos"][0]["source_url"] = "https://commons.wikimedia.org/wiki/File:YeongcheonTraditionalMarket.jpg"
        p["photos"][1]["image_url"] = "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/YeongcheonTraditionalMarket.jpg/640px-YeongcheonTraditionalMarket.jpg"
        with self.assertRaisesRegex(ValueError, "원본 사진 중복"):
            E.check_photo_origins(p)

    def test_mirrors_same_original_hash(self):
        p = plan()
        p["photos"][1]["original_sha256"] = p["photos"][0]["original_sha256"]
        with self.assertRaisesRegex(ValueError, "원본 사진 중복"):
            E.check_photo_origins(p)

    def test_prior_approved_photo_reuse(self):
        p = plan()
        with self.assertRaisesRegex(ValueError, "이전 승인 원본 사진"):
            E.check_photo_origins(p, [{"photos": [p["photos"][2]]}])

    def test_same_landing_page_distinct_direct_images(self):
        p = plan()
        for i, photo in enumerate(p["photos"]):
            photo.update(source_url="https://example.org/guide", image_url=f"https://example.org/image{i}.jpg")
        E.check_photo_origins(p)

    def test_own_photo_requires_real_original_hash(self):
        p = plan()
        p["photos"][0] = {"own_photo": True}
        with self.assertRaisesRegex(ValueError, "원본"):
            E.check_photo_origins(p)
        p["photos"][0]["original_sha256"] = "a" * 64
        E.check_photo_origins(p)
