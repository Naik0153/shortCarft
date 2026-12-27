import asyncio
import hashlib
import html as html_lib
import ipaddress
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
import yt_dlp

from cache_service import cache_get_json, cache_set_json, make_cache_key

BASE_DIR = Path(__file__).resolve().parent
BIN_DIR = BASE_DIR / "bin"
DOWNLOADS_DIR = BASE_DIR / "cache" / "downloads"
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)

FFMPEG_EXE = str(BIN_DIR / "ffmpeg.exe") if (BIN_DIR / "ffmpeg.exe").exists() else "ffmpeg"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

PLATFORM_META = {
    "reddit": {"label": "Reddit", "domains": ("reddit.com", "redd.it", "v.redd.it", "i.redd.it")},
    "instagram": {"label": "Instagram", "domains": ("instagram.com", "instagr.am")},
    "pinterest": {"label": "Pinterest", "domains": ("pinterest.com", "pin.it", "pinterest.co.uk", "pinterest.ca", "pinterest.in")},
    "redgifs": {"label": "RedGifs", "domains": ("redgifs.com",)},
    "imgur": {"label": "Imgur", "domains": ("imgur.com", "i.imgur.com")},
    "giphy": {"label": "Giphy", "domains": ("giphy.com", "gph.is", "media.giphy.com", "i.giphy.com")},
    "streamable": {"label": "Streamable", "domains": ("streamable.com",)},
    "suno": {"label": "Suno AI", "domains": ("suno.com", "suno.ai", "cdn1.suno.ai", "cdn2.suno.ai")},
}


def detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower().lstrip("www.")
    for key, info in PLATFORM_META.items():
        if any(host == d or host.endswith("." + d) for d in info["domains"]):
            return key
    if "youtube.com" in host or "youtu.be" in host:
        return "youtube"
    return "web"


def _validate_public_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("Please paste a valid link first.")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Invalid URL. Please enter an http:// or https:// link.")
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        raise ValueError("Private or local network URLs are not allowed.")
    try:
        for res in socket.getaddrinfo(host, None):
            ip_str = res[4][0].split("%")[0]
            ip_obj = ipaddress.ip_address(ip_str)
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
                raise ValueError("Private or restricted IP addresses are not allowed.")
    except socket.gaierror:
        raise ValueError("Could not resolve that domain name. Check the link and try again.")
    return url


def _safe_slug(text: str, fallback: str = "shortcraft_media") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", (text or "").strip()).strip("_")
    return cleaned[:48] or fallback


def _base_ydl_opts(capture_logger: Optional[Any] = None) -> dict:
    from youtube_service import build_yt_dlp_base_opts

    return build_yt_dlp_base_opts(
        capture_logger=capture_logger,
        extra={
            "ffmpeg_location": str(BIN_DIR) if BIN_DIR.exists() else None,
            "merge_output_format": "mp4",
            "overwrites": True,
            "concurrent_fragment_downloads": 4,
        },
    )


def _extract_meta_tags(html_text: str) -> Dict[str, List[str]]:
    tags: Dict[str, List[str]] = {}
    for m in re.finditer(r"<meta\s+([^>]+)>", html_text, re.I):
        attrs = m.group(1)
        key_m = re.search(r'(?:property|name)\s*=\s*["\']([^"\']+)["\']', attrs, re.I)
        val_m = re.search(r'content\s*=\s*["\']([^"\']*)["\']', attrs, re.I)
        if key_m and val_m:
            k = key_m.group(1).lower().strip()
            v = html_lib.unescape(val_m.group(1).strip())
            if v:
                tags.setdefault(k, []).append(v)
    return tags


