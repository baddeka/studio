"""List videos ("13 old-time winter tricks"): the item card ("SECRET 3 OF 13" with a polaroid photo), the 1..N
progress rail on the left, yellow keyword pop text and burned-in subtitles.

A video is a list video when its video.yaml says `format: list`. Its script has the headings
`## Intro: <title>`, `## Item 1: <name>` ... `## Item N: <name>`, `## Outro: <title>`."""
import math
import os
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .cards import font, text_h, wrap
from .config import ROOT, cfg
from .timing import ass_color, ass_time, caption_groups, split_lines
from .util import hex_rgb, write_text

ITEM_RE = re.compile(r"^(?:item|secret|tip|trick|hack|lesson|rule|step|no\.?|number|#)\s*(\d+)\s*[:.\-–—)]\s*(.+)$", re.I)
LABEL_WORDS = r"(?:item|secret|tip|trick|hack|lesson|rule|step)"


def settings():
    d = {"label": "SECRET", "yellow": "#FFD21F", "card_seconds": 3.2, "rail": True, "subtitles": True,
         "pop_seconds": 1.6, "logo": "", "short_hook": True}
    d.update(cfg().get("list", {}) or {})
    return d


def is_list(video):
    return str(video.meta.get("format", "")).strip().lower() == "list"


def label(video):
    return str(video.meta.get("list_label") or settings()["label"]).strip().upper() or "SECRET"


def parse_item(title):
    """("Item 3: Salt on the windowsill") -> (3, "Salt on the windowsill"); not an item -> (None, title)."""
    m = ITEM_RE.match(title.strip())
    return (int(m.group(1)), m.group(2).strip()) if m else (None, title.strip())


def items(parts):
    """{part number: {"k": item number, "total": N, "name": ...}} for the item parts of a list script."""
    found = {}
    for p in parts:
        k, name = parse_item(p["title"])
        if k is not None:
            found[p["n"]] = {"k": k, "name": name}
    total = max([x["k"] for x in found.values()], default=0)
    for x in found.values():
        x["total"] = total
    return found


def check_script(parts):
    """Problems with the headings of a list script (empty list = fine)."""
    its = items(parts)
    problems = []
    if len(its) < 3:
        problems.append("a list video needs at least 3 '## Item N: name' parts")
        return problems
    ks = [its[p["n"]]["k"] for p in parts if p["n"] in its]
    if ks != list(range(1, len(ks) + 1)):
        problems.append(f"the items must be numbered 1, 2, 3 ... in order (found {', '.join(map(str, ks))})")
    seen_item = False
    for p in parts:
        if p["n"] in its:
            seen_item = True
        elif seen_item and p is not parts[-1]:
            problems.append(f"'{p['title']}' sits between the items; only an intro before and an outro after are allowed")
    long = [its[n]["name"] for n in its if len(its[n]["name"]) > 48]
    if long:
        problems.append("item names should stay under about 40 characters: " + "; ".join(long[:3]))
    return problems


def item_shorts(video, script, beats):
    """One Short per item: from the item's first beat to its last (vp shorts trims it to whole sentences)."""
    its = items(script.parts)
    lab = label(video)
    out = []
    for p in script.parts:
        it = its.get(p["n"])
        bs = [b["id"] for b in beats if b["part"] == p["n"]]
        if not it or not bs:
            continue
        out.append({"title": f"{lab.title()} {it['k']}: {it['name']}", "hook": "", "beat_from": bs[0], "beat_to": bs[-1],
                    "why": "one Short per list item", "item": it["k"]})
    return out


def chapter_title(title, lab):
    k, name = parse_item(title)
    if k is None:
        return title.split(":", 1)[-1].strip() if re.match(r"^(intro|outro|introduction|conclusion)\s*:", title, re.I) else title
    return f"{lab.title()} {k}: {name}"


# ---------- drawing ----------

def yellow():
    return hex_rgb(settings()["yellow"])


def _u(w, h):
    return (w / 1080) if h > w else (h / 1080)


