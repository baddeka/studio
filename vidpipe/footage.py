"""Real moving footage for footage scenes: free stock video from Pexels and Pixabay, direct downloads of
public-domain clips, and a to-do list of the clips and screenshots you grab yourself."""
import re
import time
from pathlib import Path

import requests

from .config import cfg, env
from .util import read_json, say, warn, write_json, write_text

PEXELS_URL = "https://api.pexels.com/v1/videos/search"
PIXABAY_URL = "https://pixabay.com/api/videos/"
DIRECT_EXT = (".mp4", ".mov", ".webm", ".m4v")
KEYS = {"pexels": "PEXELS_API_KEY", "pixabay": "PIXABAY_API_KEY"}
NO_KEY = ("commons",)  # open APIs


def settings():
    f = cfg().get("footage", {})
    return {"providers": f.get("providers", ["commons", "pixabay", "pexels"]), "min_seconds": float(f.get("min_seconds", 6)),
            "commons_photos": bool(f.get("commons_photos", True)),
            "max_width": int(f.get("max_width", 2560)), "min_width": int(f.get("min_width", 1280)),
            "per_query": int(f.get("per_query", 40))}


def ledger_path(video):
    return video.dir / "assets" / "footage.json"


def load_ledger(video):
    return read_json(ledger_path(video), {"scenes": {}})


def _has_file(video, sid):
    for folder, exts in ((video.assets("clips"), DIRECT_EXT + (".mkv",)),
                         (video.assets("images"), (".png", ".jpg", ".jpeg", ".webp"))):
        if any(f.suffix.lower() in exts for f in folder.glob(f"{sid}.*")):
            return True
    return False


def pexels_candidates(query, key, s, session=requests):
    r = session.get(PEXELS_URL, headers={"Authorization": key}, timeout=30,
                    params={"query": query, "orientation": "landscape", "size": "medium", "per_page": min(80, s["per_query"])})
    if r.status_code in (401, 403):
        raise PermissionError("Pexels refused the key. Check PEXELS_API_KEY in .env (vp setkey pexels <key>).")
    r.raise_for_status()
    out = []
    for v in r.json().get("videos", []):
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("link")
                 and (f.get("width") or 0) >= (f.get("height") or 1) and s["min_width"] <= (f.get("width") or 0) <= s["max_width"]]
        if not files:
            continue
        best = min(files, key=lambda f: abs((f.get("width") or 0) - 1920))
        user = v.get("user") or {}
        slug = re.sub(r"https?://[^/]+/video/", "", v.get("url", "")).replace("-", " ")
        out.append({"provider": "pexels", "id": str(v.get("id")), "duration": float(v.get("duration") or 0),
                    "width": best.get("width"), "height": best.get("height"), "link": best["link"],
                    "page": v.get("url", ""), "author": user.get("name", ""), "author_url": user.get("url", ""),
                    "words": " ".join([slug] + [str(t) for t in v.get("tags") or []])})
    return out


def pixabay_candidates(query, key, s, session=requests):
    r = session.get(PIXABAY_URL, timeout=30, params={"key": key, "q": query[:100], "per_page": max(3, min(200, s["per_query"])),
                                                     "video_type": "film", "safesearch": "true"})
    if r.status_code in (400, 401, 403) and "key" in r.text.lower():
        raise PermissionError("Pixabay refused the key. Check PIXABAY_API_KEY in .env (vp setkey pixabay <key>).")
    r.raise_for_status()
    out = []
    for h in r.json().get("hits", []):
        vids = h.get("videos") or {}
        sizes = [vids.get(k) for k in ("medium", "large", "small") if vids.get(k) and vids[k].get("url")]
        sizes = [x for x in sizes if s["min_width"] <= (x.get("width") or 0) <= s["max_width"]
                 and (x.get("width") or 0) >= (x.get("height") or 1)]
        if not sizes:
            continue
        best = min(sizes, key=lambda x: abs((x.get("width") or 0) - 1920))
        out.append({"provider": "pixabay", "id": str(h.get("id")), "duration": float(h.get("duration") or 0),
                    "width": best.get("width"), "height": best.get("height"), "link": best["url"],
                    "page": h.get("pageURL", ""), "author": h.get("user", ""), "author_url": "",
                    "words": str(h.get("tags") or "")})
    return out


