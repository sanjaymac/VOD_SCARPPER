# Optional secrets: a proxy for hosts that refuse datacenter IPs (Rumble sits
# behind Cloudflare, so Streamlit Cloud gets a 403 without one).
import os as _os

try:
    import streamlit as _st

    for _key in ("RUMBLE_PROXY", "HTTPS_PROXY", "TIKTOK_PROXY",
                 "TIKTOK_SIGNER_URL"):
        try:
            _value = _st.secrets.get(_key)
        except Exception:
            _value = None
        if _value and not _os.environ.get(_key):
            _os.environ[_key] = str(_value)
except Exception:
    pass

# GitHub's web uploader cannot create folders; when only the root files were
# uploaded, unpack bundle.zip (platform adapters + copy_ui) next to this file.
# The stamp check means a *new* bundle also replaces an older unpacked tree,
# which would otherwise be used forever because the folder already exists.
import zipfile as _zipfile
from pathlib import Path as _Path

_here = _Path(__file__).resolve().parent
_bundle = _here / "bundle.zip"
_stamp_file = _here / "platforms" / "_build.txt"
_stamp_want = None
if _bundle.exists():
    try:
        with _zipfile.ZipFile(_bundle) as _z:
            _stamp_want = _z.read("platforms/_build.txt").decode("utf-8").strip()
    except Exception:
        _stamp_want = None
_stamp_have = None
if _stamp_file.exists():
    try:
        _stamp_have = _stamp_file.read_text(encoding="utf-8").strip()
    except Exception:
        _stamp_have = None
if _bundle.exists() and (not (_here / "platforms").exists()
                         or (_stamp_want and _stamp_want != _stamp_have)):
    try:
        with _zipfile.ZipFile(_bundle) as _z:
            _z.extractall(_here)
    except Exception:
        pass

import asyncio
import base64
import concurrent.futures
import http.server
import io
import json
import re
import threading
import time
from urllib.parse import (parse_qs, parse_qsl, quote, urlencode, urljoin,
                          urlparse, urlsplit, urlunsplit)

import pandas as pd
import requests
import streamlit as st
from PIL import Image, ImageOps

from platforms import PLATFORMS
from platforms.base import Filters
from platforms.vimeo import PUBLIC_TOKEN as VIMEO_PUBLIC_TOKEN

import copy_ui

st.set_page_config(page_title="Multi-Platform Video Search", page_icon="🌐", layout="wide")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
REFERERS = {
    "bilibili": "https://www.bilibili.com/",
    "bilibili_tv": "https://www.bilibili.tv/",
    "vk": "https://vk.com/",
    "okru": "https://ok.ru/",
    "rumble": "https://rumble.com/",
    "lykstage": "https://lykstage.com/",
    "dailymotion": "https://www.dailymotion.com/",
    "febspot": "https://www.febspot.com/",
    "odysee": "https://odysee.com/",
    "vimeo": "https://vimeo.com/",
    "archive": "https://archive.org/",
    "tiktok": "https://www.tiktok.com/",
}
PLATFORM_NAMES = {
    "dailymotion": "Dailymotion",
    "bilibili": "Bilibili",
    "bilibili_tv": "Bilibili TV",
    "odysee": "Odysee",
    "vk": "VK Video",
    "okru": "OK.ru",
    "rumble": "Rumble",
    "febspot": "Febspot",
    "peertube": "PeerTube",
    "archive": "Internet Archive",
    "vimeo": "Vimeo",
    "lykstage": "Lykstage",
    "tiktok": "TikTok",
}
PLATFORM_COLORS = {
    "dailymotion": "#0d0d0d",
    "bilibili": "#fb7299",
    "bilibili_tv": "#00aeec",
    "odysee": "#ef4444",
    "vk": "#0077ff",
    "okru": "#ee8208",
    "rumble": "#85c742",
    "febspot": "#22c55e",
    "peertube": "#f1680d",
    "archive": "#4b5563",
    "vimeo": "#1ab7ea",
    "lykstage": "#7c3aed",
    "tiktok": "#fe2c55",
}
CARDS_PER_PAGE = 8
PAGE_SIZES = (8, 12, 16, 20)
CARDS_KEY = "cards_per_page"

# Instagram-style lazy loading.  The grid renders only the first N cards; a
# 1px sentinel below the last row watches its own position in the app viewport
# and clicks the real "Load more" button once it scrolls into view.  The button
# stays on screen as a fallback for browsers that block parent-frame access.
AUTOLOAD_JS = """
<script>
(() => {
  const LABEL = __LABEL__;
  const app = window.parent;
  const state = app.__lazyScroll || (app.__lazyScroll = {last: 0});
  const mounted = Date.now();
  let visible = false;
  let since = 0;
  let armed = false;
  let fired = false;

  function findButton() {
    try {
      const buttons = app.document.querySelectorAll("button");
      for (const b of buttons) {
        const text = (b.innerText || b.textContent || "").trim();
        if (text.includes(LABEL) && !b.disabled) return b;
      }
    } catch (err) {}
    return null;
  }

  /* Arm on real user input only.  Streamlit re-applies the old scroll offset
     after every rerun and images shift the layout as they load; both fire
     "scroll" events, and counting those would reload forever while the reader
     is parked at the bottom.  Wheel / touch / paging keys cannot be faked by
     the app itself, so they are the honest signal. */
  function arm() { if (!fired) armed = true; }
  try {
    app.addEventListener("wheel", arm, { passive: true, capture: true });
    app.addEventListener("touchmove", arm, { passive: true, capture: true });
    app.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "PageDown" ||
          e.key === "End" || e.key === " " || e.key === "Spacebar") arm();
    }, true);
  } catch (err) {}

  let el = null;
  try { el = window.frameElement; } catch (err) {}
  try {
    if (el && app.IntersectionObserver) {
      const io = new app.IntersectionObserver((entries) => {
        for (const e of entries) {
          const on = e.isIntersecting && e.intersectionRect.height > 0;
          if (on && !visible) { visible = true; since = Date.now(); }
          if (!on) visible = false;
        }
      }, { rootMargin: "0px 0px 150px 0px" });
      io.observe(el);
    }
  } catch (err) {}

  setInterval(() => {
    if (!el || !el.isConnected || !visible || !armed) return;
    const now = Date.now();
    if (now - mounted < 800 || now - since < 350 ||
        now - state.last < 1500) return;
    const btn = findButton();
    if (!btn) return;
    armed = false;
    fired = true;
    state.last = now;
    btn.click();
  }, 300);
})();
</script>
"""
DEFAULTS = ["dailymotion", "bilibili", "bilibili_tv", "odysee", "vk", "okru",
            "rumble", "febspot", "peertube", "archive", "vimeo"]