def _build_video_formats(info: dict, include_audio_gif: bool = True) -> List[Dict[str, Any]]:
    fmts = info.get("formats") or []
    heights = sorted(
        {
            int(f["height"])
            for f in fmts
            if isinstance(f.get("height"), (int, float))
            and f.get("height", 0) >= 240
            and f.get("vcodec") not in (None, "none")
        },
        reverse=True,
    )
    out: List[Dict[str, Any]] = []
    if heights:
        top_h = heights[0]
        out.append({
            "id": "mp4_best",
            "label": f"Best HD MP4 ({top_h}p · Video + Audio)",
            "kind": "video",
            "ext": "mp4",
            "quality": f"{top_h}p",
        })
        for h in heights[1:]:
            if h in (1080, 720, 480, 360) and len(out) < 4:
                out.append({
                    "id": f"mp4_{h}",
                    "label": f"{h}p MP4 (Video + Audio)",
                    "kind": "video",
                    "ext": "mp4",
                    "quality": f"{h}p",
                })
    else:
        out.append({
            "id": "mp4_best",
            "label": "Download Video (MP4 + Audio)",
            "kind": "video",
            "ext": "mp4",
            "quality": "HD MP4",
        })

    if include_audio_gif:
        out.append({
            "id": "mp3",
            "label": "Download Audio Only (MP3)",
            "kind": "audio",
            "ext": "mp3",
            "quality": "MP3 Audio",
        })
        out.append({
            "id": "gif",
            "label": "Save / Convert to GIF",
            "kind": "gif",
            "ext": "gif",
            "quality": "Animated GIF",
        })
    return out


def _cleanup_old_downloads(max_age_seconds: int = 3600) -> None:
    """Auto-delete expired temporary files from DOWNLOADS_DIR."""
    now = time.time()
    try:
        for p in DOWNLOADS_DIR.iterdir():
            if not p.is_file():
                continue
            try:
                if (now - p.stat().st_mtime) > max_age_seconds:
                    p.unlink(missing_ok=True)
            except Exception:
                continue
    except Exception:
        pass


def _resolve_vreddit_audio_url(client: httpx.Client, video_url: str, dash_url: Optional[str] = None) -> Optional[str]:
    """Resolve the matching v.redd.it audio stream URL from DASHPlaylist.mpd or standard audio paths."""
    base = video_url.split("?")[0].rsplit("/", 1)[0]
    if dash_url:
        try:
            dr = client.get(html_lib.unescape(dash_url), timeout=8.0)
            if dr.status_code == 200 and dr.text:
                m_aud = re.search(r"<BaseURL>([^<]*(?:AUDIO|audio)[^<]*\.mp4)</BaseURL>", dr.text)
                if m_aud:
                    return f"{base}/{m_aud.group(1).lstrip('/')}"
        except Exception:
            pass
    for cand in ("DASH_AUDIO_128.mp4", "DASH_AUDIO_64.mp4", "DASH_audio.mp4", "audio"):
        cand_url = f"{base}/{cand}"
        try:
            hr = client.head(cand_url, timeout=5.0)
            if hr.status_code == 200:
                return cand_url
        except Exception:
            continue
    return None


