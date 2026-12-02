#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
viral_clips.py — find viral short clips by keyword, rank them by real view counts,
filter by length / quality / watermark, and download them clean.

Free stack only: YouTube search page (no API key), TikTok links, yt-dlp, ffmpeg.
No paid API, no card, no account needed.

Usage:
    python viral_clips.py find "funniest football moments" --min-views 1000000
    python viral_clips.py links links.txt --download
    python viral_clips.py check clip.mp4
"""

import argparse
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, asdict
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

YTDLP = os.environ.get("YTDLP_BIN", "yt-dlp")
FFMPEG = os.environ.get("FFMPEG_BIN", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE_BIN", "ffprobe")


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

CURL_CFFI_FIX = "python -m pip install -U curl_cffi"

MISSING_CURL_CFFI = ("yt-dlp needs the curl_cffi package for browser impersonation, "
                     "and it is not installed. Install it with:  " + CURL_CFFI_FIX)


def bot_fix():
    """Advice for a bot check; lead with curl_cffi when the fallback cannot run."""
    if not impersonation_available():
        return ("YouTube is blocking the request. The browser-impersonation fallback "
                "needs curl_cffi, which is not installed:  " + CURL_CFFI_FIX +
                "\n(if it still asks you to sign in, add --cookies-from-browser chrome)")
    return ("YouTube is asking for a sign-in (bot check). Re-run with "
            "--cookies-from-browser chrome  (or firefox / edge).")


def explain_error(msg):
    """Map a raw yt-dlp failure to the thing the user should actually do."""
    low = (msg or "").lower()
    if "impersonate target" in low or "curl_cffi" in low or "curl-cffi" in low:
        return MISSING_CURL_CFFI
    if "not a bot" in low or "sign in to confirm" in low:
        return bot_fix()
    if "ip address is blocked" in low:
        return ("This network is blocked by the site (VPN or data-centre IP). "
                "Turn the VPN off and try again.")
    if "confirm your age" in low:
        return ("Age-restricted video: yt-dlp needs a signed-in session. "
                "Add --cookies-from-browser chrome.")
    return " ".join((msg or "").split())[-220:]


def die(msg, code=1):
    print("ERROR: " + msg, file=sys.stderr)
    sys.exit(code)


def log(msg):
    print(msg, flush=True)


def have(binary):
    return shutil.which(binary) is not None


def run(cmd, timeout=180, capture=True):
    try:
        p = subprocess.run(cmd, capture_output=capture, text=True,
                           timeout=timeout, errors="replace")
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except FileNotFoundError:
        return 127, "", "not found: " + cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timeout after %ss" % timeout


def http_get(url, timeout=30, retries=2):
    last = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 + attempt * 2)
    raise RuntimeError("GET failed %s (%s)" % (url, last))


def extract_json_object(html, marker):
    """Pull the JSON object that follows `marker` in a page, brace-matched."""
    i = html.find(marker)
    if i < 0:
        return None
    j = html.find("{", i)
    if j < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for k in range(j, len(html)):
        ch = html[k]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[j:k + 1])
                except json.JSONDecodeError:
                    return None
    return None


def parse_count(text):
    """'8.8 million views' / '26K views' / '١٢ ألف مشاهدة' -> int."""
    if text is None:
        return 0
    if isinstance(text, (int, float)):
        return int(text)
    s = str(text)
    s = s.replace(",", "").replace("\u200f", "").replace("\u200e", "").replace("\xa0", " ")
    s = unicodedata.normalize("NFKC", s)
    s = s.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))

    m = re.search(r"([\d.]+)\s*([KMB])\b", s, re.I)
    if m:
        mult = {"K": 1e3, "M": 1e6, "B": 1e9}[m.group(2).upper()]
        return int(float(m.group(1)) * mult)

    words = {
        "thousand": 1e3, "million": 1e6, "billion": 1e9,
        "ألف": 1e3, "الف": 1e3, "مليون": 1e6, "مليار": 1e9,
    }
    m = re.search(r"([\d.]+)\s*(thousand|million|billion|ألف|الف|مليون|مليار)", s, re.I)
    if m:
        return int(float(m.group(1)) * words[m.group(2)])

    m = re.search(r"(\d+)", s)
    return int(m.group(1)) if m else 0


def human(n):
    n = int(n or 0)
    if n >= 1_000_000_000:
        return "%.1fB" % (n / 1e9)
    if n >= 1_000_000:
        return "%.1fM" % (n / 1e6)
    if n >= 1_000:
        return "%.1fK" % (n / 1e3)
    return str(n)


def mmss(sec):
    if not sec:
        return "?"
    sec = int(sec)
    return "%d:%02d" % (sec // 60, sec % 60)


# --------------------------------------------------------------------------
# discovery
# --------------------------------------------------------------------------

@dataclass
class Candidate:
    id: str
    url: str
    platform: str
    title: str = ""
    rough_views: int = 0
    source: str = ""
    # filled after metadata
    views: int = 0
    likes: int = 0
    comments: int = 0
    duration: float = 0
    height: int = 0
    width: int = 0
    has_audio: bool = True
    channel: str = ""
    upload_date: str = ""
    like_ratio: float = 0.0
    score: float = 0.0
    file: str = ""
    size_mb: float = 0.0
    logo_flags: str = ""
    status: str = "candidate"
    note: str = ""
    err: str = ""


def yt_search_url(query, sp=None, hl="en", gl="US"):
    url = "https://www.youtube.com/results?search_query=%s&hl=%s&gl=%s" % (
        urllib.parse.quote_plus(query), hl, gl)
    if sp:
        url += "&sp=" + sp
    return url


def yt_hashtag_url(tag, hl="en", gl="US"):
    tag = tag.strip().lstrip("#")
    return "https://www.youtube.com/hashtag/%s/shorts?hl=%s&gl=%s" % (
        urllib.parse.quote(tag), hl, gl)


def parse_yt_page(html, source):
    """Return candidates from a YouTube results / hashtag page."""
    out = []
    data = extract_json_object(html, "ytInitialData")
    if not data:
        return out

    shorts, videos = [], []

    def walk(node):
        if isinstance(node, dict):
            if "shortsLockupViewModel" in node:
                shorts.append(node["shortsLockupViewModel"])
            if "videoRenderer" in node:
                videos.append(node["videoRenderer"])
            if "reelItemRenderer" in node:
                videos.append(node["reelItemRenderer"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)

    for s in shorts:
        vid = (s.get("entityId") or "").replace("shorts-shelf-item-", "")
        if not vid:
            continue
        acc = s.get("accessibilityText") or ""
        title = acc.split(",")[0].strip()
        out.append(Candidate(id=vid, url="https://www.youtube.com/shorts/" + vid,
                             platform="youtube", title=title,
                             rough_views=parse_count(acc), source=source))

    for v in videos:
        vid = v.get("videoId")
        if not vid:
            continue
        title = ""
        try:
            title = v["title"]["runs"][0]["text"]
        except (KeyError, IndexError, TypeError):
            title = v.get("headline", {}).get("simpleText", "") or ""
        views = parse_count((v.get("viewCountText") or {}).get("simpleText", ""))
        out.append(Candidate(id=vid, url="https://www.youtube.com/watch?v=" + vid,
                             platform="youtube", title=title, rough_views=views,
                             source=source))
    return out


def discover_youtube(keyword, hashtag=None, per_page_limit=60, sleep=1.5):
    """Search YouTube for shorts matching a keyword. Free: plain HTML, no API key."""
    queries = [
        (yt_search_url(keyword, sp="EgIYAQ%3D%3D"), "search:short"),
        (yt_search_url(keyword + " shorts"), "search:plain"),
    ]
    if hashtag:
        queries.append((yt_hashtag_url(hashtag), "hashtag"))
    else:
        tag = re.sub(r"[^0-9A-Za-z\u0600-\u06FF]+", "", keyword)
        if tag:
            queries.append((yt_hashtag_url(tag), "hashtag"))

    found = {}
    for url, label in queries:
        try:
            html = http_get(url)
        except RuntimeError as e:
            log("  ! %s failed: %s" % (label, e))
            continue
        got = parse_yt_page(html, label)
        new = 0
        for c in got:
            if c.id not in found:
                found[c.id] = c
                new += 1
        log("  %-14s %3d results (%d new)" % (label, len(got), new))
        time.sleep(sleep)

    items = list(found.values())
    items.sort(key=lambda c: c.rough_views, reverse=True)
    return items[:per_page_limit]


def discover_dailymotion(keyword, limit=120, sleep=1.0):
    """Search Dailymotion through its free public API. No key, no card, no account.

    This source never bot-walls the way YouTube does from server IPs, so it is the
    fallback when YouTube refuses to hand over a stream.
    """
    found = {}
    for page in (1, 2, 3, 4):
        url = ("https://api.dailymotion.com/videos?search=%s"
               "&fields=id,title,duration,views_total,url,owner&limit=100&page=%d&sort=visited"
               % (urllib.parse.quote_plus(keyword), page))
        try:
            raw = http_get(url)
            d = json.loads(raw)
        except (RuntimeError, json.JSONDecodeError) as e:
            log("  ! dailymotion page %d failed: %s" % (page, e))
            break
        got = d.get("list") or []
        new = 0
        for v in got:
            vid = v.get("id")
            if not vid or vid in found:
                continue
            owner = v.get("owner")
            if not isinstance(owner, dict):
                owner = {}
            found[vid] = Candidate(
                id=vid,
                url="https://www.dailymotion.com/video/" + vid,
                platform="dailymotion",
                title=v.get("title") or "",
                rough_views=int(v.get("views_total") or 0),
                duration=float(v.get("duration") or 0),
                channel=owner.get("screenname") or "",
                source="dailymotion",
            )
            new += 1
        log("  %-14s %3d results (%d new)" % ("dailymotion:p%d" % page, len(got), new))
        if len(found) >= limit * 2 or not got:
            break
        time.sleep(sleep)
    items = list(found.values())
    items.sort(key=lambda c: c.rough_views, reverse=True)
    return items[:limit]


def normalize_channel(target):
    """Turn '@handle', a channel URL, or a UC... id into a channel base URL."""
    t = (target or "").strip()
    if not t:
        return ""
    if t.startswith("http://") or t.startswith("https://"):
        t = re.sub(r"/(shorts|videos|featured|streams|playlists)/?$", "", t.rstrip("/"))
        return t
    if t.startswith("@"):
        return "https://www.youtube.com/" + t
    if re.fullmatch(r"UC[0-9A-Za-z_-]{22}", t):
        return "https://www.youtube.com/channel/" + t
    return "https://www.youtube.com/@" + t


BOT_WALL = ("sign in to confirm you" , "confirm you\u2019re not a bot", "not a bot")


def enumerate_channel(base_url, tab, max_entries=300, cookies=None,
                      impersonate=None, sleep=1.0):
    """List a channel tab with yt-dlp's flat playlist mode (no API key, no scraping)."""
    url = base_url + "/" + tab
    cmd = ytdlp_base(cookies, impersonate) + [
        "--flat-playlist", "-J", "--playlist-end", str(max_entries), url]
    rc, out, err = run(cmd, timeout=240)
    if (rc != 0 or not out.strip()) and not impersonate and impersonation_available():
        cmd = ytdlp_base(cookies, "chrome") + [
            "--flat-playlist", "-J", "--playlist-end", str(max_entries), url]
        rc, out, err = run(cmd, timeout=240)
    if rc != 0 or not out.strip():
        raw = " ".join((err or "").split())[-300:]
        low = raw.lower()
        if "impersonate target" in low or "curl_cffi" in low:
            return None, ("dependency", explain_error(raw))
        if "not a bot" in low or "sign in to confirm" in low:
            return None, ("botwall", explain_error(raw))
        if "confirm your age" in low:
            return None, ("agewall", explain_error(raw))
        if "does not have a" in low or "no shorts" in low:
            return None, ("empty", raw)
        return None, ("error", explain_error(raw))
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        return None, ("error", "yt-dlp returned unreadable data")
    entries = d.get("entries") or []
    out_c = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        vid = e.get("id")
        if not vid:
            continue
        views = e.get("view_count")
        out_c.append(Candidate(
            id=vid,
            url="https://www.youtube.com/shorts/" + vid if tab == "shorts"
                else "https://www.youtube.com/watch?v=" + vid,
            platform="youtube",
            title=e.get("title") or "",
            rough_views=int(views or 0),
            duration=float(e.get("duration") or 0),
            channel=d.get("channel") or d.get("uploader") or d.get("title") or "",
            source="channel:" + tab,
        ))
    time.sleep(sleep)
    return out_c, None