COMMONS_API = "https://commons.wikimedia.org/w/api.php"
COMMONS_UA = {"User-Agent": "vidpipe/1.0 (video editing script; python-requests)"}
OK_LICENSE = re.compile(r"^(cc[ -]?by(-sa)?([ -]\d(\.\d)?)?|cc0|public domain|pd\b|pdm|no restrictions|attribution)", re.I)


def _plain(html):
    text = re.sub(r"<[^>]+>", " ", html or "")
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    return re.sub(r"\s+", " ", text).strip()


def commons_license(meta):
    """(license name, ok to use in a monetized video with credit)."""
    lic = _plain((meta.get("LicenseShortName") or {}).get("value", ""))
    usage = _plain((meta.get("UsageTerms") or {}).get("value", ""))
    name = lic or usage
    bad = re.search(r"\b(nc|nd|non-?commercial|no derivatives|fair use|all rights reserved)\b", f"{lic} {usage}", re.I)
    return name, bool(name) and not bad and bool(OK_LICENSE.match(name.strip()))


def commons_credit(author, lic):
    author = (author or "").strip()
    if len(author) > 40:
        author = author[:38].rstrip() + "..."
    lic = lic.replace("Public domain", "public domain")
    return f"{author} · {lic}" if author else f"Wikimedia Commons · {lic}"


def _commons_pages(params, session):
    base = {"action": "query", "format": "json", "formatversion": "2", "prop": "videoinfo",
            "viprop": "url|size|mime|extmetadata|derivatives", "viurlwidth": "1920"}
    r = session.get(COMMONS_API, params=dict(base, **params), headers=COMMONS_UA, timeout=30)
    r.raise_for_status()
    return (r.json().get("query") or {}).get("pages") or []


def _commons_candidate(page, s, want):
    info = (page.get("videoinfo") or [None])[0]
    if not info:
        return None
    meta = info.get("extmetadata") or {}
    lic, ok = commons_license(meta)
    if not ok:
        return None
    mime = info.get("mime", "")
    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
    title = page.get("title", "")
    author = _plain((meta.get("Artist") or {}).get("value", ""))
    words = " ".join([re.sub(r"^File:|\.[a-z0-9]+$", "", title, flags=re.I),
                      _plain((meta.get("ImageDescription") or {}).get("value", ""))[:300],
                      _plain((meta.get("Categories") or {}).get("value", "")).replace("|", " ")])
    base = {"provider": "commons", "id": title, "page": info.get("descriptionurl", ""), "author": author,
            "author_url": "", "words": words, "license": lic, "credit": commons_credit(author, lic)}
    if mime.startswith("video/") and want == "video":
        ders = [d for d in info.get("derivatives") or [] if "webm" in (d.get("type") or "") or
                (d.get("src") or "").endswith((".webm", ".mp4"))]
        ders = [d for d in ders if s["min_width"] * 0.55 <= int(d.get("width") or 0) <= 1920]
        if ders:
            best = max(ders, key=lambda d: int(d.get("width") or 0))
            link, bw, bh = best["src"], best.get("width"), best.get("height")
        elif w and s["min_width"] * 0.55 <= w <= 2560 and (info.get("url") or "").endswith((".webm", ".mp4", ".ogv")):
            link, bw, bh = info["url"], w, h
        else:
            return None
        if bw and bh and int(bw) < int(bh):
            return None
        return dict(base, kind="video", duration=float(info.get("duration") or 0), width=bw, height=bh, link=link)
    if mime.startswith("image/") and want == "image":
        if w < s["min_width"] or w < h * 1.05 or mime in ("image/svg+xml", "image/gif"):
            return None
        return dict(base, kind="image", duration=999.0, width=w, height=h,
                    link=info.get("thumburl") or info.get("url"))
    return None


def commons_candidates(query, key, s, session=requests, want="video"):
    """Wikimedia Commons files under a license that allows monetized use with credit (CC BY, CC BY-SA, CC0, PD)."""
    kind = "video" if want == "video" else "bitmap"
    pages = _commons_pages({"generator": "search", "gsrsearch": f"{query} filetype:{kind}", "gsrnamespace": "6",
                            "gsrlimit": str(min(40, s["per_query"]))}, session)
    pages.sort(key=lambda p: p.get("index", 0))
    out = [c for c in (_commons_candidate(p, s, want) for p in pages) if c]
    return out


def commons_photos(query, key, s, session=requests):
    return commons_candidates(query, key, s, session, want="image")


