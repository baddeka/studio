import shutil

from PIL import Image
from pathlib import Path
from xml.sax.saxutils import escape

from .cards import chapter_overlay, credit_overlay, lower_third, placeholder
from .config import cfg
from .content import render_package_md
from .music import build_bed, describe
from .render import (concat, job_key, mix_audio, mux, probe_duration, render_all, sfx_track)
from .timing import compute, write_srt
from .listfmt import is_list
from .util import file_sig, read_json, say, sha, warn, write_text

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
CLIP_EXT = (".mp4", ".mov", ".webm", ".mkv")


def find_assets(video):
    found = {}
    for kind, exts in (("image", IMAGE_EXT), ("clip", CLIP_EXT)):
        folder = video.assets("images" if kind == "image" else "clips")
        for f in folder.iterdir():
            if f.suffix.lower() in exts and not f.name.startswith("_"):
                found.setdefault(f.stem.upper(), {})[kind] = f
    return found


def music_tracks(video):
    """Every song the video could use (mood folders and loose songs)."""
    from .music import all_tracks
    return all_tracks(video)


def scene_plan(video, tscenes, fps, w, h, draft=False, vertical=False):
    """Decide what each scene shows and build its render job."""
    v = cfg()["video"]
    shot = read_json(video.shotlist)
    by_id = {s["id"]: s for s in shot["scenes"]}
    assets = find_assets(video)
    titles = {p["n"]: p["title"] for p in shot["parts"]}
    seg_dir = video.edit("segments_v" if vertical else ("segments_draft" if draft else "segments"))
    ov_dir = video.edit("overlays")
    seg_dir.mkdir(parents=True, exist_ok=True)
    ov_dir.mkdir(parents=True, exist_ok=True)
    lst = list_context(video, shot, w, h, vertical) if is_list(video) else None
    from .footage import load_ledger
    ledger = load_ledger(video)["scenes"]
    plan = []
    for i, st in enumerate(tscenes):
        sc = by_id[st["id"]]
        prev_part = tscenes[i - 1]["part"] if i > 0 else None
        next_part = tscenes[i + 1]["part"] if i + 1 < len(tscenes) else None
        job = {"w": w, "h": h, "fps": fps, "frames": st["frames"], "grain": v.get("grain", True),
               "grain_strength": v.get("grain_strength", 6), "max_mbps": v.get("max_mbps", 8),
               "preset": v["preset"], "crf": v["crf"]}
        if draft:
            job.update(preset="ultrafast", crf=26, grain=False)
        note = ""
        a = assets.get(sc["id"].upper(), {})
        src_scene = sc
        if sc["type"] == "reuse" and sc.get("reuse_of"):
            a = assets.get(sc["reuse_of"].upper(), {})
            src_scene = by_id.get(sc["reuse_of"], sc)
        if sc["type"] == "card":
            job.update(kind="card", card=sc["card"])
        elif src_scene["type"] == "footage" and a.get("clip"):
            clip_dur = probe_duration(a["clip"])
            start = float(src_scene.get("start") or 0)
            if sc is not src_scene:
                # a reused clip starts later, so the same shot does not play twice
                start = min(start + max(2.0, clip_dur / 2), max(0.0, clip_dur - 2.0))
            start = min(start, max(0.0, clip_dur - 1.0))
            job.update(kind="clip", src=str(a["clip"]), clip_dur=max(0.1, clip_dur - start), start=start,
                       max_slow=float(cfg().get("footage", {}).get("max_slow", 1.5)), vignette=True)
            if job["clip_dur"] * job["max_slow"] < st["frames"] / fps:
                note = "footage shorter than the scene; last frame is held"
        elif sc["type"] == "motion" and a.get("clip"):
            job.update(kind="clip", src=str(a["clip"]), clip_dur=probe_duration(a["clip"]), vignette=True)
            if job["clip_dur"] * 1.35 < st["frames"] / fps:
                note = "clip shorter than the scene; last frame is held"
        elif a.get("image"):
            job.update(kind="still", src=str(a["image"]), camera=sc.get("camera") or "push_in", vignette=True)
            if sc["type"] == "motion":
                note = "no Kling clip yet; using the still image"
        else:
            need = "footage" if src_scene["type"] == "footage" else "image"
            ph = ov_dir / f"ph_{sc['id']}_{w}x{h}_{sha(sc.get('visual'), sc.get('mj_prompt'), sc.get('search'), sc.get('source'), need, n=6)}.png"
            if not ph.exists():
                placeholder(dict(src_scene, id=sc["id"], _need=need), w, h).save(ph)
            job.update(kind="image", src=str(ph))
            note = "missing footage" if need == "footage" else "missing image"
        credit = src_scene.get("credit") if src_scene["type"] == "footage" else ""
        if src_scene["type"] == "footage" and not credit:
            credit = (ledger.get(src_scene["id"]) or {}).get("credit", "")
        if credit and vertical:
            ov = ov_dir / f"cr_{sha(credit, w, h, n=10)}.png"
            if not ov.exists():
                credit_overlay(credit, w, h).save(ov)
            job.update(overlay=str(ov), ov_in=0.2, ov_out=st["frames"] / fps - 0.2)
        if lst:
            add_list_layers(lst, job, sc, st, src_scene, a, prev_part, ov_dir, fps)
        if not vertical:
            first = sc["part"] != prev_part and prev_part is not None
            job["fade_in"] = first
            job["fade_out"] = next_part is not None and next_part != sc["part"]
            layers = []
            if first and not lst:
                layers.append(("chapter", sc["part"], titles.get(sc["part"], "")))
            if sc.get("onscreen"):
                layers.append(("lower", sc["onscreen"]))
            if credit:
                layers.append(("credit", credit))
            if layers:
                ov = ov_dir / f"ov_{sha(layers, w, h, n=10)}.png"
                if not ov.exists():
                    img = None
                    for layer in layers:
                        part_img = (chapter_overlay(layer[1], layer[2], w, h) if layer[0] == "chapter"
                                    else credit_overlay(layer[1], w, h) if layer[0] == "credit"
                                    else lower_third(layer[1], w, h))
                        img = part_img if img is None else _over(img, part_img)
                    img.save(ov)
                dur = st["frames"] / fps
                job.update(overlay=str(ov), ov_in=0.45 if first else 0.5, ov_out=min(dur - 0.3, 3.6 if first else dur - 0.4))
        src_sig = file_sig(job["src"]) if job.get("src") else ""
        job["out"] = str(seg_dir / f"{sc['id']}_{job_key(job, src_sig)}.mp4")
        plan.append({"scene": sc, "timing": st, "job": job, "note": note})
    return plan


