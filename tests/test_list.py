import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image

from vidpipe import fal, footage, listfmt
from vidpipe.patch_config import patch
from vidpipe.textutil import Script

LIST_SCRIPT = """# 3 old winter tricks

## Intro: Winter without the grid
When the power goes out, old farm habits still work. Here are three of them.

## Item 1: Water before the pump stops
Fill the tub and every pot before the storm. A farm always kept a full barrel by the door.

## Item 2: Heat one room
Close the doors and live in one room. A small room holds heat for hours.

## Item 3: Salt on the windowsill
A jar of coarse salt soaks up damp air. It keeps frost off the glass.

## Outro: The one thing they never had
Keep a battery radio and a plan. Stay warm.
"""


class ListScriptTests(unittest.TestCase):
    def setUp(self):
        self.s = Script(LIST_SCRIPT)

    def test_items(self):
        its = listfmt.items(self.s.parts)
        self.assertEqual(sorted(its), [2, 3, 4])
        self.assertEqual(its[2], {"k": 1, "name": "Water before the pump stops", "total": 3})
        self.assertEqual(listfmt.check_script(self.s.parts), [])

    def test_bad_numbering(self):
        bad = Script(LIST_SCRIPT.replace("## Item 2:", "## Item 5:"))
        self.assertTrue(any("numbered" in p for p in listfmt.check_script(bad.parts)))

    def test_chapter_titles(self):
        self.assertEqual(listfmt.chapter_title("Intro: Winter without the grid", "THING"), "Winter without the grid")
        self.assertEqual(listfmt.chapter_title("Item 3: Salt on the windowsill", "THING"), "Thing 3: Salt on the windowsill")
        self.assertEqual(listfmt.parse_item("Secret 12 - Lard lamps"), (12, "Lard lamps"))

    def test_item_shorts(self):
        class V:
            meta = {"format": "list", "list_label": "TIP"}
        beats = self.s.beats()
        out = listfmt.item_shorts(V(), self.s, beats)
        self.assertEqual([x["item"] for x in out], [1, 2, 3])
        self.assertEqual(out[0]["title"], "Tip 1: Water before the pump stops")
        part2 = [b["id"] for b in beats if b["part"] == 2]
        self.assertEqual((out[0]["beat_from"], out[0]["beat_to"]), (part2[0], part2[-1]))