def tiktok_oembed(url):
    """Free metadata for a TikTok link (title/author/thumbnail only)."""
    try:
        raw = http_get("https://www.tiktok.com/oembed?url=" + urllib.parse.quote(url, safe=""))
        d = json.loads(raw)
        return {
            "title": d.get("title", ""),
            "channel": d.get("author_name", ""),
        }
    except Exception:  # noqa: BLE001
        return {}


# --------------------------------------------------------------------------
# metadata
# --------------------------------------------------------------------------

_IMPERSONATE_OK = None


def impersonation_available():
    """True when yt-dlp can impersonate a browser (needs curl_cffi installed)."""
    global _IMPERSONATE_OK
    if _IMPERSONATE_OK is None:
        rc, out, err = run([YTDLP, "--list-impersonate-targets"], timeout=60)
        # yt-dlp prints a row per target and marks unusable ones "(unavailable)",
        # so a plain substring search would claim impersonation works when
        # curl_cffi is missing. Only count rows that actually end in curl_cffi.
        _IMPERSONATE_OK = any(
            line.rstrip().endswith("curl_cffi")
            for line in (out + err).splitlines()
        )
    return _IMPERSONATE_OK


def ytdlp_base(cookies=None, impersonate=None):
    cmd = [YTDLP, "--no-warnings", "--no-playlist", "--ignore-config"]
    if cookies:
        cmd += ["--cookies-from-browser", cookies]
    if impersonate:
        cmd += ["--impersonate", impersonate]
    return cmd