def list_context(video, shot, w, h, vertical):
    """What the list template needs while planning scenes: items per part, caption cues, the label."""
    from . import listfmt
    words = read_json(video.words, {}).get("words", [])
    st = listfmt.settings()
    return {"items": listfmt.items(shot["parts"]), "label": listfmt.label(video), "w": w, "h": h,
            "vertical": vertical, "words": words,
            "cues": listfmt.caption_cues(words) if (st["subtitles"] and not vertical) else [],
            "seen_parts": set(), "ass_dir": video.edit("ass"), "settings": st}


def add_list_layers(lst, job, sc, st, src_scene, a, prev_part, ov_dir, fps):
    """Item card on the first scene of each item, the progress rail, the logo, subtitles and the pop word."""
    from . import listfmt
    w, h = lst["w"], lst["h"]
    dur = st["frames"] / fps
    layers = []
    item = lst["items"].get(sc["part"])
    if item and not lst["vertical"] and lst["settings"].get("rail", True):
        p = ov_dir / f"rail_{item['k']}_{item['total']}_{w}x{h}.png"
        if not p.exists():
            listfmt.rail(item["k"], item["total"], w, h).save(p)
        layers.append({"src": str(p), "in": 0, "out": dur, "fade": 0})
    if item and sc["part"] not in lst["seen_parts"]:
        lst["seen_parts"].add(sc["part"])
        photo_src = a.get("image") or a.get("clip")
        key = sha(item, lst["label"], file_sig(photo_src) if photo_src else "", w, h, n=10)
        p = ov_dir / f"item_{key}.png"
        if not p.exists():
            photo = None
            if a.get("image"):
                photo = Image.open(a["image"])
            elif a.get("clip"):
                fr = ov_dir / f"frame_{key}.png"
                try:
                    listfmt.first_frame(a["clip"], fr)
                    photo = Image.open(fr)
                except Exception:  # noqa: BLE001 - a card without a photo is still fine
                    photo = None
            listfmt.item_card(item["k"], item["total"], item["name"], lst["label"], photo, w, h).save(p)
        out = min(float(lst["settings"]["card_seconds"]), dur - 0.15)
        if out > 0.8:
            layers.append({"src": str(p), "in": 0.0 if prev_part is None else 0.12, "out": out, "fade": 0.3})
    logo = ov_dir / f"logo_{w}x{h}.png"
    if lst["settings"].get("logo") and not lst["vertical"]:
        if not logo.exists():
            img = listfmt.logo_overlay(w, h)
            if img:
                img.save(logo)
        if logo.exists():
            layers.append({"src": str(logo), "in": 0, "out": dur, "fade": 0})
    if layers:
        job["layers"] = layers
    pop = (sc.get("pop") or "").strip() if not lst["vertical"] else ""
    t0, t1 = st["start"], st["start"] + dur
    if lst["cues"] or pop:
        pop_at = 0.35
        if pop:
            first = pop.lower().split()[0].strip(".,!?\"'")
            for wd in lst["words"]:
                if t0 <= wd["start"] < t1 and wd["text"].lower().strip(".,!?\"'").startswith(first[:5]):
                    pop_at = max(0.1, wd["start"] - t0 - 0.05)
                    break
        lst["ass_dir"].mkdir(parents=True, exist_ok=True)
        tmp = lst["ass_dir"] / "_tmp.ass"
        if listfmt.segment_ass(tmp, w, h, t0, t1, lst["cues"], pop=pop, pop_at=pop_at):
            body = tmp.read_text(encoding="utf-8")
            final = lst["ass_dir"] / f"{sc['id']}_{sha(body, n=10)}.ass"
            if not final.exists():
                tmp.replace(final)
            else:
                tmp.unlink()
            job["ass"] = str(final)
            job["fontsdir"] = listfmt.fonts_dir_rel(lst["ass_dir"])
            job["ass_sig"] = sha(body, n=10)