DATE_WINDOWS = {
    "Any time": "any",
    "Last 24 hours": "24h",
    "Last 7 days": "7d",
    "Last 30 days": "30d",
    "Last year": "1y",
}
DURATIONS = {
    "Any": "any",
    "Under 4 minutes": "short",
    "4 – 20 minutes": "medium",
    "Over 20 minutes": "long",
}
SORTS = {
    "Relevance": "relevance",
    "Newest first": "newest",
    "Oldest first": "oldest",
    "Most viewed": "views",
    "Longest first": "longest",
    "Shortest first": "shortest",
}
RESULT_KEYS = ("q_platforms", "q_query", "play_key", "gallery_visible", "pick")


def current_filters() -> "Filters":
    return Filters(
        sort=SORTS.get(st.session_state.get("q_sort", "Relevance"), "relevance"),
        upload=DATE_WINDOWS.get(st.session_state.get("q_upload", "Any time"), "any"),
        duration=DURATIONS.get(st.session_state.get("q_duration", "Any"), "any"),
        min_views=int(st.session_state.get("q_views", 0) or 0),
    )


def pname(slug: str) -> str:
    return PLATFORM_NAMES.get(slug, str(slug).title())


def to_slugs(values) -> list[str]:
    """Widget state may contain display names (format_func) instead of slugs."""
    out: list[str] = []
    for value in values or []:
        if value in PLATFORMS:
            out.append(value)
        else:
            for slug, name in PLATFORM_NAMES.items():
                if name == value and slug not in out:
                    out.append(slug)
    return out


def num(x) -> int:
    v = pd.to_numeric(x, errors="coerce")
    return 0 if pd.isna(v) else int(v)


def badge_html(platform: str) -> str:
    color = PLATFORM_COLORS.get(platform, "#6b7280")
    return (
        f"<span style='background:{color};color:#fff;padding:2px 9px;"
        f"border-radius:999px;font-size:11.5px;font-weight:600;"
        f"letter-spacing:.02em;white-space:nowrap;'>{pname(platform)}</span>"
    )