@lru_cache(maxsize=64)
def rail(k, total, w, h):
    """The numbered progress rail on the left: done items dim, the current one yellow, the rest outlined."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if total < 2 or h > w:
        return img
    u = _u(w, h)
    d = 44 * u
    gap = min(18 * u, (h * 0.8 - total * d) / max(1, total - 1))
    span = total * d + (total - 1) * gap
    x = 34 * u
    y0 = (h - span) / 2
    shade = Image.new("L", (int(x * 2 + d + 40 * u), h), 0)
    sd = ImageDraw.Draw(shade)
    sd.rectangle([0, 0, int(shade.width * 0.5), h], fill=120)
    shade = shade.filter(ImageFilter.GaussianBlur(28 * u))
    dark = Image.new("RGBA", shade.size, (0, 0, 0, 255))
    dark.putalpha(shade)
    img.alpha_composite(dark, (0, 0))
    dr = ImageDraw.Draw(img)
    cx = x + d / 2
    dr.line([cx, y0 + d / 2, cx, y0 + span - d / 2], fill=(255, 255, 255, 70), width=max(1, int(2 * u)))
    y_col = yellow()
    for i in range(1, total + 1):
        y = y0 + (i - 1) * (d + gap)
        box = [x, y, x + d, y + d]
        if i == k:
            g = 7 * u
            dr.ellipse([box[0] - g, box[1] - g, box[2] + g, box[3] + g], fill=y_col + (60,))
            dr.ellipse(box, fill=y_col + (255,))
            f = font("display", 27 * u)
            fill = (17, 17, 17, 255)
        elif i < k:
            dr.ellipse(box, fill=(255, 255, 255, 215))
            f = font("display", 24 * u)
            fill = (30, 30, 30, 255)
        else:
            dr.ellipse(box, fill=(0, 0, 0, 150), outline=(255, 255, 255, 150), width=max(1, int(2 * u)))
            f = font("display", 24 * u)
            fill = (255, 255, 255, 190)
        t = str(i)
        tw = f.getlength(t)
        bb = f.getbbox(t)
        dr.text((cx - tw / 2, y + d / 2 - (bb[1] + bb[3]) / 2), t, font=f, fill=fill)
    return img


def polaroid(photo, width):
    """A white instant-photo frame around the picture, slightly turned, with a soft shadow."""
    pw = int(width)
    ph = int(pw * 0.78)
    pic = ImageOps.fit(photo.convert("RGB"), (pw, ph), Image.LANCZOS)
    pic = ImageOps.autocontrast(pic, cutoff=0.5)
    m = int(pw * 0.055)
    frame = Image.new("RGBA", (pw + 2 * m, ph + m + int(m * 3.2)), (246, 243, 236, 255))
    frame.paste(pic, (m, m))
    rot = frame.rotate(-3.5, resample=Image.BICUBIC, expand=True)
    sh = Image.new("RGBA", (rot.width + 80, rot.height + 80), (0, 0, 0, 0))
    alpha = Image.new("L", rot.size, 0)
    alpha.paste(rot.getchannel("A").point(lambda a: int(a * 0.7)), (0, 0))
    sh.paste((0, 0, 0, 255), (40 + 14, 40 + 22), alpha)
    sh = sh.filter(ImageFilter.GaussianBlur(18))
    sh.alpha_composite(rot, (40, 40))
    return sh


def item_card(k, total, name, lab, photo, w, h):
    """Full-frame overlay for the first seconds of an item: dark scrim, polaroid photo, "SECRET 3 OF 13", name."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    u = _u(w, h)
    vertical = h > w
    scrim = Image.new("RGBA", (w, h), (8, 6, 4, 165))
    img.alpha_composite(scrim)
    y_col = yellow()
    head = f"{lab} {k} OF {total}"
    if vertical:
        pw = w * 0.62
        if photo is not None:
            pol = polaroid(photo, pw)
            img.alpha_composite(pol, (int((w - pol.width) / 2), int(h * 0.06)))
            ty = h * 0.06 + pol.height
        else:
            ty = h * 0.25
        fh = font("display", 64 * u)
        dr = ImageDraw.Draw(img)
        tw = fh.getlength(head)
        _outline_text(dr, ((w - tw) / 2, ty), head, fh, y_col + (255,), 4 * u)
        ty += text_h(fh) + 16 * u
        fn = font("display", 80 * u)
        for line in wrap(name.upper(), fn, w * 0.86)[:3]:
            lw = fn.getlength(line)
            _outline_text(dr, ((w - lw) / 2, ty), line, fn, (255, 255, 255, 255), 5 * u)
            ty += text_h(fn) * 1.02
        return img
    left = w * 0.09
    if photo is not None:
        pol = polaroid(photo, w * 0.33)
        img.alpha_composite(pol, (int(left - 30 * u), int((h - pol.height) / 2)))
        tx = left + pol.width + 30 * u
    else:
        tx = w * 0.14
    maxw = w - tx - w * 0.06
    dr = ImageDraw.Draw(img)
    fh = font("display", 74 * u)
    fn_size = 128 * u
    fn = font("display", fn_size)
    lines = wrap(name.upper(), fn, maxw)
    while len(lines) > 3 and fn_size > 70 * u:
        fn_size -= 6 * u
        fn = font("display", fn_size)
        lines = wrap(name.upper(), fn, maxw)
    lines = lines[:3]
    block = text_h(fh) + 26 * u + len(lines) * text_h(fn) * 1.02
    ty = (h - block) / 2
    _outline_text(dr, (tx, ty), head, fh, y_col + (255,), 4 * u)
    bar_y = ty + text_h(fh) + 8 * u
    dr.rectangle([tx, bar_y, tx + min(maxw, fh.getlength(head)), bar_y + 6 * u], fill=y_col + (255,))
    ty = bar_y + 20 * u
    for line in lines:
        _outline_text(dr, (tx, ty), line, fn, (255, 255, 255, 255), 5 * u)
        ty += text_h(fn) * 1.02
    return img