def _over(a, b):
    a = a.copy()
    a.alpha_composite(b)
    return a


def cleanup_segments(seg_dir, keep):
    keep = {Path(k).name for k in keep}
    for f in Path(seg_dir).glob("*.mp4"):
        if f.name not in keep:
            f.unlink(missing_ok=True)


def sfx_events(plan, offset=0.0):
    events = []
    for i, p in enumerate(plan):
        t = p["timing"]["start"] - offset
        if p["job"].get("fade_in"):
            events.append((t - 0.45, "whoosh", -15))
        card = p["scene"].get("card") if p["scene"]["type"] == "card" else None
        if card:
            if card["kind"] in ("stat", "compare", "date"):
                events.append((t + 0.05, "hit", -12))
            elif card["kind"] in ("quote", "document", "list"):
                events.append((t + 0.15, "tick", -20))
    return events


def build_cut(video, draft=False, workers=None, music=True):
    v = cfg()["video"]
    timing = compute(video)
    w, h = (960, 540) if draft else (v["width"], v["height"])
    plan = scene_plan(video, timing["scenes"], timing["fps"], w, h, draft=draft)
    jobs = [p["job"] for p in plan]
    seg_dir = Path(jobs[0]["out"]).parent
    cleanup_segments(seg_dir, [j["out"] for j in jobs])
    rendered = render_all(jobs, workers)
    name = "draft" if draft else "roughcut"
    video_only = concat([j["out"] for j in jobs], video.edit(f"{name}_video.mp4"))
    bed, sections = build_bed(video, timing, video.edit("music_bed.flac")) if music else (None, [])
    if not bed:
        video.edit("music_bed.flac").unlink(missing_ok=True)
    sfx = sfx_track(sfx_events(plan), timing["duration"], video.edit("sfx.flac")) if v.get("sfx", True) else None
    mix = mix_audio(video.voice_wav, timing["duration"], video.edit(f"{name}_mix.m4a"), music=bed, sfx=sfx)
    out = mux(video_only, mix, video.edit(f"{name}.mp4"))
    for tmp in (video_only, Path(video_only).with_suffix(".txt"), mix):
        Path(tmp).unlink(missing_ok=True)
    words_data = read_json(video.words)
    n_caps = write_srt(video, words_data["words"], video.edit("captions.srt"))
    if not draft:
        write_fcpxml(video, plan, timing, bed, sfx, words_data["duration"])
    render_package_md(video)
    write_report(video, plan, timing, rendered, out, sections if bed else [], n_caps)
    say(f"cut: {timing['duration'] / 60:.1f} min -> {out.relative_to(video.dir)}"
        + ("" if draft else ", timeline.fcpxml, captions.srt"))
    return out


def write_report(video, plan, timing, rendered, out, sections, n_caps):
    missing = [p for p in plan if p["note"] == "missing image"]
    no_footage = [p for p in plan if p["note"] == "missing footage"]
    notes = [p for p in plan if p["note"] and p["note"] not in ("missing image", "missing footage")]
    kinds = {}
    for p in plan:
        kinds[p["job"]["kind"]] = kinds.get(p["job"]["kind"], 0) + 1
    lines = [f"# Cut report: {video.slug}", "",
             f"- Output: {out.name}, {timing['duration'] / 60:.1f} min, {len(plan)} scenes ({rendered} re-rendered)",
             f"- Shown as: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())),
             f"- Music: {len(sections)} mood section(s)" if sections
             else "- Music: none - put songs in the mood folders in library/music (see MUSIC.md)",
             f"- Captions: {n_caps} cues in captions.srt (upload to YouTube as subtitles)", ""]
    if sections:
        from .music import credits
        lines += ["## Music", ""] + describe(sections) + [""]
        if credits(sections):
            lines += ["Credits (already in the description in 05_package.md):", ""] + [f"- {c}" for c in credits(sections)] + [""]
    if missing:
        lines += [f"## Missing images ({len(missing)})", "", "Open the scene board (vp board) to add them.", ""]
        lines += [f"- {p['scene']['id']} at {p['timing']['start']:.1f}s: {p['scene'].get('visual', '')}" for p in missing]
        lines.append("")
    if no_footage:
        lines += [f"## Missing footage ({len(no_footage)})", "",
                  f"Run vp footage {video.slug} for the stock clips; footage_todo.md lists the ones to grab yourself.", ""]
        lines += [f"- {p['scene']['id']} at {p['timing']['start']:.1f}s: {p['scene'].get('visual') or p['scene'].get('search') or p['scene'].get('source', '')}"
                  for p in no_footage]
        lines.append("")
    if notes:
        lines += ["## Notes", ""] + [f"- {p['scene']['id']}: {p['note']}" for p in notes] + [""]
    write_text(video.edit("report.md"), "\n".join(lines))
    if missing:
        warn(f"{len(missing)} scenes still need images (placeholders used) - see edit/report.md")
    if no_footage:
        warn(f"{len(no_footage)} scenes still need footage (placeholders used) - see edit/report.md")