@st.cache_data(ttl=3600, max_entries=1500, show_spinner=False)
def _cover_bytes(url: str, referer: str) -> bytes:
    """Download and crop one thumbnail; raising keeps failures out of the cache."""
    r = requests.get(url, timeout=15, headers={
        "User-Agent": UA,
        "Referer": referer,
    })
    if r.status_code != 200 or not r.content:
        raise ValueError(f"cover HTTP {r.status_code}")
    im = Image.open(io.BytesIO(r.content)).convert("RGB")
    # Crop to 16:9 so portrait posters don't break the card grid.
    im = ImageOps.fit(im, (640, 360), method=Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def cover(url: str, platform: str) -> bytes | None:
    """Fetch a thumbnail server-side: many CDNs reject foreign Referers (ORB)."""
    if not url:
        return None
    # PeerTube thumbnails are proxied by the instance that returned the row.
    referer = REFERERS.get(platform, "https://www.google.com/")
    if platform == "peertube" and url.startswith("http"):
        referer = "{0.scheme}://{0.netloc}/".format(urlparse(url))
    try:
        return _cover_bytes(url, referer)
    except Exception:
        return None          # not cached: a timeout retries on the next render


def show_cover(url: str, platform: str):
    data = cover(url, platform)
    if data:
        st.image(data, width="stretch")
    else:
        st.markdown(
            "<div style='width:100%;aspect-ratio:16/9;border-radius:8px;"
            "background:#2b2f36;color:#9aa0a6;font-size:12px;display:flex;"
            "align-items:center;justify-content:center;'>no cover</div>",
            unsafe_allow_html=True,
        )


_RUMBLE_MEM: dict[str, tuple[str, float]] = {}
_RUMBLE_LOCK = threading.Lock()
_FEBSPOT_MEM: dict[str, tuple[str, float]] = {}
_FEBSPOT_LOCK = threading.Lock()
EMPTY_TTL = 180.0            # seconds before a failed lookup is retried
DM_HEADERS = {"User-Agent": UA, "Referer": "https://www.dailymotion.com/"}
DM_HOSTS = ("dmcdn.net", "dailymotion.com")
M3U8 = "application/vnd.apple.mpegurl"


def _cache_get(cache: dict, lock, key: str) -> str | None:
    """Cached value, or None when missing/expired (misses expire quickly)."""
    with lock:
        item = cache.get(key)
    if not item:
        return None
    value, stamp = item
    if value or time.time() - stamp < EMPTY_TTL:
        return value
    return None


def _cache_put(cache: dict, lock, key: str, value: str) -> None:
    with lock:
        if len(cache) >= 64:
            cache.pop(next(iter(cache)))
        cache[key] = (value, time.time())


def dm_allowed(url: str) -> bool:
    """Only follow https links back into Dailymotion's own media CDN."""
    return _media_allowed(url, DM_HOSTS)


def _media_allowed(url: str, hosts: tuple[str, ...]) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and any(
        parts.netloc.endswith(host) for host in hosts)


def febspot_mp4(vid: str) -> str:
    """Direct MP4 URL for a Febspot video (read from its watch page).

    Febspot embeds the playable URL in ``data-video`` of the watch page.  The
    page itself sends ``X-Frame-Options: SAMEORIGIN``, so it cannot be framed,
    but the MP4 lives on a CDN host that allows hotlinking, so a plain
    ``<video src="…">`` plays it without any proxy.
    """
    with _FEBSPOT_LOCK:
        cached = _FEBSPOT_MEM.get(vid)
    if cached is not None:
        return cached
    url = ""
    try:
        r = requests.get(
            f"https://www.febspot.com/video/{vid}",
            headers={"User-Agent": UA, "Referer": "https://www.febspot.com/"},
            timeout=20)
        hit = re.search(r'data-video="(https://[^"]+\.mp4[^"]*)"', r.text)
        if hit and _media_allowed(hit.group(1), ("febspot.com",)):
            url = hit.group(1)
    except Exception:
        return ""
    _cache_put(_FEBSPOT_MEM, _FEBSPOT_LOCK, vid, url)
    return url


def dm_master(vid: str) -> str:
    """Dailymotion master playlist, rewritten to point back at this server.

    The player host (geo.dailymotion.com) answers 403 on some networks, but
    the media CDN does not.  The playlist is proxied rather than stitched:
    Dailymotion serves some videos as fragmented MP4 and others as MPEG-TS,
    and only a real HLS player (hls.js) can play both.
    """
    meta = requests.get(
        f"https://www.dailymotion.com/player/metadata/video/{vid}",
        headers=DM_HEADERS, timeout=20).json()
    url = ((meta.get("qualities") or {}).get("auto") or [{}])[0].get("url")
    if not url or not dm_allowed(url):
        return ""
    text = _cap_renditions(
        requests.get(url, headers=DM_HEADERS, timeout=20).text)
    out = []
    for line in text.splitlines():
        if line.startswith("http"):
            line = "/dm/v.m3u8?u=" + quote(line, safe="")
        out.append(line)
    return "\n".join(out) + "\n"


def dm_variant(url: str) -> str:
    """Rewrite a rendition playlist so every segment goes through us.

    Segment URIs are relative (``../../../frag(N)/…``), so they are resolved
    against the playlist URL before being wrapped in ``?u=``.
    """
    text = requests.get(url, headers=DM_HEADERS, timeout=20).text
    out = []
    for line in text.splitlines():
        if line.startswith("#EXT-X-MAP:"):
            line = re.sub(
                r'URI="([^"]+)"',
                lambda m: 'URI="/dm/s?u=%s"' % quote(urljoin(url, m.group(1)),
                                                    safe=""),
                line)
        elif line and not line.startswith("#"):
            line = "/dm/s?u=" + quote(urljoin(url, line), safe="")
        out.append(line)
    return "\n".join(out) + "\n"


def _cap_renditions(master: str, max_height: int = 720) -> str:
    """Drop renditions taller than ``max_height`` from an HLS master.

    The hover box is a few hundred pixels wide, so a 1080p opening rendition
    only delays the first frame.  If nothing fits, the smallest is kept.
    """
    head: list[str] = []
    pairs: list[tuple[int, str, str]] = []
    lines = master.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if (line.startswith("#EXT-X-STREAM-INF:")
                and i + 1 < len(lines) and lines[i + 1].startswith("http")):
            hit = re.search(r"RESOLUTION=\d+x(\d+)", line)
            pairs.append((int(hit.group(1)) if hit else 0, line, lines[i + 1]))
            i += 2
            continue
        head.append(line)
        i += 1
    if not pairs:
        return master
    keep = ([p for p in pairs if 0 < p[0] <= max_height]
            or [min(pairs, key=lambda p: p[0] or 10 ** 6)])
    body: list[str] = []
    for _, tag, url in keep:
        body += [tag, url]
    return "\n".join(head + body) + "\n"


def rumble_manifest(slug: str) -> str:
    """Rumble HLS master playlist text (embedJS config → playlist).

    The master itself lives behind Cloudflare on ``rumble.com``, but every
    rendition and segment it lists is a plain CDN URL that answers
    ``Access-Control-Allow-Origin: *``.  Returning the text lets the hover
    player turn it into a local ``blob:`` and stream straight from the CDN,
    which also works when the app is deployed and has no local proxy.
    """
    with _RUMBLE_LOCK:
        cached = _RUMBLE_MEM.get(slug)
    if cached is not None and (cached[0] or time.time() - cached[1] < EMPTY_TTL):
        return cached[0]
    try:
        from curl_cffi import requests as curl_requests
    except ImportError:
        return ""
    text = ""
    try:
        session = curl_requests.Session(impersonate="chrome131")
        try:
            session.get("https://rumble.com/", timeout=20)
            r = session.get("https://rumble.com/embedJS/u3/",
                            params={"request": "video", "ver": "2", "v": slug},
                            timeout=20)
            if r.status_code == 200:
                url = (((r.json().get("u") or {}).get("hls") or {}).get("url")
                       or "")
                if url.startswith("https://") and "rumble.com" in url:
                    playlist = session.get(url, timeout=20)
                    if playlist.status_code == 200:
                        text = _cap_renditions(playlist.text)
        finally:
            session.close()
    except Exception:
        return ""
    _cache_put(_RUMBLE_MEM, _RUMBLE_LOCK, slug, text)
    return text


class _PreviewHandler(http.server.BaseHTTPRequestHandler):
    """Tiny local server that proxies Dailymotion's HLS media.

    Dailymotion's CDN sends no CORS headers, so the browser cannot pull its
    rendition playlists / segments directly; the hover player loads them from
    here instead.  Only useful when the app itself runs on the same machine as
    the browser (localhost) — on Streamlit Cloud the covers stay static.
    """


    def log_message(self, *args):
        pass

    def _send(self, data: bytes, ctype: str) -> None:
        total = len(data)
        start, end, status = 0, total - 1, 200
        hit = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if hit:
            start = int(hit.group(1) or 0)
            end = min(int(hit.group(2) or total - 1), total - 1)
            status = 206 if start <= end else 200
            if status == 200:
                start = 0
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "max-age=3600")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.end_headers()
        try:
            self.wfile.write(data[start:end + 1])
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass          # the hover was dismissed mid-transfer; nothing to do

    def do_GET(self):
        parts = urlsplit(self.path)
        path = parts.path
        target = (parse_qs(parts.query).get("u") or [""])[0]
        try:
            if re.fullmatch(r"/dm/[A-Za-z0-9]+/master\.m3u8", path):
                body = dm_master(path.split("/")[2])
                if not body:
                    self.send_error(404)
                    return
                self._send(body.encode(), M3U8)
                return
            if path == "/dm/v.m3u8" and dm_allowed(target):
                self._send(dm_variant(target).encode(), M3U8)
                return
            if path == "/dm/s" and dm_allowed(target):
                r = requests.get(target, headers=DM_HEADERS, timeout=30)
                self._send(r.content,
                           r.headers.get("content-type") or "video/mp2t")
                return
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return
        except Exception:
            try:
                self.send_error(502)
            except OSError:
                pass
            return
        self.send_error(404)


@st.cache_resource(show_spinner=False)
def preview_server() -> int:
    """Start the preview server once per process; 0 when it cannot bind."""
    try:
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                                _PreviewHandler)
    except OSError:
        return 0
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd.server_address[1]