def fetch_metadata(url, cookies=None, impersonate=None, timeout=90):
    cmd = ytdlp_base(cookies, impersonate) + ["-J", "--skip-download", url]
    rc, out, err = run(cmd, timeout=timeout)
    if (rc != 0 or not out.strip()) and not impersonate and impersonation_available():
        cmd = ytdlp_base(cookies, "chrome") + ["-J", "--skip-download", url]
        rc, out, err = run(cmd, timeout=timeout)
    if rc != 0 or not out.strip():
        return None, explain_error(err or "yt-dlp failed")
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        return None, "bad json from yt-dlp"
    if d is None:
        return None, "yt-dlp returned no info"
    formats = d.get("formats") or []
    heights = [f.get("height") or 0 for f in formats]
    has_audio = any((f.get("acodec") not in (None, "none")) for f in formats)
    return {
        "id": d.get("id") or "",
        "title": d.get("title") or "",
        "duration": float(d.get("duration") or 0),
        "views": int(d.get("view_count") or 0),
        "likes": int(d.get("like_count") or 0),
        "comments": int(d.get("comment_count") or 0),
        "height": int(max(heights) if heights else (d.get("height") or 0)),
        "width": int(d.get("width") or 0),
        "has_audio": has_audio,
        "channel": d.get("uploader") or d.get("channel") or "",
        "upload_date": d.get("upload_date") or "",
        "extractor": d.get("extractor_key") or d.get("extractor") or "",
        "webpage_url": d.get("webpage_url") or url,
    }, None