def _inspect_reddit_json_sync(url: str) -> Optional[Dict[str, Any]]:
    headers = {
        **BROWSER_HEADERS,
        "User-Agent": "web:shortcraft-downloader:v1.0 (by /u/shortcraft)",
        "Accept": "application/json",
    }
    with httpx.Client(follow_redirects=True, timeout=15.0, headers=headers) as client:
        resp = client.get(url)
        final_url = str(resp.url).split("?")[0].rstrip("/")

        post: Optional[Dict[str, Any]] = None
        m_id = re.search(r"/comments/([a-z0-9]+)", final_url, re.I)
        candidates: List[str] = []
        if not final_url.endswith(".json"):
            candidates.append(f"{final_url}.json?raw_json=1")
            candidates.append(f"{final_url.replace('www.reddit.com', 'old.reddit.com')}.json?raw_json=1")
        else:
            candidates.append(final_url)
        if m_id:
            candidates.append(f"https://api.reddit.com/api/info/?id=t3_{m_id.group(1)}&raw_json=1")

        for j_url in candidates:
            try:
                jr = client.get(j_url)
                if jr.status_code != 200:
                    continue
                payload = jr.json()
                if isinstance(payload, list) and payload:
                    children = payload[0].get("data", {}).get("children", [])
                    if children:
                        post = children[0].get("data", {})
                        break
                elif isinstance(payload, dict):
                    children = payload.get("data", {}).get("children", [])
                    if children:
                        post = children[0].get("data", {})
                        break
            except Exception:
                continue

        if not post:
            return None

        title = post.get("title") or "Reddit Media"
        author = f"u/{post.get('author')}" if post.get("author") else "Reddit"
        thumb = post.get("thumbnail") if str(post.get("thumbnail", "")).startswith("http") else ""

        images: List[Dict[str, Any]] = []
        formats: List[Dict[str, Any]] = []
        media_type = "image"

        # Multi-image / GIF gallery
        if post.get("is_gallery") and isinstance(post.get("media_metadata"), dict):
            meta = post["media_metadata"]
            items = (post.get("gallery_data") or {}).get("items") or [{"media_id": k} for k in meta.keys()]
            for idx, it in enumerate(items, 1):
                mid = it.get("media_id")
                m = meta.get(mid) or {}
                s = m.get("s") or {}
                img_url = s.get("u") or s.get("gif") or s.get("mp4")
                if not img_url:
                    continue
                img_url = html_lib.unescape(img_url)
                ext = "gif" if s.get("gif") else ("mp4" if s.get("mp4") else "jpg")
                images.append({"index": idx, "url": img_url, "label": f"Item #{idx} ({ext.upper()})", "ext": ext})
            if images:
                media_type = "gallery"
                if not thumb:
                    thumb = images[0]["url"]

        # Single image post
        dest_url = post.get("url_overridden_by_dest") or post.get("url") or ""
        if not images and re.search(r"\.(jpg|jpeg|png|webp|gif)(\?.*)?$", dest_url, re.I):
            ext = re.search(r"\.(jpg|jpeg|png|webp|gif)", dest_url, re.I).group(1).lower()
            images.append({"index": 1, "url": dest_url, "label": f"Original {ext.upper()}", "ext": ext})
            media_type = "gif" if ext == "gif" else "image"
            if ext == "gif":
                formats.append({"id": "gif", "label": "Download Animated GIF", "kind": "gif", "ext": "gif", "quality": "Original GIF", "direct_url": dest_url})
            thumb = thumb or dest_url

        # Reddit video (including crossposts)
        secure_media = post.get("secure_media") or post.get("media") or {}
        rv = secure_media.get("reddit_video")
        if not rv and isinstance(post.get("crosspost_parent_list"), list) and post["crosspost_parent_list"]:
            xp = post["crosspost_parent_list"][0] or {}
            rv = (xp.get("secure_media") or xp.get("media") or {}).get("reddit_video")

        if rv and rv.get("fallback_url"):
            video_url = html_lib.unescape(rv["fallback_url"])
            media_type = "gif" if rv.get("is_gif") else "video"
            h = int(rv.get("height") or 720)
            formats = [
                {"id": "mp4_best", "label": f"Best HD MP4 ({h}p · Video + Audio)", "kind": "video", "ext": "mp4", "quality": f"{h}p", "direct_url": video_url},
                {"id": "mp4_720" if h > 720 else "mp4_480", "label": f"{'720p' if h > 720 else '480p'} MP4", "kind": "video", "ext": "mp4", "quality": "720p" if h > 720 else "480p", "direct_url": video_url},
                {"id": "mp3", "label": "Download Audio Only (MP3)", "kind": "audio", "ext": "mp3", "quality": "MP3 Audio", "direct_url": video_url},
                {"id": "gif", "label": "Convert to GIF", "kind": "gif", "ext": "gif", "quality": "Animated GIF", "direct_url": video_url},
            ]

        if formats or images:
            return {
                "platform": "reddit",
                "platform_label": "Reddit",
                "url": final_url,
                "title": title,
                "author": author,
                "thumbnail": thumb,
                "duration": float(rv.get("duration") or 0) if rv else 0.0,
                "media_type": media_type,
                "formats": formats,
                "images": images,
            }
    return None