def _embed(url: str, **params) -> str:
    """Replace/add query parameters on an embed URL."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k not in params]
    query += list(params.items())
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(query), parts.fragment))


def player_url(platform: str, embed_url: str) -> str:
    """Muted autoplay URL for iframe-based previews; "" = no preview.

    Only platforms whose embeds accept a documented mute flag are listed —
    an unmuted autoplay is blocked by Chrome on hover, so those cards keep
    their static cover instead of showing a paused player.  Dailymotion,
    Rumble and Febspot are handled separately (``preview``): their watch
    pages refuse third-party frames, so their video streams are played in a
    <video> tag.
    """
    if not embed_url:
        return ""
    if platform == "vimeo":
        return _embed(embed_url, autoplay="1", muted="1", dnt="1")
    if platform == "peertube":
        return _embed(embed_url, autoplay="1", muted="1", controls="0")
    if platform == "archive":
        return _embed(embed_url, autoplay="1", mute="1")
    if platform == "bilibili":
        return _embed(embed_url, autoplay="1", muted="1", danmaku="0",
                      high_quality="1")
    if platform == "bilibili_tv":
        # Same player family as bilibili.com, but on the international host;
        # bilibili.tv URLs carry the aid, which the player resolves to a cid.
        hit = re.search(r"/video/(\d+)", embed_url)
        if not hit:
            return ""
        return (f"https://player.bilibili.tv/player.html?aid={hit.group(1)}"
                "&autoplay=1&muted=1&danmaku=0")
    if platform == "okru":
        return _embed(embed_url, autoplay="1", mute="1")
    if platform == "tiktok":
        # TikTok's official player honours autoplay only together with muted.
        return _embed(embed_url, autoplay="1", muted="1", loop="1",
                      music_info="0", description="0", rel="0")
    return ""


def preview(r) -> dict | None:
    """Hover player descriptor ``{"kind", "src"}``; None = keep the cover.

    Only reads caches for the platforms that need a server-side lookup
    (Febspot, Rumble): ``prefetch_hover`` warms those before the cards render,
    so a hover never blocks on the network.
    """
    platform = r["platform"]
    embed_url = r.get("embed_url", "")
    if platform == "febspot":
        # build_frame() keeps the id only inside the composite "key".
        vid = str(r.get("key", "")).split(":", 1)[-1]
        src = _cache_get(_FEBSPOT_MEM, _FEBSPOT_LOCK, vid) or ""
        return {"kind": "mp4", "src": src} if src else None
    if platform == "odysee":
        watch = r.get("url", "")
        if not watch.startswith("https://odysee.com/"):
            return None
        embed = watch.replace("https://odysee.com/",
                              "https://odysee.com/$/embed/", 1)
        return {"kind": "iframe",
                "src": _embed(embed, autoplay="true", muted="true")}
    if platform == "dailymotion":
        vid = embed_url.rsplit("video=", 1)[-1].split("&")[0].strip("/")
        port = preview_server()
        if not vid or not port:
            return None
        return {"kind": "hls",
                "src": f"http://127.0.0.1:{port}/dm/{vid}/master.m3u8"}
    if platform == "rumble":
        hit = re.search(r"/embed/v([A-Za-z0-9]+)", embed_url)
        if not hit:
            return None
        text = _cache_get(_RUMBLE_MEM, _RUMBLE_LOCK, hit.group(1)) or ""
        return {"kind": "hls", "src": "", "pl": text} if text else None
    src = player_url(platform, embed_url)
    return {"kind": "iframe", "src": src} if src else None


def prefetch_hover(rows) -> None:
    """Resolve the hover MP4s of the cards about to render, in parallel.

    Febspot and Rumble both need one HTML/JSON fetch per video.  Doing that
    inside ``preview`` would stall the render one card at a time, so the batch
    is warmed here with a small thread pool and a hard time limit; whatever is
    not ready simply keeps its static cover.
    """
    jobs: dict[str, list[str]] = {"febspot": [], "rumble": []}
    for r in rows:
        platform = r["platform"]
        if platform == "febspot":
            vid = str(r.get("key", "")).split(":", 1)[-1]
            if vid and _cache_get(_FEBSPOT_MEM, _FEBSPOT_LOCK, vid) is None:
                jobs["febspot"].append(vid)
        elif platform == "rumble":
            hit = re.search(r"/embed/v([A-Za-z0-9]+)", r.get("embed_url", ""))
            if (hit and _cache_get(_RUMBLE_MEM, _RUMBLE_LOCK,
                                   hit.group(1)) is None):
                jobs["rumble"].append(hit.group(1))
    pending = []
    if jobs["febspot"] or jobs["rumble"]:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            pending += [pool.submit(febspot_mp4, v) for v in jobs["febspot"]]
            pending += [pool.submit(rumble_manifest, s) for s in jobs["rumble"]]
            concurrent.futures.wait(pending, timeout=8)


# Runs in the app page itself (not the sandboxed cover iframe) so Chrome lets
# the preview autoplay muted.  iframe previews get a player iframe; Dailymotion
# and Rumble get a <video> fed by hls.js through the local preview server.
HOVER_PLAYER_JS = """
(function () {
  var box = null, owner = null, hls = null;
  function clear() {
    if (hls) { try { hls.destroy(); } catch (e) {} hls = null; }
    if (box) { box.remove(); box = null; }
    owner = null;
  }
  function loadHls(cb) {
    if (window.Hls) { cb(window.Hls); return; }
    var p = window.__hlsPending;
    if (!p) {
      p = window.__hlsPending = { cbs: [] };
      var s = document.createElement("script");
      s.src = "https://cdn.jsdelivr.net/npm/hls.js@1.5.20/dist/hls.min.js";
      s.onload = function () {
        p.cbs.forEach(function (f) { try { f(window.Hls); } catch (e) {} });
        p.cbs = [];
      };
      s.onerror = function () {
        p.cbs.forEach(function (f) { try { f(null); } catch (e) {} });
        p.cbs = [];
      };
      document.head.appendChild(s);
    }
    p.cbs.push(cb);
  }
  window.__hoverPlay = function (kind, src, r, who, poster, pl) {
    clear();
    /* Dailymotion's media proxy only exists next to a local browser; when the
       app is deployed (Streamlit Cloud) 127.0.0.1 is the visitor's own machine,
       so those cards keep their static cover instead of a black box. */
    if (src.indexOf("http://127.0.0.1:") === 0) {
      var host = location.hostname;
      if (host !== "127.0.0.1" && host !== "localhost" && host !== "::1") {
        return;
      }
    }
    if (!src && pl) {
      src = URL.createObjectURL(new Blob([pl], {
        type: "application/vnd.apple.mpegurl" }));
    }
    var cw = Math.max(r[2], 320);
    var ch = Math.max(Math.round(cw * 9 / 16), Math.round(r[3]));
    var cx = r[0] + r[2] / 2, cy = r[1] + r[3] / 2;
    var l = Math.min(Math.max(cx - cw / 2, 8),
                     Math.max(window.innerWidth - cw - 8, 8));
    var t = Math.min(Math.max(cy - ch / 2, 8),
                     Math.max(window.innerHeight - ch - 8, 8));
    var css = "position:fixed;border:0;background:#000;border-radius:8px;" +
              "z-index:2147483000;left:" + l + "px;top:" + t +
              "px;width:" + cw + "px;height:" + ch + "px";
    owner = who;
    if (kind === "iframe") {
      var f = document.createElement("iframe");
      f.src = src;
      f.allow = "autoplay; encrypted-media; picture-in-picture";
      f.allowFullscreen = true;
      f.style.cssText = css;
      f.addEventListener("mouseleave", function () { window.__hoverStop(who); });
      box = f;
      document.body.appendChild(f);
      return;
    }
    var v = document.createElement("video");
    v.muted = true; v.defaultMuted = true; v.autoplay = true; v.loop = true;
    v.playsInline = true;
    v.setAttribute("playsinline", "");
    v.setAttribute("muted", "");
    if (poster) { v.poster = poster; }
    v.style.cssText = css + "object-fit:cover;";
    v.addEventListener("mouseleave", function () { window.__hoverStop(who); });
    box = v;
    document.body.appendChild(v);
    if (kind === "mp4") {
      v.src = src;
      v.play().catch(function () {});
      return;
    }
    loadHls(function (Hls) {
      if (owner !== who || !Hls) { return; }
      hls = new Hls({ maxBufferLength: 8, capLevelToPlayerSize: true });
      hls.loadSource(src);
      hls.attachMedia(v);
      hls.on(Hls.Events.MANIFEST_PARSED, function () {
        if (owner === who) { v.play().catch(function () {}); }
      });
    });
  };
  window.__hoverStop = function (who) { if (owner === who) { clear(); } };
  window.addEventListener("scroll", clear, { passive: true });
})();
"""

HOVER_HTML = """<style>
html,body{margin:0;padding:0;background:transparent;overflow:hidden}
#b{position:relative;width:100%;border-radius:8px;overflow:hidden;background:#000}
#b img{display:block;width:100%;aspect-ratio:16/9;object-fit:cover}
</style>
<div id="b"><img src="data:image/jpeg;base64,__IMG__" alt=""></div>
<script>
const box=document.getElementById('b');
const KIND=__KIND__;
const SRC=__SRC__;
const PL=__PL__;
const POSTER="data:image/jpeg;base64,__IMG__";
const ME='h'+Math.random().toString(36).slice(2);
let timer=null;
function fit(){const h=Math.ceil(box.getBoundingClientRect().height);
  if(window.frameElement)window.frameElement.style.height=h+'px';}
