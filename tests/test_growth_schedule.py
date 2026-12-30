"""Offline regression tests for newly approved 5:2 formats; no Meta calls."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from insta_auto import config as C, editorial as E, handoff as H, pipeline

def at(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=C.KST)


class GrowthTest(unittest.TestCase):
    def test_seven_slots_and_legacy(self):
        self.assertEqual(list(E.GROWTH_SLOTS.values()).count("reel"), 5)
        self.assertEqual(list(E.GROWTH_SLOTS.values()).count("carousel"), 2)
        base = dict(schema=1, mode="scheduled")
        self.assertIsNone(H.skip_reason(dict(base, slot="2026-12-30 21:00")))
        self.assertIsNotNone(H.skip_reason(dict(base, slot="2026-12-30 08:00")))
        for slot, fmt in E.GROWTH_SLOTS.items():
            marked = dict(base, slot="2026-12-31 " + slot, growth_format=fmt)
            self.assertIsNone(H.skip_reason(marked))
            self.assertIsNotNone(H.skip_reason(dict(marked, growth_format="carousel" if fmt=="reel" else "reel")))
        self.assertIsNotNone(H.skip_reason(dict(base, slot="2026-12-29 21:00", growth_format="reel")))

    def test_expected_ids_and_cta(self):
        base = {"handoff": {"schema": 1}}
        self.assertEqual(H.required_ids(base), ("ig_carousel", "ig_reel"))
        self.assertEqual(H.required_ids(dict(base, growth_format="reel")), ("ig_reel",))
        self.assertEqual(H.required_ids(dict(base, growth_format="carousel")), ("ig_carousel",))
        E.review_caption("아이와 갈 곳\n요약\n👉 팔로우해 주세요\n#육아 #나들이 #지역")
        with self.assertRaises(ValueError):
            E.review_caption("아이와 갈 곳\n요약\n👉 저장하고 팔로우해 주세요\n#육아 #나들이 #지역")

    def test_stage_and_verify_selected_format(self):
        for fmt, slot in [("reel", "2026-12-31 11:00"), ("carousel", "2026-12-31 08:00"), (None, "2026-12-31 21:00")]:
            with self.subTest(fmt=fmt), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src = root / "private" / "2026-12-31-fixture"
                media = root / "media"
                src.mkdir(parents=True)
                media.mkdir()
                for name in H.PUBLIC + H.PRIVATE:
                    (src / name).write_text(name, encoding="utf-8")
                (src / "caption.txt").write_text("실험 제목\n실험 설명\n👉 팔로우해 주세요\n#육아 #나들이 #지역", encoding="utf-8")
                plan = {"category": "나들이", "photos": [{"source_url": f"https://example.org/{i}", "license":"CC BY", "commercial_use":True} for i in range(5)], "short_form": fmt=="reel"}
                H.dump(src/"editorial.json", plan)
                now=at("2026-12-30 10:00")
                q={"schema":1,"editorial_version":3,"mode":"scheduled","slot":slot,"content_id":src.name,"approved_at":now.isoformat(),
                   **{f:True for f in H.FLAGS},"topics":[{"title":f"topic{i}", "alt":f"alt{i}"} for i in range(5)],
                   "sha256":{n:H.digest(src/n) for n in H.PUBLIC+H.PRIVATE+["editorial.json"]}}
                if fmt:
                    q["growth_format"]=fmt
                H.dump(src/H.REQUEST,q)
                with patch.object(H.editorial,"review",return_value=False), patch.object(H.privacy,"check_cards"), patch.object(H.privacy,"check_text"), patch.object(H.editorial,"check_card_photos"), patch.object(H,"check_media"), patch.object(H,"InstagramClient",Mock(side_effect=AssertionError("No API"))):
                    self.assertTrue(H.stage(src,media,now))
                    dest=media/"content"/("gpt-"+src.name)
                    marker,post=H.verify(dest,now)
                    self.assertEqual(marker.get("growth_format"),fmt)
                    self.assertEqual(post["feed_format"],"reel_only" if fmt=="reel" else "carousel")
                    self.assertEqual(post["reel"]["enabled"],fmt!="carousel")
                    self.assertEqual(H.required_ids(post),("ig_reel",) if fmt=="reel" else ("ig_carousel",) if fmt=="carousel" else ("ig_carousel","ig_reel"))
                    self.assertFalse(H.stage(src,media,now)) # immutable idempotent replay
                    with patch.object(pipeline, 'STATE', media/'state.json'):
                        result=pipeline.publish_post(dest,C.Settings(),dry_run=True)
                        self.assertEqual({k for k in result if k.startswith('ig_')},set(H.required_ids(post)))

if __name__ == "__main__":
    unittest.main()