# --------------------------------------------------------------------------
# ranking / filtering
# --------------------------------------------------------------------------

def apply_metadata(c, meta):
    c.views = meta["views"]
    c.likes = meta["likes"]
    c.comments = meta["comments"]
    c.duration = meta["duration"]
    c.height = meta["height"]
    c.width = meta["width"]
    c.has_audio = meta["has_audio"]
    c.channel = meta["channel"] or c.channel
    c.upload_date = meta["upload_date"]
    c.title = meta["title"] or c.title
    if c.views:
        c.like_ratio = c.likes / c.views if c.likes else 0.0


def passes(c, args):
    if c.views and c.views < args.min_views:
        return False, "views %s < %s" % (human(c.views), human(args.min_views))
    if c.duration and not (args.min_sec <= c.duration <= args.max_sec):
        return False, "duration %.1fs outside %s-%ss" % (c.duration, args.min_sec, args.max_sec)
    if args.min_height and c.height and c.height < args.min_height:
        return False, "height %dp < %dp" % (c.height, args.min_height)
    if not c.has_audio:
        return False, "no audio track"
    # only trust the like ratio when there are enough likes to mean anything.
    # compare with a tolerance so a clip sitting exactly on the limit passes
    if (args.min_like_ratio and c.likes >= 50
            and c.like_ratio + 1e-9 < args.min_like_ratio):
        return False, "like ratio %.2f%% < %.2f%%" % (c.like_ratio * 100, args.min_like_ratio * 100)
    return True, ""


def score_of(c, args):
    """Rank by real views. A small bonus for like-rate and freshness, never enough
    to outrank a big gap in views (views are the primary signal, as asked)."""
    base = math.log10(max(c.views, 1))
    like_bonus = min(max((c.like_ratio - 0.02) * 20, -0.15), 0.25)
    fresh_bonus = 0.0
    if args.prefer_fresh and c.upload_date and len(c.upload_date) == 8:
        try:
            import datetime
            d = datetime.date(int(c.upload_date[:4]), int(c.upload_date[4:6]), int(c.upload_date[6:]))
            age_days = (datetime.date.today() - d).days
            if age_days <= 30:
                fresh_bonus = 0.15
            elif age_days <= 90:
                fresh_bonus = 0.07
        except ValueError:
            pass
    return round(base + like_bonus + fresh_bonus, 3)


# --------------------------------------------------------------------------
# download + post checks
# --------------------------------------------------------------------------

def download(url, outdir, cookies=None, impersonate=None, timeout=600, max_height=1080):
    tmpl = str(Path(outdir) / "%(id)s.%(ext)s")
    fmt = ("bv*[height<=%d][ext=mp4]+ba[ext=m4a]/"
           "bv*[height<=%d]+ba/b[ext=mp4]/b" % (max_height, max_height))
    cmd = ytdlp_base(cookies, impersonate) + [
        "-f", fmt, "--merge-output-format", "mp4",
        "--retries", "3", "--fragment-retries", "3",
        "-o", tmpl, "--print", "after_move:filepath", url,
    ]
    rc, out, err = run(cmd, timeout=timeout)
    if rc != 0 and not impersonate and impersonation_available():
        cmd = ytdlp_base(cookies, "chrome") + [
            "-f", fmt, "--merge-output-format", "mp4",
            "--retries", "3", "--fragment-retries", "3",
            "-o", tmpl, "--print", "after_move:filepath", url,
        ]
        rc, out, err = run(cmd, timeout=timeout)
    if rc != 0:
        return None, explain_error(err or "download failed")
    lines = [l.strip() for l in (out or "").splitlines() if l.strip()]
    for line in reversed(lines):
        if Path(line).exists():
            return line, None
    return None, "yt-dlp did not report a file path"