def commons_file(title, s, session=requests):
    """One named Commons file ("File:Old farm kitchen.jpg"), video or picture."""
    pages = _commons_pages({"titles": title}, session)
    for p in pages:
        for want in ("video", "image"):
            c = _commons_candidate(p, dict(s, min_width=0), want)
            if c:
                return c
        if p.get("missing"):
            raise ValueError(f"{title} is not on Wikimedia Commons")
        info = (p.get("videoinfo") or [{}])[0]
        lic, ok = commons_license(info.get("extmetadata") or {})
        if not ok:
            raise ValueError(f"{title}: its license ({lic or 'unknown'}) does not allow use in a monetized video")
    raise ValueError(f"{title}: no usable file")


SEARCHERS = {"pexels": pexels_candidates, "pixabay": pixabay_candidates, "commons": commons_candidates}


# Words that say little about what is in the picture; a clip is not chosen because it matches only these.
VAGUE = {"a", "an", "the", "of", "on", "in", "at", "and", "with", "to", "for", "close", "up", "closeup", "shot",
         "view", "night", "dark", "day", "aerial", "slow", "motion", "background", "footage", "video", "modern",
         "people", "man", "woman", "person", "screen", "red", "green", "white", "black", "blue", "fast", "big"}


def _stem(w):
    w = w.lower()
    for end in ("ing", "ers", "es", "ed", "er", "s"):
        if len(w) > len(end) + 3 and w.endswith(end):
            return w[: -len(end)]
    return w


def relevance(query, words):
    """How many of the query's telling words appear in a clip's tags (or Pexels page name)."""
    have = {_stem(w) for w in re.findall(r"[a-z]+", (words or "").lower())}
    want = [_stem(w) for w in re.findall(r"[a-z]+", query.lower()) if w not in VAGUE]
    return sum(1 for w in want if w in have), len(want)