def _url(path):
    """file:// URL of a local file (file:///C:/Users/... on Windows), spaces and other characters escaped."""
    return Path(path).resolve().as_uri()


def _attr(text):
    return escape(str(text), {'"': "&quot;"})


def write_fcpxml(video, plan, timing, bed=None, sfx=None, voice_duration=None):
    """A Final Cut Pro XML 1.8 timeline (DaVinci Resolve: File > Import > Timeline). In version 1.8 an asset
    names its file with a src attribute; 1.9 and later moved it into a media-rep element."""
    fps = timing["fps"]
    v = cfg()["video"]
    w, h = v["width"], v["height"]
    total = sum(int(p["timing"]["frames"]) for p in plan)
    voice_frames = min(total, round((voice_duration or timing.get("voice_duration") or timing["duration"]) * fps))

    def rt(frames):
        return f"{int(frames)}/{fps}s" if frames else "0s"

    res = [f'<format id="r1" name="FFVideoFormat{h}p{fps}" frameDuration="1/{fps}s" width="{w}" height="{h}"/>']
    clips = []
    for i, p in enumerate(plan, 1):
        n = p["timing"]["frames"]
        res.append(f'<asset id="a{i}" name="{_attr(p["scene"]["id"])}" src="{_attr(_url(p["job"]["out"]))}" '
                   f'start="0s" duration="{rt(n)}" hasVideo="1" format="r1"/>')
        clips.append((i, p, n))
    audio = [("av", "voice", video.voice_wav, voice_frames, 1)]
    if bed:
        audio.append(("am", "music", bed, total, 2))
    if sfx:
        audio.append(("ax", "effects", sfx, total, 1))
    for aid, name, path, frames, channels in audio:
        res.append(f'<asset id="{aid}" name="{name}" src="{_attr(_url(path))}" start="0s" duration="{rt(frames)}" '
                   f'hasAudio="1" audioSources="1" audioChannels="{channels}" audioRate="44100"/>')
    spine = []
    offset = 0
    for i, p, n in clips:
        inner = ""
        if i == 1:
            inner = "".join(f'<asset-clip ref="{aid}" lane="-{k}" offset="0s" name="{name}" duration="{rt(frames)}" '
                            f'start="0s"/>' for k, (aid, name, _, frames, _) in enumerate(audio, 1))
        spine.append(f'<asset-clip ref="a{i}" offset="{rt(offset)}" name="{_attr(p["scene"]["id"])}" '
                     f'duration="{rt(n)}" start="0s" format="r1">{inner}</asset-clip>')
        offset += n
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.8">\n<resources>\n'
           + "\n".join(res) + "\n</resources>\n<library>\n"
           f'<event name="{_attr(video.slug)}">\n<project name="{_attr(video.slug)} rough cut">\n'
           f'<sequence format="r1" duration="{rt(offset)}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" '
           'audioRate="48k">\n'
           "<spine>\n" + "\n".join(spine) + "\n</spine>\n</sequence>\n</project>\n</event>\n</library>\n</fcpxml>\n")
    write_text(video.edit("timeline.fcpxml"), xml)


def export_assets_for_editor(video):
    """Copy the rendered segments in order with readable names, for editors that import a folder."""
    timing = read_json(video.timing)
    out = video.edit("for_davinci")
    out.mkdir(exist_ok=True)
    for f in out.glob("*.mp4"):
        f.unlink()
    plan_dir = video.edit("segments")
    for k, st in enumerate(timing["scenes"], 1):
        matches = sorted(plan_dir.glob(f"{st['id']}_*.mp4"))
        if matches:
            shutil.copy2(matches[-1], out / f"{k:03d}_{st['id']}.mp4")
    return out