def probe(path):
    cmd = [FFPROBE, "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", path]
    rc, out, err = run(cmd, timeout=60)
    if rc != 0:
        return None
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        return None
    streams = d.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v:
        return None
    fps = 0.0
    try:
        num, den = (v.get("avg_frame_rate") or "0/1").split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    except (ValueError, ZeroDivisionError):
        pass
    return {
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "duration": float((d.get("format") or {}).get("duration") or v.get("duration") or 0),
        "fps": round(fps, 2),
        "vcodec": v.get("codec_name"),
        "has_audio": a is not None,
        "bitrate": int((d.get("format") or {}).get("bit_rate") or 0),
        "size": int((d.get("format") or {}).get("size") or 0),
    }


def gray_frames(path, max_frames=10, width=320):
    """Sample grayscale frames as a numpy array (n, h, w). Needs numpy."""
    import numpy as np  # noqa: F401  (import here so the tool works without it)

    info = probe(path)
    if not info or not info["width"]:
        return None, None
    h = int(round(info["height"] * width / info["width"]))
    h = h + (h % 2)
    cmd = [FFMPEG, "-v", "error", "-i", path,
           "-vf", "scale=%d:%d,fps=2" % (width, h),
           "-frames:v", str(max_frames), "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=120)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None, None
    raw = p.stdout or b""
    fsize = width * h
    n = len(raw) // fsize
    if n == 0:
        return None, None
    arr = np.frombuffer(raw[:n * fsize], dtype=np.uint8).reshape(n, h, width)
    return arr.astype("float32"), info


def logo_check(path):
    """Heuristic watermark / persistent-logo detector.

    A burned-in logo is a region that barely changes over time while the rest of
    the frame does, and that region carries real edges. We measure both against
    the whole frame and flag regions that stand out.
    """
    try:
        import numpy as np
    except ImportError:
        return {"ok": None, "flags": [], "note": "numpy not installed - skipped"}

    frames, info = gray_frames(path)
    if frames is None or len(frames) < 3:
        return {"ok": None, "flags": [], "note": "not enough frames"}

    n, h, w = frames.shape
    temporal = frames.std(axis=0)                     # per-pixel change over time
    mean_img = frames.mean(axis=0)
    gy, gx = np.gradient(mean_img)
    edges = np.abs(gx) + np.abs(gy)

    g_t = float(temporal.mean()) + 1e-6
    g_e = float(edges.mean()) + 1e-6

    boxes = {
        "top-left":     (0, 0, int(w * 0.30), int(h * 0.14)),
        "top-right":    (int(w * 0.70), 0, w, int(h * 0.14)),
        "bottom-left":  (0, int(h * 0.86), int(w * 0.30), h),
        "bottom-right": (int(w * 0.70), int(h * 0.86), w, h),
        "bottom-center": (int(w * 0.25), int(h * 0.90), int(w * 0.75), h),
    }

    flags = []
    metrics = {}
    for name, (x0, y0, x1, y1) in boxes.items():
        if x1 <= x0 or y1 <= y0:
            continue
        rt = float(temporal[y0:y1, x0:x1].mean())
        re_ = float(edges[y0:y1, x0:x1].mean())
        t_ratio = rt / g_t
        e_ratio = re_ / g_e
        metrics[name] = {"temporal_ratio": round(t_ratio, 2),
                         "edge_ratio": round(e_ratio, 2)}
        # static AND detailed -> burned-in overlay
        # a burned-in logo: crisper than the frame (edges) and less busy over time
        if e_ratio > 1.30 and t_ratio < 1.05:
            flags.append(name)

    return {"ok": len(flags) == 0, "flags": flags, "metrics": metrics,
            "note": "" if not flags else "static detailed region(s): " + ", ".join(flags)}


# --------------------------------------------------------------------------
# reporting
# --------------------------------------------------------------------------

COLS = ["rank", "platform", "views", "likes", "like_ratio", "duration_s", "height",
        "title", "channel", "url", "file", "size_mb", "logo_flags", "status", "note"]


def write_reports(rows, outdir, keep_all=None):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    csv_path = outdir / "report.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        for i, r in enumerate(rows, 1):
            d = asdict(r) if not isinstance(r, dict) else dict(r)
            d["rank"] = i
            d["like_ratio"] = round(d.get("like_ratio", 0) * 100, 2)
            d["duration_s"] = round(d.get("duration", 0), 1)
            d["size_mb"] = round(d.get("size_mb", 0), 2)
            w.writerow(d)
    json_path = outdir / "report.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump([asdict(r) if not isinstance(r, dict) else r for r in rows],
                  f, ensure_ascii=False, indent=2)
    return csv_path, json_path