def pick(cands, used, need, query=""):
    """The unused clip whose tags match the search best (at least one telling word), long enough for the
    scene if possible. None when nothing matches: a clip of an eagle is worse than a placeholder."""
    fresh = [c for c in cands if f"{c['provider']}:{c['id']}" not in used]
    if query:
        scored = []
        for i, c in enumerate(fresh):
            hit, n = relevance(query, c.get("words", ""))
            if "words" not in c or n == 0:
                hit = n = 1  # nothing to compare with: keep the site's own ranking
            if hit >= max(1, (n + 1) // 2):
                scored.append((hit, c["duration"] >= need, -i, c))
        if not scored:
            return None
        scored.sort(key=lambda x: x[:3], reverse=True)
        return scored[0][3]
    if not fresh:
        return None
    long_enough = [c for c in fresh if c["duration"] >= need]
    return long_enough[0] if long_enough else max(fresh, key=lambda c: c["duration"])


def download(url, dest, session=requests):
    tmp = Path(dest).with_suffix(".part")
    with session.get(url, stream=True, timeout=120, headers=COMMONS_UA) as r:
        r.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    tmp.replace(dest)
    return dest


def scene_need(sc, timing):
    t = timing.get(sc["id"])
    return max(settings()["min_seconds"], (t["end"] - t["start"]) + 0.5) if t else settings()["min_seconds"]


def fetch(video, only=None, force=False, session=requests, dry=False):
    """Download stock clips for footage scenes that have a search and no file yet. Returns a summary dict."""
    shot = read_json(video.shotlist)
    if not shot:
        raise SystemExit("No shot list yet.")
    s = settings()
    keys = {p: env(KEYS[p]) for p in s["providers"] if p in KEYS}
    active = [p for p in s["providers"] if keys.get(p) or p in NO_KEY]
    timing = {x["id"]: x for x in read_json(video.timing, {}).get("scenes", [])}
    ledger = load_ledger(video)
    used = {f"{e['provider']}:{e['id']}" for e in ledger["scenes"].values() if e.get("provider") in SEARCHERS}
    got, failed, skipped, direct = [], [], [], []
    scenes = [sc for sc in shot["scenes"] if sc["type"] == "footage"]
    if only:
        want = {x.upper() for x in only}
        scenes = [sc for sc in scenes if sc["id"].upper() in want]
    for sc in scenes:
        sid = sc["id"]
        if _has_file(video, sid) and not force:
            skipped.append(sid)
            continue
        url = sc.get("source_url", "")
        if url and urlpath_ext(url) in DIRECT_EXT:
            if dry:
                direct.append(sid)
                continue
            try:
                download(url, video.assets("clips") / f"{sid}{urlpath_ext(url)}", session)
                ledger["scenes"][sid] = {"provider": "direct", "id": url, "page": url, "author": sc.get("credit", ""),
                                         "query": "", "when": time.strftime("%Y-%m-%d")}
                direct.append(sid)
            except Exception as e:  # noqa: BLE001 - report and go on with the next scene
                failed.append((sid, f"download failed: {e}"))
            continue
        if sc.get("commons"):
            try:
                choice = commons_file(sc["commons"], s, session)
            except Exception as e:  # noqa: BLE001
                failed.append((sid, f"commons: {e}"))
                continue
            choice["query"] = sc["commons"]
            if dry:
                got.append((sid, choice))
                continue
            if _save_choice(video, sid, choice, ledger, failed, force, session):
                got.append((sid, choice))
            continue
        query = (sc.get("search") or "").strip()
        if not query:
            continue
        if not active:
            failed.append((sid, "no stock key"))
            continue
        need = scene_need(sc, timing)
        choice, err = None, ""
        for prov in active:
            for q in [query] + _fallbacks(query):
                try:
                    choice = pick(SEARCHERS[prov](q, keys[prov], s, session), used, need, q)
                except PermissionError as e:
                    err = str(e)
                    break
                except Exception as e:  # noqa: BLE001
                    err = f"{prov}: {e}"
                    break
                if choice:
                    choice["query"] = q
                    break
            if choice:
                break
        if not choice and "commons" in active and s["commons_photos"]:
            for q in [query] + _fallbacks(query):
                try:
                    choice = pick(commons_photos(q, None, s, session), used, 0, q)
                except Exception as e:  # noqa: BLE001
                    err = err or f"commons: {e}"
                    break
                if choice:
                    choice["query"] = q
                    break
        if not choice:
            if not any(p in active for p in KEYS):
                failed.append((sid, "no stock key"))
            else:
                failed.append((sid, err or f"nothing found for \"{query}\""))
            continue
        if dry:
            got.append((sid, choice))
            used.add(f"{choice['provider']}:{choice['id']}")
            continue
        if _save_choice(video, sid, choice, ledger, failed, force, session):
            used.add(f"{choice['provider']}:{choice['id']}")
            got.append((sid, choice))
    if not dry:
        write_json(ledger_path(video), ledger)
        write_todo(video)
    return {"got": got, "failed": failed, "skipped": skipped, "direct": direct, "active": active}


def _save_choice(video, sid, choice, ledger, failed, force, session):
    if choice.get("kind") == "image":
        ext = urlpath_ext(choice["link"]) if urlpath_ext(choice["link"]) in (".jpg", ".jpeg", ".png", ".webp") else ".jpg"
        dest = video.assets("images") / f"{sid}{ext}"
    else:
        ext = urlpath_ext(choice["link"]) if urlpath_ext(choice["link"]) in DIRECT_EXT + (".ogv",) else ".mp4"
        dest = video.assets("clips") / f"{sid}{ext}"
    if force:
        for folder in (video.assets("clips"), video.assets("images")):
            for old in folder.glob(f"{sid}.*"):
                old.replace(video.assets("_old") / f"{old.stem}.{time.strftime('%Y%m%d-%H%M%S')}{old.suffix}")
    try:
        download(choice["link"], dest, session)
    except Exception as e:  # noqa: BLE001
        failed.append((sid, f"download failed: {e}"))
        return False
    entry = {k: choice.get(k, "") for k in ("provider", "id", "page", "author", "author_url", "duration", "query",
                                            "license", "credit", "kind")}
    entry["when"] = time.strftime("%Y-%m-%d")
    ledger["scenes"][sid] = entry
    return True


def urlpath_ext(url):
    return Path(re.sub(r"[?#].*$", "", url)).suffix.lower()


def _fallbacks(query):
    """Shorter versions of a search that found nothing: drop words from the end, keep at least two."""
    words = query.split()
    return [" ".join(words[:n]) for n in range(len(words) - 1, 1, -1)][:2]


def credits(video, used_ids=None):
    """Description lines for the stock footage a video uses, grouped by site."""
    ledger = load_ledger(video)
    by = {}
    for sid, e in sorted(ledger["scenes"].items()):
        if used_ids is not None and sid.upper() not in used_ids:
            continue
        if e.get("provider") in ("pexels", "pixabay") and e.get("author"):
            by.setdefault(e["provider"], [])
            if e["author"] not in by[e["provider"]]:
                by[e["provider"]].append(e["author"])
    lines = []
    if by.get("pexels"):
        lines.append("Stock footage from Pexels by " + ", ".join(by["pexels"]))
    if by.get("pixabay"):
        lines.append("Stock footage from Pixabay by " + ", ".join(by["pixabay"]))
    commons = [e for sid, e in sorted(ledger["scenes"].items()) if e.get("provider") == "commons"
               and (used_ids is None or sid.upper() in used_ids)]
    seen = set()
    for e in commons:
        if e["id"] in seen:
            continue
        seen.add(e["id"])
        name = re.sub(r"^File:", "", e["id"])
        lines.append(f"\"{name}\" by {e.get('author') or 'unknown'}, {e.get('license', '')}, Wikimedia Commons: {e.get('page', '')}")
    return lines


def scene_credits(video):
    """The on-screen credits of the footage scenes (for example "Video: U.S. Department of Justice"), once each."""
    shot = read_json(video.shotlist, {})
    out = []
    for sc in shot.get("scenes", []):
        c = (sc.get("credit") or "").strip() if sc.get("type") == "footage" else ""
        if not c and sc.get("type") == "footage":
            e = load_ledger(video)["scenes"].get(sc["id"]) or {}
            c = "" if e.get("provider") == "commons" else e.get("credit", "")
        if c and c not in out:
            out.append(c)
    return out


def write_todo(video):
    """footage_todo.md: every footage scene that still needs a file, with what to grab and where."""
    shot = read_json(video.shotlist)
    timing = {x["id"]: x for x in read_json(video.timing, {}).get("scenes", [])}
    beats = {b["id"]: b["text"] for b in shot["beats"]}
    rows = []
    for sc in shot["scenes"]:
        if sc["type"] != "footage" or _has_file(video, sc["id"]):
            continue
        t = timing.get(sc["id"])
        when = f" (at {t['start'] / 60:.0f}:{t['start'] % 60:04.1f})" if t else ""
        rows.append(f"### {sc['id']}{when}")
        rows.append(f"Narration: {' '.join(beats[b] for b in sc['beats'])}")
        if sc.get("visual"):
            rows.append(f"Show: {sc['visual']}")
        if sc.get("source"):
            rows.append(f"Grab: {sc['source']}" + (f", from {sc['source_at']}" if sc.get("source_at") else ""))
        if sc.get("source_url"):
            rows.append(f"Link: {sc['source_url']}")
        if sc.get("search") and not sc.get("source"):
            rows.append(f"Stock search: \"{sc['search']}\" (vp footage {video.slug} downloads it once a key is set)")
        if sc.get("credit"):
            rows.append(f"Credit shown on screen: {sc['credit']}")
        rows.append("")
    head = [f"# Footage to get: {video.slug}", ""]
    if rows:
        head += ["Drop each file on its scene in the scene board (vp board), or save it as the scene id in "
                 "assets/clips (S3-07.mp4) or assets/images (S3-07.png). A screen recording or a screenshot both "
                 "work. Windows: Win+Alt+R records the window you are in (Xbox Game Bar), Win+Shift+S takes a "
                 "screenshot.", ""]
    else:
        head += ["Nothing left: every footage scene has a file.", ""]
    write_text(video.dir / "footage_todo.md", "\n".join(head + rows))
    return len([r for r in rows if r.startswith("### ")])


def report(video, res):
    for sid, c in res["got"]:
        say(f"  {sid}: {c['provider']} #{c['id']} {c['duration']:.0f}s by {c['author'] or 'unknown'} (\"{c['query']}\")")
    for sid in res["direct"]:
        say(f"  {sid}: downloaded from its source_url")
    for sid, why in res["failed"]:
        if why != "no stock key":
            warn(f"  {sid}: {why}")
    nokey = [sid for sid, why in res["failed"] if why == "no stock key"]
    if nokey:
        warn(f"{len(nokey)} scenes found nothing on Wikimedia Commons and no stock key is set. Get a free key at "
             f"pixabay.com/api/docs and run: vp setkey pixabay <key>")
    left = write_todo(video)
    say(f"footage: {len(res['got']) + len(res['direct'])} downloaded, {len(res['skipped'])} already had a file, "
        f"{left} still to get -> footage_todo.md")