/* Install the player builder in the app page itself, so the <video>/<iframe>
   is created from the page's own context and muted autoplay is allowed. */
function page(){try{const w=window.parent;
  if(!w.__hoverPlay){
    const s=w.document.createElement('script');
    s.textContent=__PLAYER_JS__;
    w.document.head.appendChild(s);}
  return w;}catch(e){return null;}}
function start(){if(timer)return;
  timer=setTimeout(function(){timer=null;
    const w=page();if(!w||!w.__hoverPlay)return;
    const el=window.frameElement;if(!el)return;
    const r=el.getBoundingClientRect();
    try{w.__hoverPlay(KIND,SRC,[r.left,r.top,r.width,r.height],ME,POSTER,PL);}catch(e){}
    fit();},120);}
box.addEventListener('mouseenter',start);
box.addEventListener('mouseleave',function(){
  if(timer){clearTimeout(timer);timer=null;}});
addEventListener('resize',fit);fit();
setInterval(function(){
  if(!window.frameElement||!window.frameElement.isConnected){
    try{window.parent.__hoverStop(ME);}catch(e){}}},1000);
</script>"""


def hover_cover(r) -> None:
    """Thumbnail that plays a muted preview while the cursor rests on it."""
    if not st.session_state.get("hover_preview", True):
        show_cover(r["thumbnail"], r["platform"])
        return
    desc = preview(r)
    data = cover(r["thumbnail"], r["platform"])
    if not desc or not data:
        show_cover(r["thumbnail"], r["platform"])
        return
    html = (HOVER_HTML
            .replace("__PLAYER_JS__", json.dumps(HOVER_PLAYER_JS))
            .replace("__KIND__", json.dumps(desc["kind"]))
            .replace("__SRC__", json.dumps(desc["src"]))
            .replace("__PL__", json.dumps(desc.get("pl", "")))
            .replace("__IMG__", base64.b64encode(data).decode("ascii")))
    st.iframe(html, height=170)


def cards_per_page() -> int:
    """Grid chunk size from the sidebar (4-column grid, so multiples of 4)."""
    try:
        value = int(st.session_state.get(CARDS_KEY, CARDS_PER_PAGE))
    except (TypeError, ValueError):
        return CARDS_PER_PAGE
    return value if value in PAGE_SIZES else CARDS_PER_PAGE


def scroll_count(key: str, sig, total: int) -> int:
    """How many cards to render.

    ``sig`` fingerprints the current result set: when it changes (new search,
    new result filter) the grid starts over at one page, exactly like opening
    an Instagram profile.  Otherwise the count is kept between reruns, so
    scrolling can keep appending.
    """
    per = cards_per_page()
    box = st.session_state.get(key)
    if not isinstance(box, dict) or box.get("sig") != sig:
        box = {"sig": sig, "n": per}
    n = int(box.get("n") or per)
    n = min(max(n, per), total) if total else 0
    box["n"] = n
    st.session_state[key] = box
    return n


def grow_count(key: str, total: int) -> None:
    """Append one more page to the visible slice."""
    per = cards_per_page()
    box = st.session_state.get(key) or {}
    box["n"] = min(int(box.get("n") or per) + per, total)
    st.session_state[key] = box


def show_all(key: str, total: int) -> None:
    """Render every loaded card at once, no scrolling or repeated clicks."""
    box = st.session_state.get(key) or {}
    box["n"] = total
    st.session_state[key] = box


def autoload(button_text: str, nonce: str) -> None:
    """1px sentinel that clicks the matching button when it scrolls into view."""
    html = AUTOLOAD_JS.replace("__LABEL__", json.dumps(button_text))
    st.iframe(html.replace("<script>", f"<script>/*{nonce}*/"), height=1)


def more_footer(key: str, total: int, shown: int, label: str,
                noun: str) -> None:
    """'Showing X of Y' line plus the load-more button and scroll sentinel."""
    per = cards_per_page()
    rest = total - shown
    st.markdown(
        f"<div style='text-align:center;padding:4px 0 6px;font-size:14px;'>"
        f"Showing <b>{shown}</b> of {total} {noun}"
        + (" · scroll for more" if rest > 0 else "") + "</div>",
        unsafe_allow_html=True)
    if rest <= 0:
        return
    left, right = st.columns([3, 2])
    with left:
        if st.button(f"⬇ {label} ({min(per, rest)} more)",
                     key=f"{key}_more", width="stretch"):
            grow_count(key, total)
            st.rerun()
    with right:
        if st.button(f"⏬ Show all {total}", key=f"{key}_all",
                     width="stretch", help="Render every loaded card at once"):
            show_all(key, total)
            st.rerun()
    autoload(label, nonce=f"{key}-{shown}")


async def run_search(keyword, limit, selected, vimeo_token, on_update, filters):
    tasks, caps = {}, {}
    for name in selected:
        mod = PLATFORMS[name]
        if name == "vimeo":
            coro = mod.search(keyword, limit, filters=filters, token=vimeo_token)
        else:
            coro = mod.search(keyword, limit, filters=filters)
        # TikTok's first call installs and starts its signer (npm + Chrome),
        # which can take a couple of minutes on a fresh instance.
        caps[name] = 420 if name == "tiktok" else 240
        tasks[asyncio.create_task(asyncio.wait_for(coro, timeout=caps[name]))] = name

    rows, errors = [], {}
    while tasks:
        done, _ = await asyncio.wait(list(tasks), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            name = tasks.pop(task)
            try:
                vids = task.result()
                rows.extend(vids)
                on_update(name, len(vids), None)
            except asyncio.TimeoutError:
                errors[name] = f"timeout ({caps[name]}s)"
                on_update(name, 0, "timeout")
            except Exception as exc:
                # Keep the adapters' own build tags and hints visible; a
                # 160-char cut used to hide the useful half of the message.
                msg = str(exc)[:500] or type(exc).__name__
                errors[name] = msg
                on_update(name, 0, msg)
    return rows, errors


def build_frame(rows) -> pd.DataFrame:
    df = pd.DataFrame([{
        "key": f"{v.platform}:{v.id}",
        "platform": v.platform,
        "platform_name": pname(v.platform),
        "title": v.title,
        "author": v.author,
        "views": num(v.views),
        "duration": v.duration,
        "duration_s": num(v.duration_s),
        "published": v.published or (fmt_ts(v.published_ts) if v.published_ts else ""),
        "published_ts": num(v.published_ts),
        "url": v.url,
        "thumbnail": v.thumbnail,
        "embed_url": v.embed_url,
    } for v in rows]).drop_duplicates(subset=["key"])

    # round-robin "relevance" rank: position inside each platform's result list
    df["rank"] = df.groupby("platform", sort=False).cumcount()
    df["duration"] = [dur_text(s, raw) for s, raw in
                      zip(df["duration_s"], df["duration"])]
    return df


def dur_text(seconds, raw) -> str:
    s = int(seconds or 0)
    if s <= 0:
        return raw or ""
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_ts(ts) -> str:
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(int(ts)))
    except (TypeError, ValueError, OSError):
        return ""


def refine(df: pd.DataFrame, platforms, query) -> pd.DataFrame:
    """Filter the rows already loaded — never triggers a new platform query."""
    out = df[df["platform"].isin(platforms)] if platforms else df.iloc[0:0]
    if query:
        q = query.strip().lower()
        mask = (out["title"].str.lower().str.contains(q, regex=False, na=False)
                | out["author"].str.lower().str.contains(q, regex=False, na=False))
        out = out[mask]
    return out


def order_frame(df: pd.DataFrame, sort: str) -> pd.DataFrame:
    """Order the merged platform results the same way each platform ordered its own."""
    if sort == "newest":
        out = df.sort_values("published_ts", ascending=False, kind="stable")
    elif sort == "oldest":
        out = df[df["published_ts"] > 0].sort_values("published_ts", kind="stable")
    elif sort == "views":
        out = df.sort_values("views", ascending=False, kind="stable")
    elif sort == "longest":
        out = df.sort_values("duration_s", ascending=False, kind="stable")
    elif sort == "shortest":
        out = df[df["duration_s"] > 0].sort_values("duration_s", kind="stable")
    else:  # relevance: interleave the platforms (1st of each, then 2nd, ...)
        out = df.sort_values(["rank", "platform"], kind="stable")
    return out.reset_index(drop=True)


def player_panel(df: pd.DataFrame) -> None:
    key = st.session_state.get("play_key")
    if not key:
        return
    row = df[df["key"] == key]
    if row.empty:
        return
    r = row.iloc[0]

    st.markdown("### ▶ Now Playing")
    left, right = st.columns([3, 1])
    with left:
        if r["embed_url"]:
            st.iframe(r["embed_url"], height=420, width="stretch")
        else:
            st.info("This platform has no inline player — use **Open**.")
    with right:
        show_cover(r["thumbnail"], r["platform"])
        st.markdown(badge_html(r["platform"]), unsafe_allow_html=True)
        st.markdown(f"**{r['title']}**")
        st.caption(f"👤 {r['author'] or '—'} · ▶ {num(r['views']):,} · "
                   f"⏱ {r['duration'] or '—'} · 📅 {r['published'] or '—'}")
        st.link_button("🔗 Open on " + pname(r["platform"]), r["url"], width="stretch")
        if st.button("✖ Close", width="stretch"):
            st.session_state.pop("play_key", None)
            st.rerun()
    st.divider()


def gallery(df: pd.DataFrame) -> None:
    total = len(df)
    sig = (st.session_state.get("kw", ""), cards_per_page(),
           st.session_state.get("q_query", ""),
           tuple(sorted(st.session_state.get("q_platforms") or ())),
           total, df["key"].iloc[0] if total else "")
    shown = scroll_count("gallery_visible", sig, total)

    # A visible escape hatch at the top: the grid is lazy so that 200 rows do
    # not all mount at once, but one click must still be able to show them all.
    if shown < total:
        top_l, top_r = st.columns([3, 2], vertical_alignment="center")
        with top_l:
            st.caption(f"Showing **{shown}** of **{total}** videos — "
                       "more load as you scroll.")
        with top_r:
            if st.button(f"⏬ Show all {total}", key="gallery_all_top",
                         width="stretch",
                         help="Render every loaded video at once"):
                show_all("gallery_visible", total)
                st.rerun()

    chunk = df.iloc[:shown]

    prefetch_hover(chunk.to_dict("records"))

    for i in range(0, len(chunk), 4):
        cols = st.columns(4)
        for col, (_, r) in zip(cols, chunk.iloc[i:i + 4].iterrows()):
            with col:
                hover_cover(r)
                st.markdown(badge_html(r["platform"]), unsafe_allow_html=True)
                st.markdown(f"**{r['title'][:55]}{'…' if len(r['title']) > 55 else ''}**")
                st.caption(f"👤 {r['author'] or '—'}\n\n"
                           f"▶ {num(r['views']):,} · ⏱ {r['duration'] or '—'}\n\n"
                           f"📅 {r['published'] or '—'}")
                b1, b2, b3 = st.columns(3)
                if b1.button("▶ Play", key=f"p_{r['key']}", width="stretch",
                             help="Play inline",
                             disabled=not r["embed_url"]):
                    st.session_state.play_key = r["key"]
                    st.rerun()
                with b2:
                    copy_ui.copy_button(
                        [{"url": r["url"], "title": r["title"],
                          "platform": r["platform_name"]}],
                        label="📋", height=38, title="Copy this link")
                b3.markdown(
                    f"<a href='{r['url']}' target='_blank'>"
                    f"<button title='Open on {r['platform_name']}' "
                    f"style='width:100%;height:38px;border-radius:0.5rem;"
                    f"border:1px solid rgba(128,128,128,0.4);background:transparent;"
                    f"color:inherit;cursor:pointer;'>🔗 Open</button></a>",
                    unsafe_allow_html=True,
                )

    more_footer("gallery_visible", total, shown, "Load more videos", "videos")


def prepare_new_search():
    """Runs before the script body: drop last search's rows and result-only filters."""
    for key in RESULT_KEYS:
        st.session_state.pop(key, None)