def print_table(rows):
    if not rows:
        log("  (nothing passed the filters)")
        return
    log("")
    log("%-3s %-8s %-7s %-6s %-5s %-5s %-9s %s" %
        ("#", "views", "likes", "like%", "sec", "px", "status", "title"))
    log("-" * 100)
    for i, r in enumerate(rows, 1):
        log("%-3d %-8s %-7s %-6.1f %-5s %-5s %-9s %s" % (
            i, human(r.views), human(r.likes), r.like_ratio * 100,
            int(r.duration) if r.duration else "?", r.height or "?",
            r.status, (r.title or "")[:52]))
    log("-" * 100)


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def gather_metadata(cands, args, need):
    """Fetch exact view/like/duration for candidates, most-viewed first."""
    kept = []
    for i, c in enumerate(cands, 1):
        if len(kept) >= need:
            break
        log("  [%d/%d] %s" % (i, len(cands), c.url))
        meta, err = fetch_metadata(c.url, cookies=args.cookies_from_browser,
                                   impersonate=args.impersonate)
        if meta is None:
            c.err = err or ""
            if c.platform == "tiktok":
                om = tiktok_oembed(c.url)
                if om:
                    c.title = om.get("title") or c.title
                    c.channel = om.get("channel") or c.channel
            if c.rough_views and c.rough_views >= args.min_views:
                c.views = c.rough_views
                # the channel listing already carries views and sometimes duration,
                # so the cheap filters still apply when metadata is refused
                ok, why = passes(c, args)
                if not ok:
                    c.status = "filtered"
                    c.note = why + " (from the channel listing)"
                    log("        filtered: %s" % why)
                    time.sleep(args.sleep)
                    continue
                c.status = "approx"
                c.note = "no metadata (%s) - views from search page" % (err or "")[:80]
                kept.append(c)
                log("        approx only: %s" % (err or "")[:80])
            else:
                c.status = "skipped"
                c.note = (err or "")[:160]
                log("        skipped: %s" % c.note)
            time.sleep(args.sleep)
            continue
        apply_metadata(c, meta)
        ok, why = passes(c, args)
        if not ok:
            c.status = "filtered"
            c.note = why
            log("        filtered: %s" % why)
        else:
            c.score = score_of(c, args)
            c.status = "selected"
            kept.append(c)
        time.sleep(args.sleep)
    kept.sort(key=lambda x: x.score, reverse=True)
    return kept


def do_downloads(rows, args):
    outdir = Path(args.out)
    clips_dir = outdir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    rej_dir = outdir / "rejected"
    done = []
    for i, c in enumerate(rows, 1):
        if c.status not in ("selected",):
            log("  [%d/%d] skip (status=%s) %s" % (i, len(rows), c.status, c.url))
            continue
        log("  [%d/%d] downloading %s" % (i, len(rows), c.url))
        path, err = download(c.url, clips_dir, cookies=args.cookies_from_browser,
                             impersonate=args.impersonate, max_height=args.max_height)
        if not path:
            c.status = "download-failed"
            c.note = (err or "")[:160]
            log("        failed: %s" % c.note)
            time.sleep(args.sleep * 2)
            continue

        info = probe(path)
        if info:
            c.height = info["height"] or c.height
            c.width = info["width"] or c.width
            c.duration = info["duration"] or c.duration
            c.size_mb = info["size"] / 1e6
            if not info["has_audio"]:
                c.status = "rejected"
                c.note = "downloaded file has no audio"
        if c.status == "selected":
            lc = logo_check(path)
            c.logo_flags = ",".join(lc.get("flags") or [])
            if lc.get("flags"):
                if getattr(args, "allow_logo", False):
                    # keep it, but never hide that it carries a corner logo
                    c.status = "ok-logo"
                    c.note = "kept with logo: %s" % (lc.get("note") or c.logo_flags)
                else:
                    c.status = "rejected"
                    c.note = lc.get("note", "")
            else:
                c.status = "ok"

        if c.status == "rejected":
            rej_dir.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(path, rej_dir / Path(path).name)
                c.file = str(rej_dir / Path(path).name)
            except OSError:
                c.file = path
        else:
            c.file = path
            done.append(c)
        log("        -> %s (%.1f MB, %dp, %s)" % (c.status, c.size_mb, c.height,
                                                 c.logo_flags or "no logo"))
        time.sleep(args.sleep * 2)
    if not done and any(r.status == "rejected" for r in rows):
        log("  every downloaded clip was rejected by the watermark check; they are in %s" % rej_dir)
        log("  add --allow-logo to keep clips that carry a corner logo")
    return done