def _inspect_giphy_sync(url: str) -> Optional[Dict[str, Any]]:
    m = re.search(r"(?:/gifs/(?:[^/]+-)?|/media/|giphy\.com/embed/)([A-Za-z0-9]+)", url)
    gid = m.group(1) if m else None
    title = "Giphy Animation"
    thumb = ""
    mp4_url = f"https://i.giphy.com/media/{gid}/giphy.mp4" if gid else ""
    gif_url = f"https://i.giphy.com/media/{gid}/giphy.gif" if gid else ""

    try:
        with httpx.Client(follow_redirects=True, timeout=4.0 if gid else 8.0, headers=BROWSER_HEADERS) as client:
            r = client.get(url)
            if r.status_code == 200:
                tags = _extract_meta_tags(r.text)
                title = (tags.get("og:title") or [title])[0]
                if tags.get("og:video"):
                    mp4_url = tags["og:video"][0]
                if tags.get("og:image"):
                    thumb = tags["og:image"][0]
                    if ".gif" in thumb.lower():
                        gif_url = thumb
    except Exception:
        pass

    if not mp4_url and not gif_url:
        return None
    formats = []
    if mp4_url:
        formats.append({"id": "mp4_best", "label": "Download MP4 Video", "kind": "video", "ext": "mp4", "quality": "HD MP4", "direct_url": mp4_url})
    if gif_url:
        formats.append({"id": "gif", "label": "Download Original GIF", "kind": "gif", "ext": "gif", "quality": "Original GIF", "direct_url": gif_url})
    return {
        "platform": "giphy",
        "platform_label": "Giphy",
        "url": url,
        "title": title,
        "author": "Giphy",
        "thumbnail": thumb or gif_url,
        "duration": 0.0,
        "media_type": "gif",
        "formats": formats,
        "images": [{"index": 1, "url": gif_url or thumb, "label": "Original GIF", "ext": "gif"}] if (gif_url or thumb) else [],
    }


def _inspect_suno_sync(url: str) -> Optional[Dict[str, Any]]:
    song_m = re.search(r"/song/([0-9a-fA-F-]{36})", url)
    sid = song_m.group(1) if song_m else None
    title = "Suno AI Track"
    author = "Suno AI"
    audio_url = f"https://cdn1.suno.ai/{sid}.mp3" if sid else ""
    video_url = f"https://cdn1.suno.ai/{sid}.mp4" if sid else ""
    thumb = f"https://cdn2.suno.ai/image_{sid}.jpeg" if sid else ""

    try:
        with httpx.Client(follow_redirects=True, timeout=5.0 if sid else 8.0, headers=BROWSER_HEADERS) as client:
            r = client.get(url)
            if r.status_code == 200:
                tags = _extract_meta_tags(r.text)
                if tags.get("og:title"):
                    title = tags["og:title"][0]
                if tags.get("og:audio"):
                    audio_url = tags["og:audio"][0]
                if tags.get("og:video"):
                    video_url = tags["og:video"][0]
                if tags.get("og:image"):
                    thumb = tags["og:image"][0]
    except Exception:
        pass

    if not audio_url and not video_url:
        return None
    formats = []
    if audio_url:
        formats.append({"id": "mp3", "label": "Download Suno AI Audio (MP3)", "kind": "audio", "ext": "mp3", "quality": "High-Quality MP3", "direct_url": audio_url})
    if video_url:
        formats.append({"id": "mp4_best", "label": "Download Suno AI Video (MP4)", "kind": "video", "ext": "mp4", "quality": "MP4 Video", "direct_url": video_url})
    images = [{"index": 1, "url": thumb, "label": "Cover Art", "ext": "jpg"}] if thumb else []
    return {
        "platform": "suno",
        "platform_label": "Suno AI",
        "url": url,
        "title": title,
        "author": author,
        "thumbnail": thumb,
        "duration": 0.0,
        "media_type": "audio",
        "formats": formats,
        "images": images,
    }