def clear_result_filters():
    for key in ("q_platforms", "q_query"):
        st.session_state.pop(key, None)


st.title("🌐 Multi-Platform Video Search")
st.caption("One keyword → Dailymotion · Bilibili · Bilibili TV · Odysee · VK Video · "
           "OK.ru · Rumble · Febspot · PeerTube · Internet Archive · Vimeo · Lykstage · "
           "TikTok (covers + inline player + filters + export)")

with st.sidebar:
    st.header("Search")
    keyword = st.text_input("Keyword", value="lagu indonesia")
    selected = st.multiselect("Platforms", list(PLATFORMS), default=DEFAULTS,
                              format_func=pname)
    if "tiktok" in PLATFORMS:
        st.caption("TikTok adapter build "
                   + str(getattr(PLATFORMS["tiktok"], "BUILD", "?")))

    st.selectbox(
        "Cards per load", PAGE_SIZES, index=PAGE_SIZES.index(CARDS_PER_PAGE),
        key=CARDS_KEY,
        help="How many more cards appear each time you scroll to the bottom "
             "(4-column grid, so rows × 4).")
    st.toggle("Hover preview", value=True, key="hover_preview",
              help="Play a muted preview after the cursor rests on a cover. "
                   "Febspot and Rumble stream their MP4 from the CDN, Odysee "
                   "and the rest use their embed player. Dailymotion needs the "
                   "local media proxy, so it only previews while the app runs "
                   "on your own machine.")

    st.markdown("**Filters** — applied inside each platform's search")
    st.selectbox("Upload date", list(DATE_WINDOWS), key="q_upload")
    st.selectbox("Duration", list(DURATIONS), key="q_duration")
    st.number_input("Minimum views", min_value=0, value=0, step=100,
                    key="q_views", help="0 = no minimum")
    st.selectbox("Sort by", list(SORTS), key="q_sort")
    st.caption("Sent to each platform's own search API (native where supported) and "
               "still applied past the first page. Febspot exposes no duration and "
               "Odysee no view counts, so those filters return less there; on Internet "
               "Archive duration only exists when an item publishes a runtime field; "
               "Bilibili TV has no upload date in search results, so dates are resolved "
               "per video (capped at 60 lookups). Every platform uses the same loose-"
               "keyword rule: a multi-word query keeps only rows containing every word "
               "in the title or channel, with exact-phrase matches ranked first. OK.ru "
               "accepts no sort/filter params, so its filters run client-side over up "
               "to ~180 rows; it is reached through Cloudflare DoH (no VPN needed). "
               "Rumble is read through a browser-fingerprint client; a hosted "
               "instance usually needs a RUMBLE_PROXY secret because "
               "Cloudflare rejects datacenter IPs. Vimeo uses a public API token "
               "(50 requests/hour) and filters duration natively. TikTok is "
               "read by loading its own search page in headless Chromium (no "
               "account needed), so the host must have nodejs/npm/chromium and "
               "tiktok.com must be reachable (it is geo-blocked in India).")

    limit = st.slider("Results per platform", 10, 200, 60, step=10)
    vimeo_token = st.text_input(
        "Vimeo token", value=VIMEO_PUBLIC_TOKEN, type="password",
        help="A public Vimeo token is filled in (50 requests/hour). Paste your "
             "own free token from vimeo.com → My Apps to use a private quota.",
    )
    run = st.button("🔍 Search all", type="primary", width="stretch",
                    on_click=prepare_new_search)

    if "df" in st.session_state:
        st.divider()
        st.header("Loaded results")
        df_all = st.session_state["df"]
        present = sorted(df_all["platform"].unique().tolist())
        st.session_state.setdefault(
            "q_platforms", present)
        st.multiselect("Show platforms", present, format_func=pname, key="q_platforms",
                       help="Only filters the rows already loaded — it does not search again.")
        st.text_input("Search in results", key="q_query", placeholder="title or channel")
        st.button("♻ Clear result filters", on_click=clear_result_filters, width="stretch")

        st.divider()
        st.radio("View", ["🖼 Gallery", "📋 Table"], key="view", horizontal=True)

