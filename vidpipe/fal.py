"""AI pictures and short AI clips through fal.ai (pay per use; key: vp setkey fal <key>).

vp images <slug>   makes a picture for every still/motion scene that has none (from its mj_prompt + the channel style)
vp animate <slug>  turns the pictures of motion scenes into 5-second clips (image-to-video)
"""
import base64
import hashlib
import io
import time
from pathlib import Path

import requests
from PIL import Image

from .config import cfg, env
from .util import read_json, say, warn

QUEUE = "https://queue.fal.run/"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
CLIP_EXT = (".mp4", ".mov", ".webm", ".mkv")


def settings():
    d = {"model": "fal-ai/z-image/turbo", "width": 1920, "height": 1088,
         "style": "photorealistic documentary photograph, rural American farmhouse life of the 1930s to 1950s, "
                  "warm natural window light, muted earthy colors, worn wood and cast iron, 35mm film, fine grain, "
                  "shallow depth of field, no text, no logos, no watermark",
         "price": {"fal-ai/z-image/turbo": 0.011, "fal-ai/nano-banana": 0.039, "fal-ai/flux/schnell": 0.007},
         "max_usd": 6.0,
         "video_model": "minimax/h3-max-turbo/image-to-video", "video_resolution": "768P", "video_seconds": 5,
         "video_price_per_second": 0.04, "max_clips": 6, "video_max_usd": 2.0}
    d.update(cfg().get("fal", {}) or {})
    return d


class FalError(RuntimeError):
    pass


def _key():
    k = env("FAL_KEY")
    if not k:
        raise SystemExit("No fal.ai key yet. Get one at fal.ai/dashboard/keys and run: vp setkey fal <key>")
    return k


def _headers():
    return {"Authorization": f"Key {_key()}", "Content-Type": "application/json"}


def call(model, payload, session=requests, poll=2.0, timeout=900):
    """Run one fal model through its queue and return the result JSON."""
    r = session.post(QUEUE + model, json=payload, headers=_headers(), timeout=60)
    if r.status_code in (401, 403):
        raise FalError("fal.ai refused the key. Check FAL_KEY in .env (vp setkey fal <key>) and that the account has credit.")
    if r.status_code == 402 or "balance" in r.text.lower() and r.status_code >= 400:
        raise FalError("fal.ai says the balance is too low. Add credit at fal.ai/dashboard/billing.")
    if r.status_code >= 400:
        raise FalError(f"fal.ai {model}: {r.status_code} {r.text[:400]}")
    job = r.json()
    status_url = job.get("status_url") or f"{QUEUE}{model}/requests/{job['request_id']}/status"
    result_url = job.get("response_url") or f"{QUEUE}{model}/requests/{job['request_id']}"
    t0 = time.time()
    while True:
        st = session.get(status_url, headers=_headers(), timeout=60)
        if st.status_code >= 400:
            raise FalError(f"fal.ai status: {st.status_code} {st.text[:300]}")
        s = st.json().get("status")
        if s == "COMPLETED":
            break
        if s not in ("IN_QUEUE", "IN_PROGRESS"):
            raise FalError(f"fal.ai {model}: {st.text[:300]}")
        if time.time() - t0 > timeout:
            raise FalError(f"fal.ai {model}: no result after {timeout // 60} minutes")
        time.sleep(poll)
    res = session.get(result_url, headers=_headers(), timeout=120)
    if res.status_code >= 400:
        raise FalError(f"fal.ai {model}: {res.status_code} {res.text[:400]}")
    return res.json()


def image_payload(model, prompt, s, seed):
    if "nano-banana" in model or "gemini" in model:
        return {"prompt": prompt, "aspect_ratio": "16:9", "num_images": 1, "output_format": "png"}
    p = {"prompt": prompt, "image_size": {"width": int(s["width"]), "height": int(s["height"])}, "num_images": 1,
         "output_format": "png", "seed": seed}
    if "z-image" in model:
        p["num_inference_steps"] = 8
    return p


def full_prompt(scene, s=None):
    s = s or settings()
    core = (scene.get("image_prompt") or scene.get("mj_prompt") or scene.get("visual") or "").strip().rstrip(".")
    return f"{core}. {s['style']}" if s.get("style") else core