def _inspect_media_url_sync(url: str) -> Dict[str, Any]:
    url = _validate_public_url(url)
    platform = detect_platform(url)
    platform_label = PLATFORM_META.get(platform, {}).get("label", "Media")

    # Direct file link (image / mp4 / mp3 / gif)
    if re.search(r"\.(mp4|webm|mov|mp3|m4a|wav|gif|jpg|jpeg|png|webp)(\?.*)?$", url, re.I):
        ext = re.search(r"\.(mp4|webm|mov|mp3|m4a|wav|gif|jpg|jpeg|png|webp)", url, re.I).group(1).lower()
        if ext in ("mp4", "webm", "mov"):
            return {
                "platform": platform,
                "platform_label": platform_label,
                "url": url,
                "title": Path(urlparse(url).path).name or "Video Clip",
                "author": platform_label,
                "thumbnail": "",
                "duration": 0.0,
                "media_type": "video",
                "formats": [
                    {"id": "mp4_best", "label": f"Download {ext.upper()} Video", "kind": "video", "ext": "mp4", "quality": f"Direct {ext.upper()}", "direct_url": url},
                    {"id": "mp3", "label": "Extract Audio (MP3)", "kind": "audio", "ext": "mp3", "quality": "MP3 Audio", "direct_url": url},
                    {"id": "gif", "label": "Convert to GIF", "kind": "gif", "ext": "gif", "quality": "Animated GIF", "direct_url": url},
                ],
                "images": [],
            }
        if ext in ("jpg", "jpeg", "png", "webp"):
            return {
                "platform": platform,
                "platform_label": platform_label,
                "url": url,
                "title": Path(urlparse(url).path).name or "Image Asset",
                "author": platform_label,
                "thumbnail": url,
                "duration": 0.0,
                "media_type": "image",
                "formats": [],
                "images": [{"index": 1, "url": url, "label": f"Original {ext.upper()}", "ext": ext}],
            }
        if ext == "gif":
            return {
                "platform": platform,
                "platform_label": platform_label,
                "url": url,
                "title": Path(urlparse(url).path).name or "GIF Animation",
                "author": platform_label,
                "thumbnail": url,
                "duration": 0.0,
                "media_type": "gif",
                "formats": [{"id": "gif", "label": "Download GIF", "kind": "gif", "ext": "gif", "quality": "Original", "direct_url": url}],
                "images": [{"index": 1, "url": url, "label": "Original GIF", "ext": "gif"}],
            }
        if ext in ("mp3", "m4a", "wav"):
            return {
                "platform": platform,
                "platform_label": platform_label,
                "url": url,
                "title": Path(urlparse(url).path).name or "Audio Track",
                "author": platform_label,
                "thumbnail": "",
                "duration": 0.0,
                "media_type": "audio",
                "formats": [{"id": "mp3", "label": "Download Audio (MP3)", "kind": "audio", "ext": "mp3", "quality": ext.upper(), "direct_url": url}],
                "images": [],
            }

    if platform == "reddit":
        res = _inspect_reddit_json_sync(url)
        if res:
            return res
    elif platform == "giphy":
        res = _inspect_giphy_sync(url)
        if res:
            return res
    elif platform == "suno":
        res = _inspect_suno_sync(url)
        if res:
            return res

    # Universal yt-dlp extraction (Reddit, Instagram, Pinterest, RedGifs, Imgur, Streamable, YouTube)
    ydl_err: Optional[str] = None
    from youtube_service import YouTubeExtractionError, _YtdlpCaptureLogger, classify_yt_error
    cap = _YtdlpCaptureLogger() if platform == "youtube" else None
    try:
        opts = {**_base_ydl_opts(capture_logger=cap), "skip_download": True, "ignoreerrors": platform != "youtube"}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if info:
            entries = [e for e in (info.get("entries") or []) if e] if "entries" in info else [info]
            if entries:
                primary = entries[0]
                title = info.get("title") or primary.get("title") or f"{platform_label} Media"
                author = primary.get("uploader") or primary.get("channel") or platform_label
                thumb = primary.get("thumbnail") or ""
                duration = float(primary.get("duration") or 0.0)
                formats = _build_video_formats(primary)
                images = []
                for idx, ent in enumerate(entries, 1):
                    t_url = ent.get("thumbnail") or ent.get("url")
                    if t_url and re.search(r"\.(jpg|jpeg|png|webp)", t_url, re.I):
                        images.append({"index": idx, "url": t_url, "label": f"Thumbnail / Image #{idx}", "ext": "jpg"})
                return {
                    "platform": platform,
                    "platform_label": platform_label,
                    "url": url,
                    "title": title,
                    "author": author,
                    "thumbnail": thumb,
                    "duration": duration,
                    "media_type": "video",
                    "formats": formats,
                    "images": images,
                }
    except YouTubeExtractionError:
        raise
    except Exception as exc:
        ydl_err = str(exc)
        if platform == "youtube":
            raise classify_yt_error(exc, cap.warnings + cap.errors if cap else None) from exc

    if platform == "youtube":
        raise classify_yt_error(Exception(ydl_err or "YouTube extraction failed"), cap.warnings + cap.errors if cap else None)

    # Fallback: OpenGraph scraping for image/video pins & posts (Pinterest, Instagram, Imgur)
    try:
        with httpx.Client(follow_redirects=True, timeout=12.0, headers=BROWSER_HEADERS) as client:
            r = client.get(url)
            if r.status_code == 200:
                tags = _extract_meta_tags(r.text)
                title = (tags.get("og:title") or tags.get("twitter:title") or [f"{platform_label} Media"])[0]
                videos = tags.get("og:video") or tags.get("og:video:secure_url") or []
                audios = tags.get("og:audio") or []
                imgs = tags.get("og:image") or tags.get("twitter:image") or []
                formats = []
                images = []
                if videos:
                    formats.append({"id": "mp4_best", "label": "Download MP4 Video", "kind": "video", "ext": "mp4", "quality": "HD MP4", "direct_url": videos[0]})
                    formats.append({"id": "mp3", "label": "Extract Audio (MP3)", "kind": "audio", "ext": "mp3", "quality": "MP3 Audio", "direct_url": videos[0]})
                if audios:
                    formats.append({"id": "mp3", "label": "Download Audio (MP3)", "kind": "audio", "ext": "mp3", "quality": "MP3", "direct_url": audios[0]})
                for idx, iu in enumerate(dict.fromkeys(imgs), 1):
                    images.append({"index": idx, "url": iu, "label": f"Image #{idx}", "ext": "jpg"})
                if formats or images:
                    return {
                        "platform": platform,
                        "platform_label": platform_label,
                        "url": url,
                        "title": title,
                        "author": platform_label,
                        "thumbnail": imgs[0] if imgs else "",
                        "duration": 0.0,
                        "media_type": "video" if formats else "image",
                        "formats": formats,
                        "images": images,
                    }
    except Exception:
        pass

    raise ValueError(
        ydl_err or f"Could not find downloadable public media at this {platform_label} URL. Make sure the post is public."
    )


