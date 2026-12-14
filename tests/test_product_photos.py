"""Instagram product imagery can be matched without asserting licensing."""
import unittest
from datetime import date

from insta_auto import editorial, privacy


class ProductPhotosTest(unittest.TestCase):
    def setUp(self):
        self.plan = dict(category="혜택", rights=None, photo_policy="actual_product",
                         parent_relevance=True, cute_design=True, readability=True, motion=True,
                         subtitle_sync=True, facts=True, single_cta=True, photos=[
                             dict(source_url=f"https://shop.example/item/{n}", product_id=str(n),
                                  product_match=True, license=None, commercial_use=None, people_allowed=False)
                             for n in range(5)])

    def review(self):
        editorial.review(self.plan, "아이 선물\n다섯 가지\n👉 저장해요\n#할인 #선물 #육아",
                         [], date(2026, 12, 14))

    def test_matches_do_not_grant_permission(self):
        self.review()
        self.assertFalse(privacy.faces_allowed(self.plan, 1))
        self.assertFalse(privacy.rights_checked(self.plan["photos"][0]))

    def test_general_rules_still_apply(self):
        del self.plan["photo_policy"]
        for value in (False, None):
            self.plan["rights"] = value
            with self.assertRaises(ValueError):
                self.review()
        self.plan["rights"] = True
        self.review()

    def test_reject_incomplete_mismatch_or_permission_claim(self):
        photo = self.plan["photos"][3]
        for key, value in (("source_url", ""), ("product_id", " "), ("product_match", False),
                           ("people_allowed", True), ("commercial_use", True),
                           ("license", "CC0"), ("commercial_use", False)):
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                self.plan["photos"][3] = {**photo, key: value}
                self.review()
        self.plan["photos"].pop(3)
        with self.assertRaises(ValueError):
            self.review()

    def test_no_unrelated_waiver(self):
        self.plan["facts"] = False
        with self.assertRaisesRegex(ValueError, "facts"):
            self.review()