def _seed(sid, prompt):
    return int(hashlib.sha1(f"{sid}|{prompt}".encode()).hexdigest()[:8], 16) % 2_000_000_000


def _download(url, dest, session=requests):
    tmp = Path(dest).with_suffix(".part")
    if url.startswith("data:"):
        tmp.write_bytes(base64.b64decode(url.split(",", 1)[1]))
    else:
        with session.get(url, stream=True, timeout=180) as r:
            r.raise_for_status()
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(1 << 20):
                    fh.write(chunk)
    tmp.replace(dest)
    return dest


def _has(folder, sid, exts):
    return any(f.suffix.lower() in exts for f in folder.glob(f"{sid}.*"))


def _log(video, step, usd, **extra):
    from .llm import log_cost
    log_cost(video.logs, step, usd, **extra)


def image_todo(video, only=None, force=False):
    shot = read_json(video.shotlist)
    if not shot:
        raise SystemExit("No shot list yet.")
    want = {x.upper() for x in only} if only else None
    out = []
    for sc in shot["scenes"]:
        if sc["type"] not in ("still", "motion"):
            continue
        if want and sc["id"].upper() not in want:
            continue
        if not force and _has(video.assets("images"), sc["id"], IMAGE_EXT):
            continue
        out.append(sc)
    return out


def make_images(video, only=None, force=False, model=None, yes=False, session=requests, ask=input):
    """A picture for every still/motion scene that has none. Returns (made, failed)."""
    s = settings()
    model = model or s["model"]
    todo = image_todo(video, only, force)
    if not todo:
        say("images: every still and motion scene already has a picture")
        return [], []
    each = float(s["price"].get(model, 0.04))
    cost = each * len(todo)
    say(f"images: {len(todo)} pictures with {model}, about ${cost:.2f}")
    if cost > float(s["max_usd"]) and not yes:
        ans = ask(f"That is more than the ${s['max_usd']:.2f} limit in config.yaml (fal: max_usd). Go on? [y/N] ")
        if ans.strip().lower() not in ("y", "yes", "д", "да"):
            raise SystemExit("stopped; nothing was spent")
    made, failed = [], []
    for i, sc in enumerate(todo, 1):
        prompt = full_prompt(sc, s)
        try:
            res = call(model, image_payload(model, prompt, s, _seed(sc["id"], prompt)), session=session, poll=1.0)
            imgs = res.get("images") or ([res["image"]] if res.get("image") else [])
            if not imgs:
                raise FalError(f"no picture in the answer: {str(res)[:200]}")
            if any(res.get("has_nsfw_concepts") or []):
                raise FalError("the safety filter blanked this picture; change the prompt")
            dest = video.assets("images") / f"{sc['id']}.png"
            if force:
                for old in video.assets("images").glob(f"{sc['id']}.*"):
                    old.replace(video.assets("_old") / f"{old.stem}.{time.strftime('%Y%m%d-%H%M%S')}{old.suffix}")
            _download(imgs[0]["url"], dest, session)
            _normalize(dest)
            _log(video, "images", each, model=model, scene=sc["id"])
            made.append(sc["id"])
            say(f"  {i}/{len(todo)} {sc['id']}")
        except FalError as e:
            if "key" in str(e).lower() or "balance" in str(e).lower():
                raise SystemExit(str(e))
            failed.append((sc["id"], str(e)))
            warn(f"  {sc['id']}: {e}")
        except requests.RequestException as e:
            failed.append((sc["id"], str(e)))
            warn(f"  {sc['id']}: network problem: {e}")
    say(f"images: {len(made)} made (${each * len(made):.2f}), {len(failed)} failed"
        + (". Run the same command again to retry them." if failed else ""))
    return made, failed


def _normalize(path):
    """Some models answer with other sizes; keep a PNG at least 1920 wide so camera moves stay sharp."""
    img = Image.open(path)
    if img.width < 1920:
        r = 1920 / img.width
        img = img.convert("RGB").resize((1920, int(round(img.height * r))), Image.LANCZOS)
        img.save(path)