async def inspect_media_url(url: str) -> Dict[str, Any]:
    ck = make_cache_key("dl_inspect", url.strip())
    cached = cache_get_json(ck)
    if cached:
        return cached
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, _inspect_media_url_sync, url)
    cache_set_json(ck, result, ttl_seconds=300)
    return result


def _download_direct_asset_sync(asset_url: str, out_path: Path, referer: Optional[str] = None) -> Path:
    safe_url = _validate_public_url(asset_url)
    headers = dict(BROWSER_HEADERS)
    if referer:
        headers["Referer"] = referer
    with httpx.Client(follow_redirects=True, timeout=45.0, headers=headers) as client:
        with client.stream("GET", safe_url) as r:
            if r.status_code >= 400:
                raise ValueError(f"Remote host returned HTTP {r.status_code} while downloading asset.")
            with open(out_path, "wb") as f:
                for chunk in r.iter_bytes(65536):
                    f.write(chunk)
    if not out_path.exists() or out_path.stat().st_size < 512:
        out_path.unlink(missing_ok=True)
        raise ValueError("Downloaded file was empty.")
    return out_path


def _prepare_media_file_sync(
    url: str,
    format_id: str,
    title: str = "shortcraft_media",
    direct_url: Optional[str] = None,
) -> Dict[str, str]:
    _cleanup_old_downloads()
    url = _validate_public_url(url)
    fmt_clean = (format_id or "").strip().lower()
    if not re.fullmatch(r"(mp3|gif|image|mp4_best|mp4_\d{3,4})", fmt_clean):
        raise ValueError("Unsupported format requested. Choose MP4, MP3, GIF, or Image.")
    format_id = fmt_clean
    slug = _safe_slug(title)
    key_hash = hashlib.sha256(f"{url}|{format_id}|{direct_url or ''}".encode("utf-8")).hexdigest()[:10]

    # Dual-stream v.redd.it fetcher + FFmpeg merger (video + audio -> single MP4/MP3)
    if direct_url and "v.redd.it" in direct_url.lower():
        target_ext = "mp3" if format_id == "mp3" else ("gif" if format_id == "gif" else "mp4")
        final_filename = f"{slug}_{format_id}_{key_hash}.{target_ext}"
        final_path = DOWNLOADS_DIR / final_filename
        if final_path.exists() and final_path.stat().st_size > 1024:
            return {"filename": final_filename, "download_url": f"/api/downloader/files/{final_filename}?download=1", "ext": target_ext}

        vid_tmp = DOWNLOADS_DIR / f"vr_vid_{key_hash}.mp4"
        aud_tmp = DOWNLOADS_DIR / f"vr_aud_{key_hash}.mp4"
        try:
            _download_direct_asset_sync(direct_url, vid_tmp, referer=url)
            with httpx.Client(follow_redirects=True, timeout=10.0, headers=BROWSER_HEADERS) as client:
                aud_url = _resolve_vreddit_audio_url(client, direct_url)
            has_aud = False
            if aud_url:
                try:
                    _download_direct_asset_sync(aud_url, aud_tmp, referer=url)
                    has_aud = True
                except Exception:
                    has_aud = False

            if format_id == "mp3":
                if not has_aud:
                    raise ValueError("This Reddit video has no audio track to extract.")
                proc = subprocess.run(
                    [FFMPEG_EXE, "-y", "-i", str(aud_tmp), "-vn", "-c:a", "libmp3lame", "-q:a", "2", str(final_path)],
                    capture_output=True, text=True, timeout=120,
                )
                if proc.returncode != 0:
                    raise ValueError("MP3 extraction failed.")
            elif format_id == "gif":
                proc = subprocess.run(
                    [
                        FFMPEG_EXE, "-y", "-t", "20", "-i", str(vid_tmp),
                        "-vf", "fps=15,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
                        str(final_path),
                    ],
                    capture_output=True, text=True, timeout=120,
                )
                if proc.returncode != 0:
                    raise ValueError("GIF conversion failed.")
            else:
                if has_aud:
                    proc = subprocess.run(
                        [
                            FFMPEG_EXE, "-y", "-i", str(vid_tmp), "-i", str(aud_tmp),
                            "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                            "-movflags", "+faststart", "-shortest", str(final_path),
                        ],
                        capture_output=True, text=True, timeout=180,
                    )
                    if proc.returncode != 0:
                        raise ValueError("FFmpeg stream merge failed.")
                else:
                    vid_tmp.replace(final_path)
            return {"filename": final_filename, "download_url": f"/api/downloader/files/{final_filename}?download=1", "ext": target_ext}
        except Exception:
            final_path.unlink(missing_ok=True)
            # Fall through to standard yt-dlp path below if direct v.redd.it merge fails
        finally:
            vid_tmp.unlink(missing_ok=True)
            aud_tmp.unlink(missing_ok=True)

    if format_id == "image":
        target_src = direct_url or url
        ext = "jpg"
        m_ext = re.search(r"\.(jpg|jpeg|png|webp|gif)(?:\?|$)", target_src, re.I)
        if m_ext:
            ext = m_ext.group(1).lower()
        filename = f"{slug}_{key_hash}.{ext}"
        out_path = DOWNLOADS_DIR / filename
        if not out_path.exists() or out_path.stat().st_size < 512:
            _download_direct_asset_sync(target_src, out_path, referer=url)
        return {"filename": filename, "download_url": f"/api/downloader/files/{filename}?download=1", "ext": ext}

    # Direct MP3 / MP4 / GIF asset when provided (e.g., Giphy, Suno AI, OpenGraph)
    if direct_url:
        if format_id == "mp3" and direct_url.lower().endswith(".mp3"):
            filename = f"{slug}_{key_hash}.mp3"
            out_path = DOWNLOADS_DIR / filename
            if not out_path.exists() or out_path.stat().st_size < 512:
                _download_direct_asset_sync(direct_url, out_path, referer=url)
            return {"filename": filename, "download_url": f"/api/downloader/files/{filename}?download=1", "ext": "mp3"}
        if format_id == "gif" and ".gif" in direct_url.lower():
            filename = f"{slug}_{key_hash}.gif"
            out_path = DOWNLOADS_DIR / filename
            if not out_path.exists() or out_path.stat().st_size < 512:
                _download_direct_asset_sync(direct_url, out_path, referer=url)
            return {"filename": filename, "download_url": f"/api/downloader/files/{filename}?download=1", "ext": "gif"}
        if format_id.startswith("mp4_") and ".mp4" in direct_url.lower():
            filename = f"{slug}_{key_hash}.mp4"
            out_path = DOWNLOADS_DIR / filename
            if not out_path.exists() or out_path.stat().st_size < 512:
                _download_direct_asset_sync(direct_url, out_path, referer=url)
            return {"filename": filename, "download_url": f"/api/downloader/files/{filename}?download=1", "ext": "mp4"}

    # Video / Audio / GIF conversion via yt-dlp + FFmpeg
    target_ext = "mp3" if format_id == "mp3" else ("gif" if format_id == "gif" else "mp4")
    final_filename = f"{slug}_{format_id}_{key_hash}.{target_ext}"
    final_path = DOWNLOADS_DIR / final_filename
    if final_path.exists() and final_path.stat().st_size > 1024:
        return {"filename": final_filename, "download_url": f"/api/downloader/files/{final_filename}?download=1", "ext": target_ext}

    src_tpl = str(DOWNLOADS_DIR / f"src_{key_hash}.%(ext)s")
    height_cap = ""
    if format_id.startswith("mp4_") and format_id[4:].isdigit():
        height_cap = f"[height<={format_id[4:]}]"

    if format_id == "mp3":
        fmt_expr = "ba[ext=m4a]/ba/bv*+ba/b"
    elif format_id == "gif":
        fmt_expr = "bv*[height<=720][ext=mp4]/b[height<=720]/b"
    else:
        fmt_expr = f"bv*{height_cap}[ext=mp4]+ba[ext=m4a]/bv*{height_cap}+ba/b{height_cap}[ext=mp4]/b"

    opts = {**_base_ydl_opts(), "outtmpl": src_tpl, "format": fmt_expr}
    if direct_url and format_id in ("mp3", "gif"):
        # Download direct video file first if yt-dlp URL is OG-only
        src_path = DOWNLOADS_DIR / f"src_{key_hash}.mp4"
        if not src_path.exists() or src_path.stat().st_size < 1024:
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
            except Exception:
                _download_direct_asset_sync(direct_url, src_path, referer=url)
    else:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
        except Exception as exc:
            for leftover in DOWNLOADS_DIR.glob(f"src_{key_hash}.*"):
                leftover.unlink(missing_ok=True)
            if detect_platform(url) == "youtube":
                from youtube_service import classify_yt_error
                raise classify_yt_error(exc) from exc
            raise

    candidates = [
        p for p in DOWNLOADS_DIR.glob(f"src_{key_hash}.*")
        if not p.name.endswith(".part") and p.stat().st_size > 1024
    ]
    if not candidates:
        raise ValueError("Could not download source stream from that URL.")
    src_file = candidates[0]

    try:
        if format_id == "mp3":
            proc = subprocess.run(
                [FFMPEG_EXE, "-y", "-i", str(src_file), "-vn", "-c:a", "libmp3lame", "-q:a", "2", str(final_path)],
                capture_output=True, text=True, timeout=120,
            )
            if proc.returncode != 0:
                raise ValueError(f"MP3 extraction failed: {proc.stderr[-300:]}")
        elif format_id == "gif":
            proc = subprocess.run(
                [
                    FFMPEG_EXE, "-y", "-t", "20", "-i", str(src_file),
                    "-vf", "fps=15,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
                    str(final_path),
                ],
                capture_output=True, text=True, timeout=120,
            )
            if proc.returncode != 0:
                raise ValueError(f"GIF conversion failed: {proc.stderr[-300:]}")
        else:
            if src_file.suffix.lower() == ".mp4":
                src_file.replace(final_path)
            else:
                proc = subprocess.run(
                    [FFMPEG_EXE, "-y", "-i", str(src_file), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-movflags", "+faststart", str(final_path)],
                    capture_output=True, text=True, timeout=180,
                )
                if proc.returncode != 0:
                    raise ValueError(f"MP4 conversion failed: {proc.stderr[-300:]}")
    finally:
        for leftover in DOWNLOADS_DIR.glob(f"src_{key_hash}.*"):
            leftover.unlink(missing_ok=True)

    return {"filename": final_filename, "download_url": f"/api/downloader/files/{final_filename}?download=1", "ext": target_ext}


async def prepare_media_file(
    url: str,
    format_id: str,
    title: str = "shortcraft_media",
    direct_url: Optional[str] = None,
) -> Dict[str, str]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _prepare_media_file_sync, url, format_id, title, direct_url)
