"""Footage scenes: the hand-made shot list takes them, vp footage downloads stock clips (with a fake Pexels and
Pixabay), the cut plays the clip from its start time with the credit on top, and vp setkey edits .env safely."""
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vidpipe import cli, config, content, cut, footage
from vidpipe.selftest import SCRIPT
from vidpipe.textutil import Script
from vidpipe.util import read_json, write_json

RESEARCH = """# Dossier

The fund stopped withdrawals [1].

## Sources
[1] Fund halts withdrawals - Example News - 2024-03-04 - https://example.com/a
"""


def quiet(fn, *args, **kw):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        result = fn(*args, **kw)
    return result, out.getvalue() + err.getvalue()


def make_mp4(path, seconds=8, size="1920x1080"):
    subprocess.run([shutil.which("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i",
                    f"testsrc=size={size}:rate=30:duration={seconds}", "-pix_fmt", "yuv420p", str(path)], check=True)
    return Path(path).read_bytes()


class Resp:
    def __init__(self, data=None, body=b"", status=200, text=""):
        self.data, self.body, self.status_code, self.text = data, body, status, text

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, n):
        for i in range(0, len(self.body), n):
            yield self.body[i:i + n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeStock:
    """Answers like the Pexels and Pixabay APIs and their file links."""

    def __init__(self, clip_bytes, pexels_empty_for=()):
        self.clip = clip_bytes
        self.empty = pexels_empty_for
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None, stream=False):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        if url == footage.COMMONS_API:
            return Resp({"query": {"pages": []}})
        if url == footage.PEXELS_URL:
            if any(params["query"].startswith(e) for e in self.empty):
                return Resp({"videos": []})
            base = abs(hash(params["query"])) % 10000
            vids = []
            for k in range(3):
                slug = params["query"].replace(" ", "-")
                vids.append({"id": base * 10 + k, "duration": 4 + 4 * k, "url": f"https://www.pexels.com/video/{slug}-{base}{k}/",
                             "user": {"name": f"Shooter {k}", "url": "https://www.pexels.com/@s"},
                             "video_files": [
                                 {"file_type": "video/mp4", "width": 640, "height": 360, "link": "https://cdn/sd.mp4"},
                                 {"file_type": "video/mp4", "width": 1920, "height": 1080, "link": f"https://cdn/{base}{k}.mp4"},
                                 {"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "https://cdn/vert.mp4"},
                                 {"file_type": "video/mp4", "width": 3840, "height": 2160, "link": "https://cdn/4k.mp4"}]})
            return Resp({"videos": vids})
        if url == footage.PIXABAY_URL:
            return Resp({"hits": [{"id": 76, "duration": 30, "pageURL": "https://pixabay.com/videos/id-76/", "user": "birder",
                                   "tags": "eagle, bird, raptor",
                                   "videos": {"medium": {"url": "https://cdn.pixabay/76.mp4", "width": 1920, "height": 1080}}},
                                  {"id": 77, "duration": 12, "pageURL": "https://pixabay.com/videos/id-77/", "user": "pixuser",
                                   "tags": params["q"].replace(" ", ", "),
                                   "videos": {"medium": {"url": "https://cdn.pixabay/77.mp4", "width": 1920, "height": 1080},
                                              "large": {"url": "", "width": 0, "height": 0}}}]})
        return Resp(body=self.clip)


class FootageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpc = tempfile.TemporaryDirectory()
        cls.clip = make_mp4(Path(cls.tmpc.name) / "c.mp4")

    @classmethod
    def tearDownClass(cls):
        cls.tmpc.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (config.VIDEOS, content.complete, content.check_links, config.ROOT, footage.env)
        self.saved_settings = footage.settings
        base = footage.settings
        footage.settings = lambda: dict(base(), providers=["commons", "pexels", "pixabay"])
        config.VIDEOS = Path(self.tmp.name)
        content.complete = lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent to Claude"))
        content.check_links = lambda sources, seen=(): [s.update(status="ok") for s in sources]
        footage.env = lambda name: {"PEXELS_API_KEY": "pk", "PIXABAY_API_KEY": "xk"}.get(name)
        (config.VIDEOS / "f").mkdir()
        self.v = config.Video("f")
        self.v.script.write_text(SCRIPT, encoding="utf-8")
        self.beats = Script(SCRIPT).beats(6, 16)

    def tearDown(self):
        config.VIDEOS, content.complete, content.check_links, config.ROOT, footage.env = self.saved
        footage.settings = self.saved_settings
        self.tmp.cleanup()

    def scenes(self, **extra):
        sc = [
            {"id": "S1-01", "beats": [1], "type": "footage", "search": "stock market trading screen",
             "visual": "traders at screens"},
            {"id": "S1-02", "beats": [2], "type": "footage", "source": "DOJ press conference, Dec 13 2022",
             "source_at": "3:10", "credit": "Video: U.S. Department of Justice", "start": 1.5},
            {"id": "S1-03", "beats": [3], "type": "reuse", "reuse_of": "S1-01"},
            {"id": "S2-01", "beats": [4, 5], "type": "footage", "search": "bahamas aerial ocean",
             "mj_prompt": "a turquoise bay from above"},
            {"id": "S2-02", "beats": [6], "type": "card", "card": {"kind": "stat", "text": "$8B", "sub": "missing"}},
            {"id": "S3-01", "beats": [7, 8], "type": "footage", "search": "nothing matches this search at all"},
            {"id": "S3-02", "beats": [9], "type": "still", "mj_prompt": "an empty office"},
        ]
        for s in sc:
            s.update(extra.get(s["id"], {}))
        return sc

    def adopt(self, scenes=None):
        write_json(self.v.shotlist, {"beats": self.beats, "scenes": scenes or self.scenes()})
        return quiet(content.shotlist, self.v)

    def test_shot_list_takes_footage_scenes(self):
        _, log = self.adopt()
        self.assertIn("4 footage", log)
        by = {s["id"]: s for s in read_json(self.v.shotlist)["scenes"]}
        self.assertEqual(by["S1-01"]["search"], "stock market trading screen")
        self.assertEqual(by["S1-02"]["start"], 1.5)
        self.assertEqual(by["S1-02"]["credit"], "Video: U.S. Department of Justice")
        self.assertIn("mj_full", by["S2-01"])
        self.assertNotIn("mj_full", by["S1-01"])
        sheet = self.v.prompts_md.read_text(encoding="utf-8")
        self.assertIn("Footage to grab: DOJ press conference", sheet)
        self.assertIn('Stock video search: "bahamas aerial ocean"', sheet)

    def test_bad_footage_scenes_are_listed(self):
        bad = self.scenes(**{"S1-01": {"search": ""}, "S1-02": {"start": "soon", "source_url": "ftp://x"}})
        write_json(self.v.shotlist, {"beats": self.beats, "scenes": bad})
        with self.assertRaises(SystemExit) as e:
            quiet(content.shotlist, self.v)
        msg = str(e.exception)
        self.assertIn("S1-01: a footage scene needs a search", msg)
        self.assertIn("S1-02: source_url must start with http", msg)
        self.assertIn("S1-02: start must be a number", msg)

    def test_fetch_downloads_stock_and_writes_todo(self):
        self.adopt()
        fake = FakeStock(self.clip, pexels_empty_for=("nothing",))
        res, _ = quiet(footage.fetch, self.v, session=fake)
        got = {sid: c for sid, c in res["got"]}
        self.assertEqual(set(got), {"S1-01", "S2-01", "S3-01"})
        self.assertEqual(got["S1-01"]["provider"], "pexels")
        self.assertGreaterEqual(got["S1-01"]["duration"], 6)  # the 4 s clip is too short for the scene
        self.assertEqual(got["S1-01"]["width"], 1920)  # not the SD, vertical or 4K file
        self.assertEqual(got["S3-01"]["provider"], "pixabay")  # Pexels found nothing, even shortened
        self.assertTrue((self.v.assets("clips") / "S1-01.mp4").exists())
        auth = [h for u, p, h in fake.calls if u == footage.PEXELS_URL]
        self.assertEqual(auth[0]["Authorization"], "pk")
        ledger = read_json(self.v.dir / "assets" / "footage.json")
        self.assertEqual(ledger["scenes"]["S1-01"]["author"], "Shooter 1")
        todo = (self.v.dir / "footage_todo.md").read_text(encoding="utf-8")
        self.assertIn("S1-02", todo)
        self.assertIn("Grab: DOJ press conference, Dec 13 2022, from 3:10", todo)
        self.assertNotIn("### S1-01", todo)
        # second run: nothing is downloaded again
        res2, _ = quiet(footage.fetch, self.v, session=fake)
        self.assertEqual(res2["got"], [])
        self.assertEqual(sorted(res2["skipped"]), ["S1-01", "S2-01", "S3-01"])
        # credits for the description
        self.assertEqual(footage.credits(self.v), ["Stock footage from Pexels by Shooter 1",
                                                   "Stock footage from Pixabay by pixuser"])
        self.assertEqual(footage.scene_credits(self.v), ["Video: U.S. Department of Justice"])

    def test_unrelated_clips_are_refused(self):
        cands = [{"provider": "pixabay", "id": "1", "duration": 30, "words": "eagle, bird, raptor"},
                 {"provider": "pixabay", "id": "2", "duration": 5, "words": "documents, signing, contract, pen"},
                 {"provider": "pixabay", "id": "3", "duration": 20, "words": "goat, farm"}]
        self.assertEqual(footage.pick(cands, set(), 6, "signing document pen close up")["id"], "2")
        self.assertIsNone(footage.pick(cands[:1] + cands[2:], set(), 6, "signing document pen close up"))
        self.assertEqual(footage.relevance("empty office at night", "kingfisher, bird, branch"), (0, 2))

    def test_same_stock_clip_is_not_used_twice(self):
        sc = self.scenes(**{"S2-01": {"search": "stock market trading screen"}})
        self.adopt(sc)
        res, _ = quiet(footage.fetch, self.v, session=FakeStock(self.clip))
        got = {sid: c for sid, c in res["got"]}
        self.assertNotEqual(got["S1-01"]["id"], got["S2-01"]["id"])

    def test_no_key_lists_scenes(self):
        self.adopt()
        footage.env = lambda name: None
        res, log = quiet(lambda: footage.report(self.v, footage.fetch(self.v, session=FakeStock(self.clip))))
        self.assertIn("no stock key is set", log)
        self.assertFalse(any(self.v.assets("clips").iterdir()))

    def test_direct_source_url_is_downloaded(self):
        sc = self.scenes(**{"S1-02": {"source_url": "https://www.justice.gov/media/123/dl.mp4?x=1"}})
        self.adopt(sc)
        res, _ = quiet(footage.fetch, self.v, session=FakeStock(self.clip), only=["S1-02"])
        self.assertEqual(res["direct"], ["S1-02"])
        self.assertTrue((self.v.assets("clips") / "S1-02.mp4").exists())

    def test_cut_plan_uses_clip_screenshot_and_placeholder(self):
        self.adopt()
        (self.v.assets("clips") / "S1-02.mp4").write_bytes(self.clip)
        from PIL import Image
        Image.new("RGB", (1600, 900), (40, 40, 40)).save(self.v.assets("images") / "S2-01.png")
        (self.v.assets("clips") / "S1-01.mp4").write_bytes(self.clip)
        shot = read_json(self.v.shotlist)
        tscenes = [{"id": s["id"], "part": s["part"], "frames": 150, "start": i * 5.0, "end": i * 5.0 + 5}
                   for i, s in enumerate(shot["scenes"])]
        plan, _ = quiet(cut.scene_plan, self.v, tscenes, 30, 960, 540)
        by = {p["scene"]["id"]: p for p in plan}
        j = by["S1-02"]["job"]
        self.assertEqual(j["kind"], "clip")
        self.assertAlmostEqual(j["start"], 1.5)
        self.assertTrue(j.get("overlay"))  # the credit
        self.assertEqual(by["S1-03"]["job"]["kind"], "clip")  # reuse of footage plays a later part of the clip
        self.assertGreater(by["S1-03"]["job"]["start"], 0)
        self.assertEqual(by["S2-01"]["job"]["kind"], "still")  # a screenshot gets a camera move
        self.assertEqual(by["S3-01"]["note"], "missing footage")
        # render one clip segment and one vertical one to prove ffmpeg accepts the start offset
        from vidpipe.render import render_segment
        j = dict(j, grain=False, preset="ultrafast", crf=30, out=str(Path(self.tmp.name) / "seg.mp4"))
        render_segment(j)
        self.assertTrue(Path(j["out"]).stat().st_size > 1000)
        vplan, _ = quiet(cut.scene_plan, self.v, tscenes, 30, 540, 960, vertical=True)
        self.assertTrue({p["scene"]["id"]: p for p in vplan}["S1-02"]["job"].get("overlay"))

    def test_status_and_missing_footage(self):
        self.adopt()
        self.assertEqual(cli.missing_footage(self.v), ["S1-01", "S1-02", "S2-01", "S3-01"])
        (self.v.assets("clips") / "S1-01.mp4").write_bytes(self.clip)
        self.assertEqual(cli.missing_footage(self.v), ["S1-02", "S2-01", "S3-01"])

    def test_setkey_keeps_other_lines(self):
        config.ROOT = Path(self.tmp.name)
        env = config.ROOT / ".env"
        env.write_text("ANTHROPIC_API_KEY=\nELEVENLABS_API_KEY=abc123\nPEXELS_API_KEY=old\n", encoding="utf-8")

        class A:
            service, key = "pexels", "  NEWKEY123  "
        quiet(cli.cmd_setkey, A)
        self.assertEqual(env.read_text(encoding="utf-8"),
                         "ANTHROPIC_API_KEY=\nELEVENLABS_API_KEY=abc123\nPEXELS_API_KEY=NEWKEY123\n")
        A.service, A.key = "pixabay", "px9"
        quiet(cli.cmd_setkey, A)
        self.assertTrue(env.read_text(encoding="utf-8").endswith("PIXABAY_API_KEY=px9\n"))
        A.key = "has space"
        with self.assertRaises(SystemExit):
            quiet(cli.cmd_setkey, A)


if __name__ == "__main__":
    unittest.main()