def _outline_text(dr, xy, text, f, fill, stroke):
    dr.text(xy, text, font=f, fill=fill, stroke_width=max(1, int(stroke)), stroke_fill=(0, 0, 0, 230))


def logo_overlay(w, h):
    p = settings().get("logo")
    if not p:
        return None
    path = Path(p) if Path(p).is_absolute() else ROOT / p
    if not path.exists():
        return None
    u = _u(w, h)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    lg = Image.open(path).convert("RGBA")
    s = 92 * u / max(lg.size)
    lg = lg.resize((max(1, int(lg.width * s)), max(1, int(lg.height * s))), Image.LANCZOS)
    a = lg.getchannel("A").point(lambda v: int(v * 0.85))
    lg.putalpha(a)
    img.alpha_composite(lg, (int(34 * u), int(h - lg.height - 30 * u)))
    return img


def first_frame(path, out):
    """A still from a clip, for the polaroid."""
    from .config import ffmpeg_bin
    from .util import run
    run([ffmpeg_bin(), "-y", "-v", "error", "-ss", "0.4", "-i", str(path), "-frames:v", "1", str(out)])
    return out


# ---------- subtitles and pop words (libass) ----------

def ass_header(w, h):
    st = cfg()["style"]
    u = _u(w, h)
    y = ass_color(settings()["yellow"])
    return (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {w}\nPlayResY: {h}\nWrapStyle: 2\n"
            "ScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding\n"
            f"Style: Sub,Inter,{int(52 * u)},{ass_color(st['text'])},{y},&H00000000,&H80000000,"
            f"-1,0,0,0,100,100,0,0,1,{max(2, round(3.2 * u))},{max(1, round(1.5 * u))},2,"
            f"{int(w * 0.12)},{int(w * 0.12)},{int(58 * u)},1\n"
            f"Style: Pop,Anton,{int(150 * u)},{y},{y},&H00000000,&H64000000,"
            f"0,0,0,0,100,100,2,0,1,{max(3, round(6 * u))},{max(2, round(4 * u))},2,"
            f"{int(w * 0.1)},{int(w * 0.1)},{int(h * 0.20)},1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")


def _esc(text):
    return text.replace("\\", "").replace("{", "(").replace("}", ")")


def caption_cues(words, max_chars=76, max_dur=4.5):
    """Subtitle cues that end where sentences end (or at a comma once a line is long), two lines at most."""
    groups, cur = [], []
    for w in words:
        if cur:
            text = " ".join(x["text"] for x in cur + [w])
            if len(text) > max_chars or w["end"] - cur[0]["start"] > max_dur or w["start"] - cur[-1]["end"] > 0.6:
                groups.append(cur)
                cur = []
        cur.append(w)
        n = len(" ".join(x["text"] for x in cur))
        if w["text"].endswith((".", "?", "!")) or (w["text"].endswith((",", ";", ":")) and n > 44):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    cues = []
    for i, g in enumerate(groups):
        nxt = groups[i + 1][0]["start"] if i + 1 < len(groups) else g[-1]["end"] + 1
        end = min(max(g[-1]["end"] + 0.2, g[0]["start"] + 0.8), nxt - 0.02)
        text = " ".join(w["text"] for w in g)
        cues.append({"start": g[0]["start"], "end": end, "text": "\\N".join(_esc(x) for x in split_lines(text, 40))})
    return cues


def segment_ass(path, w, h, t0, t1, cues, pop=None, pop_at=0.0):
    """One .ass file for one segment (times relative to its start). Returns True when it has any event."""
    events = []
    for c in cues:
        a, b = max(c["start"], t0), min(c["end"], t1)
        if b - a < 0.05:
            continue
        events.append(f"Dialogue: 0,{ass_time(a - t0)},{ass_time(b - t0)},Sub,,0,0,0,,{c['text']}")
    if pop:
        a = max(0.0, pop_at)
        b = min(t1 - t0, a + settings()["pop_seconds"])
        if b - a > 0.3:
            events.append(f"Dialogue: 1,{ass_time(a)},{ass_time(b)},Pop,,0,0,0,,"
                          "{\\fad(60,220)\\fscx135\\fscy135\\t(0,140,\\fscx96\\fscy96)\\t(140,220,\\fscx100\\fscy100)}"
                          + _esc(pop.upper()))
    if not events:
        return False
    write_text(path, ass_header(w, h) + "\n".join(events) + "\n")
    return True


def fonts_dir_rel(from_dir):
    return os.path.relpath(ROOT / "library" / "fonts", from_dir).replace("\\", "/")