def cmd_find(args):
    if args.platform == "tiktok":
        log("TikTok keyword search is not available for free: TikTok signs its search API")
        log("and its web search page renders nothing server-side. Use the links mode instead:")
        log("  1) copy the links of the clips you like into a file (one per line)")
        log("  2) python viral_clips.py links mylinks.txt --download")
        return
    keyword = " ".join(args.keyword).strip()
    if not keyword:
        die("give me a keyword, e.g.  find \"funniest football moments\"")
    cands = []
    if args.source in ("youtube", "both"):
        log("Searching YouTube for: %s" % keyword)
        yt = discover_youtube(keyword, hashtag=args.hashtag,
                              per_page_limit=args.scan, sleep=args.sleep)
        log("  youtube: %d candidates" % len(yt))
        cands += yt
    if args.source in ("dailymotion", "both"):
        log("Searching Dailymotion for: %s" % keyword)
        dm = discover_dailymotion(keyword, limit=args.scan * 4, sleep=args.sleep)
        # the API ignores its own duration filters, so trim here before spending
        dm = [c for c in dm if args.min_sec <= c.duration <= args.max_sec
              and c.rough_views >= args.min_views]
        log("  dailymotion: %d candidates inside the duration/views window" % len(dm))
        cands += dm

    # merge, drop duplicates, most-viewed first
    seen, merged = set(), []
    for c in sorted(cands, key=lambda x: x.rough_views, reverse=True):
        if c.id in seen:
            continue
        seen.add(c.id)
        merged.append(c)
    cands = merged[:max(args.scan, 1)]
    log("  %d unique candidates, top by raw view count" % len(cands))
    if not cands:
        die("no results (the source layout may have changed, or the network is blocked)")
    log("Fetching exact metadata (this is the slow part)...")
    rows = gather_metadata(cands, args, need=args.limit)
    print_table(rows)
    if rows and all(r.status in ("approx", "skipped") for r in rows):
        errs = [r.err for r in rows if r.err]
        if errs:
            log("\n! exact view counts were blocked, so the numbers above are rough.")
            log("  " + errs[0])
    if args.download and rows:
        log("\nDownloading %d clip(s) to %s" % (len(rows), Path(args.out) / "clips"))
        rows = do_downloads(rows, args)
        print_table(rows)
    csv_path, json_path = write_reports(rows, args.out)
    log("\nreport: %s" % csv_path)
    log("report: %s" % json_path)
    if args.download:
        log("files:  %s" % (Path(args.out) / "clips"))


def cmd_channel(args):
    base = normalize_channel(args.channel)
    if not base:
        die("give me a channel, e.g.  channel @MrBeast  or  channel https://www.youtube.com/@MrBeast")
    log("Channel: %s" % base)

    tabs = ["shorts"] + (["videos"] if args.include_videos else [])
    cands = []
    reasons = []
    for tab in tabs:
        log("  reading the %s tab..." % tab)
        got, err = enumerate_channel(base, tab, max_entries=args.scan * 8,
                                     cookies=args.cookies_from_browser,
                                     impersonate=args.impersonate, sleep=args.sleep)
        if got is None:
            kind, msg = err
            reasons.append((kind, msg))
            if kind == "empty":
                log("  - no %s tab on this channel" % tab)
            else:
                log("  ! %s tab: %s" % (tab, msg))
            continue
        log("  %s tab: %d videos" % (tab, len(got)))
        cands += got

    if not cands:
        kinds = [k for k, _ in reasons]
        if "dependency" in kinds:
            die([m for k, m in reasons if k == "dependency"][0])
        if "botwall" in kinds or "agewall" in kinds:
            die([m for k, m in reasons if k in ("botwall", "agewall")][0])
        if reasons and all(k == "empty" for k in kinds):
            die("this channel has no Shorts tab. Try --include-videos to read its "
                "regular videos instead.")
        die("nothing to check: %s" % (reasons[0][1] if reasons else "no results"))

    # most-viewed first, then the usual metadata pass
    cands.sort(key=lambda c: c.rough_views, reverse=True)
    cands = cands[:args.scan]
    log("  checking %d candidates, most viewed first" % len(cands))
    rows = gather_metadata(cands, args, need=args.limit)
    print_table(rows)
    if args.download and rows:
        log("\nDownloading %d clip(s) to %s" % (len(rows), Path(args.out) / "clips"))
        rows = do_downloads(rows, args)
        print_table(rows)
    csv_path, json_path = write_reports(rows, args.out)
    log("\nreport: %s" % csv_path)
    log("report: %s" % json_path)


def cmd_links(args):
    path = Path(args.file)
    if not path.exists():
        die("file not found: %s" % path)
    urls = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        urls.append(line)
    if not urls:
        die("no links in %s" % path)
    cands = []
    for u in urls:
        plat = "tiktok" if "tiktok.com" in u else ("youtube" if "youtu" in u else "other")
        cands.append(Candidate(id=u, url=u, platform=plat, source="links"))
    log("Checking %d link(s)" % len(cands))
    rows = gather_metadata(cands, args, need=args.limit)
    print_table(rows)
    if args.download and rows:
        log("\nDownloading %d clip(s) to %s" % (len(rows), Path(args.out) / "clips"))
        rows = do_downloads(rows, args)
        print_table(rows)
    csv_path, json_path = write_reports(rows, args.out)
    log("\nreport: %s" % csv_path)
    log("report: %s" % json_path)