class CaptionTests(unittest.TestCase):
    def test_cues_end_at_sentences(self):
        words, t = [], 0.0
        for w in "Fill the tub. A farm always kept a full barrel by the door, and a bucket too.".split():
            words.append({"text": w, "start": t, "end": t + 0.3})
            t += 0.35
        cues = listfmt.caption_cues(words)
        self.assertEqual(cues[0]["text"], "Fill the tub.")
        self.assertTrue(all(c["end"] > c["start"] for c in cues))

    def test_segment_ass(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.ass"
            cues = [{"start": 1.0, "end": 3.0, "text": "Hello there."}, {"start": 9.0, "end": 10.0, "text": "Later."}]
            self.assertTrue(listfmt.segment_ass(p, 1920, 1080, 0.5, 4.0, cues, pop="salt", pop_at=0.4))
            body = p.read_text(encoding="utf-8")
            self.assertIn("0:00:00.50,0:00:02.50,Sub", body)
            self.assertIn("SALT", body)
            self.assertNotIn("Later.", body)


class DrawTests(unittest.TestCase):
    def test_overlays_have_frame_size(self):
        photo = Image.new("RGB", (800, 600), (120, 90, 60))
        for w, h in ((1920, 1080), (1080, 1920)):
            card = listfmt.item_card(3, 13, "Heat one room, not the whole house", "SECRET", photo, w, h)
            self.assertEqual(card.size, (w, h))
            self.assertGreater(card.getchannel("A").getextrema()[1], 200)
        rail = listfmt.rail(3, 13, 1920, 1080)
        self.assertEqual(rail.size, (1920, 1080))
        self.assertEqual(listfmt.rail(3, 13, 1080, 1920).getchannel("A").getextrema()[1], 0)


def commons_page(title, mime, w, h, lic, artist="<a href='x'>Jane Roe</a>", ders=None, duration=12.0):
    return {"title": title, "index": 1, "videoinfo": [{
        "mime": mime, "width": w, "height": h, "duration": duration, "url": "https://upload.example/" + title,
        "thumburl": "https://upload.example/thumb/1920px-" + title, "descriptionurl": "https://commons.example/" + title,
        "derivatives": ders or [],
        "extmetadata": {"LicenseShortName": {"value": lic}, "Artist": {"value": artist},
                        "ImageDescription": {"value": "An old <b>farm</b> kitchen"}}}]}


class CommonsTests(unittest.TestCase):
    s = {"min_width": 1280, "per_query": 20}

    def test_licenses(self):
        self.assertTrue(footage.commons_license({"LicenseShortName": {"value": "CC BY-SA 4.0"}})[1])
        self.assertTrue(footage.commons_license({"LicenseShortName": {"value": "Public domain"}})[1])
        self.assertTrue(footage.commons_license({"LicenseShortName": {"value": "CC0"}})[1])
        self.assertFalse(footage.commons_license({"LicenseShortName": {"value": "CC BY-NC 2.0"}})[1])
        self.assertFalse(footage.commons_license({"LicenseShortName": {"value": "Fair use"}})[1])

    def test_video_candidate(self):
        ders = [{"src": "https://up/x.720p.vp9.webm", "type": "video/webm", "width": 1280, "height": 720},
                {"src": "https://up/x.1080p.vp9.webm", "type": "video/webm", "width": 1920, "height": 1080}]
        c = footage._commons_candidate(commons_page("File:Farm kitchen.webm", "video/webm", 1920, 1080, "CC BY 4.0",
                                                    ders=ders), self.s, "video")
        self.assertEqual(c["link"], "https://up/x.1080p.vp9.webm")
        self.assertEqual(c["credit"], "Jane Roe · CC BY 4.0")
        self.assertIn("farm", c["words"])
        nc = footage._commons_candidate(commons_page("File:x.webm", "video/webm", 1920, 1080, "CC BY-NC 4.0",
                                                     ders=ders), self.s, "video")
        self.assertIsNone(nc)

    def test_photo_candidate(self):
        c = footage._commons_candidate(commons_page("File:Old stove.jpg", "image/jpeg", 3000, 2000, "Public domain",
                                                    artist=""), self.s, "image")
        self.assertEqual(c["kind"], "image")
        self.assertEqual(c["credit"], "Wikimedia Commons · public domain")
        small = footage._commons_candidate(commons_page("File:s.jpg", "image/jpeg", 800, 600, "CC0"), self.s, "image")
        self.assertIsNone(small)

    def test_search_uses_session(self):
        class R:
            status_code = 200

            def __init__(self, data):
                self.data = data

            def json(self):
                return self.data

            def raise_for_status(self):
                pass

        class S:
            def __init__(self):
                self.params = None

            def get(self, url, params=None, headers=None, timeout=None):
                self.params = params
                return R({"query": {"pages": [commons_page("File:Old stove.jpg", "image/jpeg", 3000, 2000, "CC BY-SA 3.0")]}})

        sess = S()
        out = footage.commons_candidates("old stove", None, self.s, sess, want="image")
        self.assertEqual(len(out), 1)
        self.assertIn("filetype:bitmap", sess.params["gsrsearch"])
        self.assertIn("vidpipe", footage.COMMONS_UA["User-Agent"])


class FalTests(unittest.TestCase):
    def test_payloads(self):
        s = fal.settings()
        p = fal.image_payload("fal-ai/z-image/turbo", "a jar", s, 7)
        self.assertEqual(p["image_size"], {"width": 1920, "height": 1088})
        self.assertEqual(p["num_inference_steps"], 8)
        self.assertEqual(fal.image_payload("fal-ai/nano-banana", "a jar", s, 7)["aspect_ratio"], "16:9")
        v = fal.video_payload("minimax/h3-max-turbo/image-to-video", "push in", "data:x", s)
        self.assertEqual((v["duration"], v["resolution"]), (5.0, "768P"))
        self.assertIn("1930s", fal.full_prompt({"mj_prompt": "a jar of salt on a sill."}, s))

    def test_queue_call(self):
        calls = []

        class R:
            def __init__(self, code, data):
                self.status_code, self.data, self.text = code, data, json.dumps(data)

            def json(self):
                return self.data

        class S:
            n = 0

            def post(self, url, json=None, headers=None, timeout=None):
                calls.append(("post", url, headers["Authorization"]))
                return R(200, {"request_id": "r1", "status_url": "https://q/st", "response_url": "https://q/res"})

            def get(self, url, headers=None, timeout=None):
                calls.append(("get", url))
                if url.endswith("/st"):
                    S.n += 1
                    return R(200, {"status": "IN_PROGRESS" if S.n < 2 else "COMPLETED"})
                return R(200, {"images": [{"url": "https://cdn/x.png"}]})

        import os
        old = os.environ.get("FAL_KEY")
        os.environ["FAL_KEY"] = "test-key"
        try:
            res = fal.call("fal-ai/z-image/turbo", {"prompt": "x"}, session=S(), poll=0)
        finally:
            if old is None:
                os.environ.pop("FAL_KEY", None)
            else:
                os.environ["FAL_KEY"] = old
        self.assertEqual(res["images"][0]["url"], "https://cdn/x.png")
        self.assertEqual(calls[0], ("post", "https://queue.fal.run/fal-ai/z-image/turbo", "Key test-key"))


class PatchConfigTests(unittest.TestCase):
    def test_patch_old_config(self):
        old = ("channel:\n  name: Paper Empire\n\nshotlist:\n  max_images: 130   # x\n  max_motion: 20  # y\n\n"
               "footage:\n  providers: [pexels, pixabay]    # tried\n\nmidjourney:\n  suffix: x\n\nvoice:\n  voice_id: abc\n")
        new, done = patch(old)
        self.assertEqual(len(done), 4)
        import yaml
        d = yaml.safe_load(new)
        self.assertEqual(d["footage"]["providers"], ["commons", "pixabay", "pexels"])
        self.assertEqual(d["voice"]["voice_id"], "abc")
        self.assertEqual(d["shotlist"]["max_images"], 250)
        self.assertIn("General information", d["channel"]["disclaimer"])
        self.assertEqual(patch(new)[1], [])


class RenderTests(unittest.TestCase):
    """One list-video segment with the rail, the item card, subtitles and a pop word (needs ffmpeg with libass)."""

    def test_segment_with_layers_and_ass(self):
        from vidpipe.render import probe_duration, render_segment
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            Image.new("RGB", (640, 360), (90, 70, 50)).save(d / "bg.png")
            listfmt.rail(2, 5, 640, 360).save(d / "rail.png")
            listfmt.item_card(2, 5, "Heat one room", "SECRET", Image.new("RGB", (400, 300), (200, 180, 150)),
                              640, 360).save(d / "card.png")
            (d / "ass").mkdir()
            listfmt.segment_ass(d / "ass" / "s.ass", 640, 360, 0, 2, [{"start": 0.2, "end": 1.8, "text": "Hello."}],
                                pop="heat", pop_at=0.3)
            job = {"w": 640, "h": 360, "fps": 30, "frames": 60, "kind": "still", "src": str(d / "bg.png"),
                   "camera": "push_in", "preset": "ultrafast", "crf": 28, "grain": False, "out": str(d / "out.mp4"),
                   "layers": [{"src": str(d / "rail.png"), "in": 0, "out": 2.0, "fade": 0},
                              {"src": str(d / "card.png"), "in": 0.1, "out": 1.5, "fade": 0.3}],
                   "ass": str(d / "ass" / "s.ass"), "fontsdir": listfmt.fonts_dir_rel(d / "ass")}
            render_segment(job)
            self.assertAlmostEqual(probe_duration(d / "out.mp4"), 2.0, delta=0.1)


if __name__ == "__main__":
    unittest.main()