def data_uri(path, max_side=1536):
    img = Image.open(path).convert("RGB")
    if max(img.size) > max_side:
        r = max_side / max(img.size)
        img = img.resize((int(img.width * r), int(img.height * r)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def video_payload(model, prompt, image, s):
    p = {"prompt": prompt, "image_url": image}
    if "minimax" in model or "hailuo" in model:
        p.update(duration=float(s["video_seconds"]), resolution=s["video_resolution"])
        if "h3" in model:
            p["prompt_expansion_mode"] = "balanced"
        else:
            p["prompt_optimizer"] = True
    elif "kling" in model:
        p.update(duration=str(int(s["video_seconds"])))
    else:
        p.update(duration=s["video_seconds"])
    return p


def animate(video, only=None, force=False, model=None, yes=False, session=requests, ask=input):
    """Image-to-video for motion scenes that have a picture and no clip. Returns (made, failed)."""
    s = settings()
    model = model or s["video_model"]
    shot = read_json(video.shotlist)
    if not shot:
        raise SystemExit("No shot list yet.")
    want = {x.upper() for x in only} if only else None
    todo, no_pic = [], []
    for sc in shot["scenes"]:
        if sc["type"] != "motion" or (want and sc["id"].upper() not in want):
            continue
        if not force and _has(video.assets("clips"), sc["id"], CLIP_EXT):
            continue
        pic = next((f for f in video.assets("images").glob(f"{sc['id']}.*") if f.suffix.lower() in IMAGE_EXT), None)
        (todo if pic else no_pic).append((sc, pic))
    if no_pic:
        warn(f"{len(no_pic)} motion scenes have no picture yet (run vp images {video.slug} first): "
             + ", ".join(sc["id"] for sc, _ in no_pic[:8]))
    if not todo:
        say("animate: nothing to do")
        return [], []
    limit = int(s["max_clips"])
    if len(todo) > limit and not want:
        warn(f"{len(todo)} motion scenes, but config.yaml allows {limit} clips per run (fal: max_clips); "
             f"making the first {limit}. The others show their picture with a camera move.")
        todo = todo[:limit]
    each = float(s["video_price_per_second"]) * float(s["video_seconds"])
    cost = each * len(todo)
    say(f"animate: {len(todo)} clips of {s['video_seconds']}s with {model}, about ${cost:.2f}")
    if cost > float(s["video_max_usd"]) and not yes:
        ans = ask(f"That is more than the ${s['video_max_usd']:.2f} limit (fal: video_max_usd). Go on? [y/N] ")
        if ans.strip().lower() not in ("y", "yes", "д", "да"):
            raise SystemExit("stopped; nothing was spent")
    made, failed = [], []
    for i, (sc, pic) in enumerate(todo, 1):
        prompt = (sc.get("kling_prompt") or "slow gentle camera push in, subtle natural movement").strip()
        prompt += ", realistic, steady, no text"
        try:
            res = call(model, video_payload(model, prompt, data_uri(pic), s), session=session, poll=4.0)
            vid = res.get("video") or {}
            if not vid.get("url"):
                raise FalError(f"no clip in the answer: {str(res)[:200]}")
            dest = video.assets("clips") / f"{sc['id']}.mp4"
            if force:
                for old in video.assets("clips").glob(f"{sc['id']}.*"):
                    old.replace(video.assets("_old") / f"{old.stem}.{time.strftime('%Y%m%d-%H%M%S')}{old.suffix}")
            _download(vid["url"], dest, session)
            _log(video, "animate", each, model=model, scene=sc["id"])
            made.append(sc["id"])
            say(f"  {i}/{len(todo)} {sc['id']}")
        except FalError as e:
            if "key" in str(e).lower() or "balance" in str(e).lower():
                raise SystemExit(str(e))
            failed.append((sc["id"], str(e)))
            warn(f"  {sc['id']}: {e}")
        except requests.RequestException as e:
            failed.append((sc["id"], str(e)))
            warn(f"  {sc['id']}: network problem: {e}")
    say(f"animate: {len(made)} clips made (${each * len(made):.2f}), {len(failed)} failed")
    return made, failed