def cmd_check(args):
    path = Path(args.file)
    if not path.exists():
        die("file not found: %s" % path)
    info = probe(path)
    if not info:
        die("ffprobe could not read %s" % path)
    lc = logo_check(path)
    log("file      : %s" % path)
    log("size      : %.2f MB" % (info["size"] / 1e6))
    log("resolution: %dx%d  (%s, %.2f fps)" % (info["width"], info["height"],
                                               info["vcodec"], info["fps"]))
    log("duration  : %.1fs" % info["duration"])
    log("audio     : %s" % ("yes" if info["has_audio"] else "NO"))
    log("bitrate   : %d kbps" % (info["bitrate"] // 1000))
    if lc.get("ok") is None:
        log("watermark : unknown (%s)" % lc.get("note"))
    elif lc["ok"]:
        log("watermark : none detected")
    else:
        log("watermark : SUSPECT - %s" % lc["note"])
    for name, m in (lc.get("metrics") or {}).items():
        log("   %-14s static=%.2f  detail=%.2f" % (name, m["temporal_ratio"],
                                                   m["edge_ratio"]))


# --------------------------------------------------------------------------
# cli
# --------------------------------------------------------------------------

def add_common(p):
    p.add_argument("--min-views", type=int, default=1_000_000,
                   help="minimum view count (default 1,000,000)")
    p.add_argument("--min-sec", type=float, default=5, help="min duration in seconds (default 5)")
    p.add_argument("--max-sec", type=float, default=45, help="max duration in seconds (default 45)")
    p.add_argument("--min-like-ratio", type=float, default=0.01,
                   help="minimum likes/views, 0.01 = 1%% (default 0.01, 0 disables)")
    p.add_argument("--min-height", type=int, default=720,
                   help="minimum vertical resolution (default 720, 0 disables)")
    p.add_argument("--max-height", type=int, default=1080,
                   help="download resolution cap (default 1080)")
    p.add_argument("--limit", type=int, default=5, help="how many clips to keep (default 5)")
    p.add_argument("--scan", type=int, default=25, help="how many candidates to inspect (default 25)")
    p.add_argument("--sleep", type=float, default=1.2,
                   help="seconds between requests, keeps you polite (default 1.2)")
    p.add_argument("--download", action="store_true", help="download the clips too")
    p.add_argument("--out", default="./viral_out", help="output folder (default ./viral_out)")
    p.add_argument("--cookies-from-browser", default=None,
                   help="browser name if YouTube asks you to sign in (chrome, firefox, edge)")
    p.add_argument("--impersonate", default=None,
                   help="yt-dlp TLS impersonation target, e.g. chrome")
    p.add_argument("--allow-logo", action="store_true",
                   help="keep clips that carry a static corner logo instead of rejecting them "
                        "(they are marked ok-logo in the report)")
    p.add_argument("--prefer-fresh", action="store_true",
                   help="slightly boost clips uploaded in the last 30-90 days")


def main():
    ap = argparse.ArgumentParser(
        prog="viral_clips.py",
        description="Find viral short clips by keyword, rank by views, download clean.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("find", help="search YouTube for a keyword")
    f.add_argument("keyword", nargs="+")
    f.add_argument("--hashtag", default=None, help="extra hashtag page to scan, e.g. footballfails")
    f.add_argument("--platform", default="youtube", choices=["youtube", "tiktok"],
                   help="youtube (free keyword search) or tiktok (links only)")
    f.add_argument("--source", default="youtube", choices=["youtube", "dailymotion", "both"],
                   help="which keyword source to search (default youtube)")
    add_common(f)
    f.set_defaults(func=cmd_find)

    l = sub.add_parser("links", help="check/download clips from a file of links")
    l.add_argument("file")
    add_common(l)
    l.set_defaults(func=cmd_links)

    ch = sub.add_parser("channel", help="list a YouTube channel's Shorts and rank them by views")
    ch.add_argument("channel", help="@handle, channel URL, or UC... id")
    ch.add_argument("--include-videos", action="store_true",
                    help="also include the channel's regular videos, not only Shorts")
    add_common(ch)
    ch.set_defaults(func=cmd_channel)

    c = sub.add_parser("check", help="quality + watermark check on a local file")
    c.add_argument("file")
    c.set_defaults(func=cmd_check)

    args = ap.parse_args()

    for b in (YTDLP, FFMPEG, FFPROBE):
        if not have(b):
            die("%s is not installed or not on PATH" % b)

    if getattr(args, "impersonate", None) and not impersonation_available():
        die("--impersonate %s cannot work here: %s\n"
            "Either install it, or drop the --impersonate flag."
            % (args.impersonate, MISSING_CURL_CFFI))

    args.func(args)


if __name__ == "__main__":
    main()