if run:
    if not keyword.strip():
        st.warning("Enter a keyword")
    elif not selected:
        st.warning("Pick at least one platform")
    else:
        filters = current_filters()
        st.session_state.pop("df", None)
        status = st.empty()
        progress: dict[str, tuple[int, str | None]] = {p: (-1, None) for p in selected}

        def render():
            lines = []
            for name, (count, err) in progress.items():
                if err:
                    lines.append(f"⚠️ **{pname(name)}** — {err}")
                elif count < 0:
                    lines.append(f"⏳ **{pname(name)}** — searching…")
                else:
                    lines.append(f"✅ **{pname(name)}** — {count} videos")
            status.markdown("\n\n".join(lines))

        render()

        def on_update(name, count, err):
            progress[name] = (count, err)
            render()

        try:
            rows, errors = asyncio.run(
                run_search(keyword.strip(), limit, selected, vimeo_token, on_update, filters)
            )
        except Exception as exc:
            rows, errors = [], {"all": str(exc)}
            st.error(f"Search failed: {exc}")

        if rows:
            st.session_state["df"] = build_frame(rows)
            st.session_state["kw"] = keyword.strip()
            st.session_state["errors"] = errors
            st.session_state["applied"] = filters
            st.rerun()
        else:
            if errors:
                # Never let a real failure masquerade as "your filters matched
                # nothing": show the adapter's own words.
                for name, err in errors.items():
                    label = "Search" if name == "all" else pname(name)
                    st.error(f"{label} — {err}")
            else:
                st.warning("No videos matched — try loosening the filters.")

