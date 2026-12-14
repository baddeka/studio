"""Bring an older config.yaml up to date for AI pictures (fal.ai), Wikimedia Commons and list videos,
keeping everything already set in it (voice, music...). Safe to run twice: python -m vidpipe.patch_config"""
import re
import shutil
import sys
from pathlib import Path

from .config import ROOT

NEW_BLOCKS = """fal:
  # AI pictures and clips on fal.ai (key: vp setkey fal <key>). vp images / vp animate, and vp run does both.
  model: fal-ai/z-image/turbo     # about 1 cent per picture; fal-ai/nano-banana is more realistic (4 cents)
  style: "photorealistic documentary photograph, rural American farmhouse life of the 1930s to 1950s, warm natural window light, muted earthy colors, worn wood and cast iron, 35mm film, fine grain, shallow depth of field, no text, no logos, no watermark"
  max_usd: 6.0                    # vp images asks before spending more than this in one go
  video_model: minimax/h3-max-turbo/image-to-video
  video_resolution: 768P
  video_seconds: 5
  video_price_per_second: 0.04    # 768P: 5 s = 20 cents
  max_clips: 6
  video_max_usd: 2.0
  auto: true                      # vp run makes the missing pictures and clips when a fal key is set

list:
  # List videos (video.yaml: format: list). See LIST.md.
  label: SECRET                   # "SECRET 3 OF 13"; a video can set list_label in video.yaml
  yellow: "#FFD21F"
  card_seconds: 3.2               # how long the item card stays at the start of each item
  rail: true                      # the 1..N numbers on the left
  subtitles: true                 # burned-in subtitles in list videos
  logo: ""                        # e.g. branding/logo.png, shown small in the bottom-left corner

"""
DISCLAIMER = ('  # last line of every video description (a video can set its own: "disclaimer" in 05_package.json)\n'
              '  disclaimer: "General information only. Follow local emergency guidance and the instructions for '
              'your own appliances."\n')


def patch(text):
    done = []
    if not re.search(r"^fal:", text, re.M):
        if re.search(r"^midjourney:", text, re.M):
            text = re.sub(r"^midjourney:", NEW_BLOCKS + "midjourney:", text, count=1, flags=re.M)
        else:
            text = text.rstrip("\n") + "\n\n" + NEW_BLOCKS
        done.append("added the fal and list sections")
    if "disclaimer:" not in text:
        m = re.search(r"^channel:\n(  .*\n)*", text, re.M)
        if m:
            text = text[:m.end()] + DISCLAIMER + text[m.end():]
        else:
            text = "channel:\n" + DISCLAIMER + "\n" + text
        done.append("added the description disclaimer for the new channel")
    new = re.sub(r"^(\s+providers:\s*)\[\s*pexels\s*,\s*pixabay\s*\][^\n]*",
                 r"\1[commons, pixabay, pexels]   # tried in this order; commons = Wikimedia Commons (no key); "
                 "a site without a key is skipped\n  commons_photos: true            # nothing found anywhere: use a "
                 "Commons photo (with a camera move) instead", text, count=1, flags=re.M)
    if new != text:
        text = new
        done.append("footage now tries Wikimedia Commons first")
    new = re.sub(r"^(\s+max_images:\s*)130\b[^\n]*", r"\g<1>250                 # new pictures per video (fal.ai "
                 "pictures cost about 1 cent each)", text, count=1, flags=re.M)
    new = re.sub(r"^(\s+max_motion:\s*)20\b[^\n]*", r"\g<1>6                   # AI clips per video (fal.ai, about "
                 "20 cents each)", new, count=1, flags=re.M)
    if new != text:
        text = new
        done.append("picture and clip limits raised for fal.ai")
    return text, done


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    path = Path(argv[0]) if argv else ROOT / "config.yaml"
    old = path.read_text(encoding="utf-8")
    new, done = patch(old)
    if not done:
        print("config.yaml is already up to date")
        return 0
    backup = path.with_name(path.name + ".before-list")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(new, encoding="utf-8")
    import yaml
    yaml.safe_load(new)
    print("config.yaml: " + "; ".join(done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