if "df" in st.session_state:
    df_all = st.session_state["df"]
    kw = st.session_state.get("kw", "results")
    applied = st.session_state.get("applied") or Filters()

    st.subheader(f"Results for “{kw}”")

    selected_platforms = st.session_state.get("q_platforms")
    if selected_platforms is None:
        selected_platforms = df_all["platform"].unique().tolist()
    selected_platforms = to_slugs(selected_platforms)

    view_df = order_frame(
        refine(df_all, selected_platforms, st.session_state.get("q_query", "")),
        applied.sort,
    )

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Loaded", len(df_all))
    m2.metric("Matching", len(view_df))
    m3.metric("Platforms hit", view_df["platform"].nunique())
    m4.metric("Views", f"{int(view_df['views'].sum()):,}")

    counts = " · ".join(f"{pname(p)} {n}" for p, n in
                        df_all["platform"].value_counts().items())
    st.caption(f"**{len(view_df)}** of {len(df_all)} loaded videos — {counts}")

    if len(view_df) < len(df_all):
        st.caption(f"{len(df_all) - len(view_df)} hidden by the result filters — "
                   "use **♻ Clear result filters** in the sidebar to see them.")

    if applied.describe():
        st.caption(f"🔎 searched with: {applied.describe()}")
    if current_filters() != applied:
        st.info("Filters changed — press **🔍 Search all** to run them against the "
                "platforms again.")

    if st.session_state.get("errors"):
        st.caption("⚠️ skipped: " + ", ".join(
            f"{pname(k)} ({v})" for k, v in st.session_state["errors"].items()))

    player_panel(df_all)
    st.divider()

    view_links = [{"url": r["url"], "title": r["title"],
                   "platform": r["platform_name"]}
                  for r in view_df.to_dict("records")]

    if not selected_platforms:
        st.info("No platform selected in **Show platforms** (loaded results only).")
    elif not len(view_df):
        st.info("No loaded videos match — clear the result filters or search again "
                "with different filters.")
    else:
        t1, t2, t3 = st.columns([1.4, 1.4, 3], vertical_alignment="center")
        with t1:
            copy_ui.copy_button(view_links, label=f"📋 Copy all links ({len(view_links)})")
        with t2:
            copy_ui.open_button(view_links, label=f"↗ Open all ({len(view_links)})")
        with t3:
            st.caption("Copy gives one URL per line. More than 6 links open in a "
                       "single link-sheet tab, because browsers block the rest.")

        if st.session_state.get("view", "🖼 Gallery").startswith("🖼"):
            gallery(view_df)
        else:
            shown = view_df.reset_index(drop=True)
            event = st.dataframe(
                shown[["platform_name", "title", "author", "views", "duration",
                       "published", "url"]],
                width="stretch", height=520, hide_index=True,
                on_select="rerun", selection_mode="multi-row", key="pick",
                column_config={
                    "platform_name": st.column_config.TextColumn("Platform", width="small"),
                    "title": st.column_config.TextColumn("Title", width="large"),
                    "views": st.column_config.NumberColumn("Views", format="%d"),
                    "duration": st.column_config.TextColumn("Duration", width="small"),
                    "published": st.column_config.TextColumn("Uploaded", width="small"),
                    "url": st.column_config.LinkColumn("URL", width="medium"),
                },
            )
            picked_rows = [i for i in (getattr(event.selection, "rows", None) or [])
                           if 0 <= i < len(shown)]
            if picked_rows:
                picked = shown.iloc[picked_rows].to_dict("records")
                s1, s2, s3 = st.columns([1.4, 1.4, 3], vertical_alignment="center")
                with s1:
                    copy_ui.copy_button(
                        picked, label=f"📋 Copy selected ({len(picked)})")
                with s2:
                    copy_ui.open_button(
                        picked, label=f"↗ Open selected ({len(picked)})")
                with s3:
                    st.caption("Selected rows only — tick rows in the table to change.")
            else:
                st.caption("Tip: select rows in the table to copy or open just those.")

    st.subheader("Export")
    export = view_df[["platform_name", "title", "author", "views", "duration",
                      "published", "url"]].rename(columns={"platform_name": "platform"})
    e1, e2, e3 = st.columns(3)
    e1.download_button("⬇️ CSV", export.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{kw}_all_platforms.csv", mime="text/csv",
                       width="stretch")
    e2.download_button("⬇️ JSON",
                       json.dumps(export.to_dict("records"), ensure_ascii=False,
                                  indent=2, default=str),
                       file_name=f"{kw}_all_platforms.json", mime="application/json",
                       width="stretch")
    e3.download_button(
        "⬇️ URLs (.txt)",
        "\n".join(f"{r['platform_name']}\t{r['url']}" for _, r in view_df.iterrows()),
        file_name=f"{kw}_urls.txt", mime="text/plain", width="stretch",
    )
else:
    st.info("Enter a keyword, pick platforms and filters, then hit **Search all**. "
            "Filters are sent to the platforms themselves — not applied to a single "
            "downloaded page.")
