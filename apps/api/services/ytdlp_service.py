import re
import shutil
import urllib.parse
import socket
import ipaddress
from typing import Dict, Any, List, Optional, Tuple
import yt_dlp
from schemas.inspect import InspectResponse, VideoStreamHeight, AudioStreamInfo, SubtitleInfo, ChapterInfo, FriendlyError
from app.config import settings


def _has_ipv4_connectivity() -> bool:
    """Return True if an IPv4 outbound socket can be bound (avoids IPv6/IPv4 mismatch on YouTube ip= tokens)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("0.0.0.0", 0))
            return True
    except OSError:
        return False


def build_ytdlp_runtime_opts() -> Dict[str, Any]:
    """
    Build runtime options for yt-dlp so YouTube EJS signature challenges and
    player retries work reliably across local Windows, Linux Docker, and Vercel containers.
    """
    runtimes: Dict[str, Dict[str, str]] = {}
    for key, binary in (("deno", "deno"), ("node", "node"), ("bun", "bun"), ("qjs", "qjs")):
        exe_path = shutil.which(binary)
        if exe_path:
            runtimes[key] = {"path": exe_path}

    opts: Dict[str, Any] = {
        "retries": 3,
        "fragment_retries": 3,
        "extractor_retries": 2,
    }
    if not settings.YOUTUBE_PROXY and _has_ipv4_connectivity():
        opts["source_address"] = "0.0.0.0"
    if runtimes:
        opts["js_runtimes"] = runtimes
    return opts

YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be"
}
INSTAGRAM_HOSTS = {
    "instagram.com",
    "www.instagram.com",
    "m.instagram.com",
    "instagr.am",
    "www.instagr.am",
}
ALLOWED_HOSTS = YOUTUBE_HOSTS | INSTAGRAM_HOSTS
ALLOWED_THUMBNAIL_CDN_SUFFIXES = (
    ".cdninstagram.com",
    ".fbcdn.net",
    "cdninstagram.com",
    "fbcdn.net",
    ".ytimg.com",
    ".ggpht.com",
    ".googleusercontent.com",
)
INSTAGRAM_RESERVED_SEGMENTS = {
    "share", "accounts", "explore", "stories", "direct", "api",
    "developer", "legal", "about", "privacy", "terms", "reels", "audio",
}
INSTAGRAM_PATH_RE = re.compile(
    r'^/(?:([A-Za-z0-9._]{1,30})/)?(reel|reels|p|tv)/([A-Za-z0-9_-]{5,64})(?:/embed/?|/?)$'
)


def is_instagram_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
        return (parsed.hostname or "").lower() in INSTAGRAM_HOSTS
    except Exception:
        return False


def normalize_media_title(info: Dict[str, Any], canonical_url: str = "") -> str:
    raw_title = (info.get("title") or "").strip()
    is_ig = is_instagram_url(canonical_url) or "instagram" in (info.get("extractor_key") or "").lower()
    if is_ig and (not raw_title or raw_title.lower().startswith("video by ")):
        desc = (info.get("description") or "").strip()
        if desc:
            for line in desc.splitlines():
                clean_line = re.sub(r'\s+', ' ', line).strip()
                if clean_line and not clean_line.startswith("#"):
                    return clean_line[:85]
            first = re.sub(r'\s+', ' ', desc).strip()
            if first:
                return first[:85]
    return raw_title or ("Instagram Reel" if is_ig else "Untitled Video")


def normalize_eff_height(width: Optional[int], height: Optional[int]) -> Optional[int]:
    if width and height and height > width:
        return min(width, height)
    return height or width


def format_headers_for_ffmpeg(headers: Optional[Dict[str, Any]]) -> str:
    if not headers or not isinstance(headers, dict):
        return ""
    lines = []
    for k, v in headers.items():
        ks = str(k).replace("\r", "").replace("\n", "").strip()
        vs = str(v).replace("\r", "").replace("\n", "").strip()
        if ks and vs:
            lines.append(f"{ks}: {vs}")
    return ("\r\n".join(lines) + "\r\n") if lines else ""


def probe_stream_media_info(stream_url: str, headers: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Use ffprobe to inspect duration and dimensions when extractors (e.g. Instagram) omit them."""
    import json
    import shutil
    import subprocess

    result: Dict[str, Any] = {"duration": 0, "width": None, "height": None, "vcodec": None, "acodec": None}
    if not stream_url or not stream_url.startswith(("http://", "https://")) or not shutil.which("ffprobe"):
        return result
    cmd = ["ffprobe", "-v", "error"]
    h_str = format_headers_for_ffmpeg(headers)
    if h_str:
        cmd.extend(["-headers", h_str])
    cmd.extend([
        "-show_entries", "stream=codec_type,codec_name,width,height:format=duration",
        "-of", "json",
        stream_url,
    ])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        if proc.returncode != 0 or not proc.stdout.strip():
            return result
        data = json.loads(proc.stdout)
        fmt = data.get("format") or {}
        if fmt.get("duration"):
            try:
                dur_f = float(fmt["duration"])
                if dur_f > 0.1:
                    result["duration"] = max(1, int(round(dur_f)))
            except Exception:
                pass
        for s in data.get("streams") or []:
            ctype = s.get("codec_type")
            if ctype == "video" and not result["vcodec"]:
                result["vcodec"] = s.get("codec_name")
                result["width"] = s.get("width")
                result["height"] = s.get("height")
            elif ctype == "audio" and not result["acodec"]:
                result["acodec"] = s.get("codec_name")
    except Exception:
        pass
    return result


def probe_stream_duration(stream_url: str, headers: Optional[Dict[str, Any]] = None) -> int:
    return int(probe_stream_media_info(stream_url, headers=headers).get("duration") or 0)


def build_ytdlp_platform_opts(url: str, base_opts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    opts: Dict[str, Any] = {
        **build_ytdlp_runtime_opts(),
        **(base_opts or {}),
    }
    if is_instagram_url(url):
        ig_proxy = getattr(settings, "INSTAGRAM_PROXY", "") or settings.YOUTUBE_PROXY
        ig_cookies = getattr(settings, "INSTAGRAM_COOKIES_FILE", "") or settings.YOUTUBE_COOKIES_FILE
        if ig_proxy:
            opts["proxy"] = ig_proxy
        if ig_cookies and os.path.exists(ig_cookies):
            opts["cookiefile"] = ig_cookies
        opts.setdefault("http_headers", {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        })
    else:
        if settings.YOUTUBE_PROXY:
            opts["proxy"] = settings.YOUTUBE_PROXY
        if settings.YOUTUBE_COOKIES_FILE:
            opts["cookiefile"] = settings.YOUTUBE_COOKIES_FILE
    return opts


def is_allowed_thumbnail_cdn_url(thumb_url: str) -> bool:
    if not thumb_url or len(thumb_url) > 4096:
        return False
    try:
        parsed = urllib.parse.urlparse(thumb_url.strip())
    except Exception:
        return False
    if parsed.scheme != "https" or "@" in parsed.netloc or parsed.username or parsed.password:
        return False
    if parsed.port and parsed.port != 443:
        return False
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return False
    if not any(hostname == sfx.lstrip(".") or hostname.endswith(sfx) for sfx in ALLOWED_THUMBNAIL_CDN_SUFFIXES):
        return False
    try:
        addr_info = socket.getaddrinfo(hostname, None)
        for _, _, _, _, sockaddr in addr_info:
            if is_private_or_restricted_ip(sockaddr[0]):
                return False
    except Exception:
        return False
    return True


def proxy_thumbnail_if_needed(thumb_url: str) -> str:
    if not thumb_url:
        return ""
    try:
        host = (urllib.parse.urlparse(thumb_url.strip()).hostname or "").lower()
        if host.endswith("cdninstagram.com") or host.endswith("fbcdn.net"):
            return f"/api/v1/thumbnail-proxy?url={urllib.parse.quote(thumb_url, safe='')}"
    except Exception:
        pass
    return thumb_url


def make_smart_format_selector(target_h: int, mode: str = "video", container: str = "mp4"):
    """
    Returns a yt-dlp callable format selector that handles both landscape 16:9 YouTube DASH
    and portrait 9:16 Reels / progressive muxed MP4 streams accurately.
    """
    tol = max(45, int(target_h * 0.10))
    effective_cap = target_h + tol

    def _eff_res(f: Dict[str, Any]) -> int:
        w = f.get("width") or 0
        h = f.get("height") or 0
        if not w and not h:
            return 0
        return min(w, h) if (w and h and h > w) else (h or w)

    def _select_formats(ctx: Dict[str, Any]):
        formats = ctx.get("formats") or []
        v_only = [
            f for f in formats
            if f.get("url") and f.get("vcodec") and f.get("vcodec") != "none"
            and (not f.get("acodec") or f.get("acodec") == "none")
            and _eff_res(f) > 0
        ]
        a_only = [
            f for f in formats
            if f.get("url") and f.get("acodec") and f.get("acodec") != "none"
            and (not f.get("vcodec") or f.get("vcodec") == "none")
        ]
        muxed = [
            f for f in formats
            if f.get("url") and f not in v_only and f not in a_only
            and f.get("ext") in ("mp4", "webm", "mov", "mkv")
            and f.get("vcodec") != "none"
        ]

        # Order audio-only preference by requested container
        def _audio_key(f: Dict[str, Any]):
            ext_pref = 1 if (
                (container == "webm" and f.get("ext") == "webm")
                or (container != "webm" and f.get("ext") in ("m4a", "mp4"))
            ) else 0
            return (ext_pref, float(f.get("abr") or f.get("tbr") or 0))

        best_a = max(a_only, key=_audio_key, default=None)

        def _video_key(f: Dict[str, Any]):
            ext_pref = 1 if f.get("ext") == container else 0
            return (_eff_res(f), ext_pref, float(f.get("tbr") or f.get("vbr") or 0))

        fitting_v = [f for f in v_only if _eff_res(f) <= effective_cap]
        if not fitting_v and v_only:
            fitting_v = [min(v_only, key=_eff_res)]

        if fitting_v:
            best_v = max(fitting_v, key=_video_key)
            if mode == "video_only":
                yield {
                    "requested_formats": [best_v],
                    "format_id": str(best_v.get("format_id")),
                    "ext": best_v.get("ext") or container,
                }
                return
            if best_a:
                yield {
                    "requested_formats": [best_v, best_a],
                    "format_id": f"{best_v.get('format_id')}+{best_a.get('format_id')}",
                    "ext": container if (best_v.get("ext") == container and best_a.get("ext") in (container, "m4a")) else (best_v.get("ext") or "mp4"),
                    "protocol": f"{best_v.get('protocol', 'https')}+{best_a.get('protocol', 'https')}",
                }
                return

        if muxed:
            fitting_m = [f for f in muxed if _eff_res(f) <= effective_cap or _eff_res(f) == 0]
            pool_m = fitting_m or muxed
            best_m = max(pool_m, key=lambda f: (_eff_res(f), 1 if f.get("ext") == container else 0, float(f.get("tbr") or 0)))
            yield best_m
            return

        if fitting_v:
            best_v = max(fitting_v, key=_video_key)
            yield best_v

    return _select_formats

def is_private_or_restricted_ip(ip_str: str) -> bool:
    """Check if an IP address belongs to loopback, private, link-local, multicast, or cloud metadata."""
    try:
        ip = ipaddress.ip_address(ip_str)
        if ip_str == "169.254.169.254":
            return True
        return (
            ip.is_private or
            ip.is_loopback or
            ip.is_link_local or
            ip.is_multicast or
            ip.is_reserved or
            ip.is_unspecified
        )
    except ValueError:
        return True

STANDARD_HEIGHTS = [2160, 1440, 1080, 720, 480, 360, 240, 144]

class SubtitleQuietLogger:
    """Quiet logger for yt-dlp that intercepts and silences non-fatal subtitle rate limits (429) and network blips."""
    def debug(self, msg: str) -> None:
        pass
    def warning(self, msg: str) -> None:
        pass
    def error(self, msg: str) -> None:
        lowered = str(msg).lower()
        if "subtitle" in lowered or "429" in lowered or "too many requests" in lowered:
            return

FRIENDLY_ERRORS: Dict[str, Dict[str, str]] = {
    "invalid-url": {
        "title": "Invalid Media URL",
        "explanation": "The link provided is not a supported YouTube or Instagram Reel URL.",
        "suggestedAction": "Check the link format and paste a standard YouTube, Shorts, Music, or Instagram Reel link."
    },
    "private": {
        "title": "Private Video",
        "explanation": "This video is marked private by the owner and cannot be accessed.",
        "suggestedAction": "Ensure the video permissions are set to public or unlisted."
    },
    "members-only": {
        "title": "Members-Only Content",
        "explanation": "This video is restricted to paid channel members.",
        "suggestedAction": "Only publicly accessible videos can be processed."
    },
    "age-restricted": {
        "title": "Age-Restricted Content",
        "explanation": "This video requires YouTube account verification due to age gating.",
        "suggestedAction": "Try an un-gated public video or use an unrestricted link."
    },
    "region-blocked": {
        "title": "Region-Restricted Video",
        "explanation": "The uploader has restricted viewing in our server's geographical region.",
        "suggestedAction": "Check if an alternative upload or mirror is available."
    },
    "removed": {
        "title": "Video Unavailable",
        "explanation": "This video has been deleted, taken down, or made unavailable.",
        "suggestedAction": "Please verify that the video still exists on YouTube."
    },
    "live-or-premiere": {
        "title": "Live Stream / Premiere",
        "explanation": "Active live streams and scheduled upcoming premieres cannot be processed.",
        "suggestedAction": "Wait until the live broadcast concludes and the VOD archive is published."
    },
    "too-long": {
        "title": "Duration Limit Exceeded",
        "explanation": f"Video exceeds the maximum supported duration of {settings.MAX_DURATION_SECONDS // 3600} hours.",
        "suggestedAction": "Please choose a video under 3 hours in length."
    },
    "too-large": {
        "title": "File Size Limit Exceeded",
        "explanation": "The estimated file size exceeds our 2 GB single-job processing limit.",
        "suggestedAction": "Try selecting a lower resolution (e.g. 1080p or 720p) or audio-only."
    },
    "rate-limited": {
        "title": "Temporarily Rate-Limited",
        "explanation": "YouTube is temporarily throttling requests from our worker nodes.",
        "suggestedAction": "Please wait 60 seconds and try again."
    },
    "upstream-changed": {
        "title": "Extractor Upstream Notice",
        "explanation": "YouTube recently altered internal player parameters, affecting this stream.",
        "suggestedAction": "Try again shortly. Our automated yt-dlp updater runs continuously."
    },
    "bot-blocked": {
        "title": "Worker Verification Required",
        "explanation": "YouTube temporarily requested verification for our cloud worker IP.",
        "suggestedAction": "Try another format, enable Trim Segment, or try again shortly."
    }
}

WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
}

def sanitize_filename(name: str, max_length: int = 120) -> str:
    """Bulletproof filename sanitization against path traversal, control chars, and OS reserved names."""
    if not name or not isinstance(name, str):
        return "clipglass_media"

    # 1. Replace null bytes, control chars, path separators, and illegal chars with space
    clean = re.sub(r'[\x00-\x1f\x7f]', ' ', name)
    clean = re.sub(r'[\\/*?:"<>|]', ' ', clean)

    # 2. Collapse multiple whitespace and underscores into single space
    clean = re.sub(r'[\s_]+', ' ', clean).strip(' .')

    # 3. Check for Windows reserved device names
    base_name = clean.split('.')[0].upper()
    if base_name in WINDOWS_RESERVED_NAMES or not clean:
        clean = f"clipglass_{clean}" if clean else "clipglass_media"

    return clean[:max_length].strip(' .') or "clipglass_media"

def validate_youtube_url(url: str) -> Tuple[bool, Optional[str], Optional[FriendlyError]]:
    """Strict URL validation preventing SSRF, userinfo spoofing, open redirects, and internal network scans."""
    if not url or not isinstance(url, str):
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])

    trimmed = url.strip()
    if len(trimmed) > 2048:
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])

    if not trimmed.startswith(("http://", "https://")):
        trimmed = "https://" + trimmed

    try:
        parsed = urllib.parse.urlparse(trimmed)
    except Exception:
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])

    # Strict scheme check
    if parsed.scheme not in ("http", "https"):
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])

    # Prevent userinfo spoofing (e.g. https://youtube.com@evil.com or https://youtube.com:80@attacker.com)
    if "@" in parsed.netloc or parsed.username or parsed.password:
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])

    hostname = (parsed.hostname or "").lower()
    if hostname not in ALLOWED_HOSTS:
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])

    # Strict port check: only ports 80 and 443 permitted
    if parsed.port and parsed.port not in (80, 443):
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])

    # Resolve hostname via DNS and reject any address in private, loopback, or metadata ranges
    try:
        addr_info = socket.getaddrinfo(hostname, None)
        for _, _, _, _, sockaddr in addr_info:
            ip_str = sockaddr[0]
            if is_private_or_restricted_ip(ip_str):
                return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
    except Exception:
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])

    video_id = None
    path = parsed.path

    if hostname in INSTAGRAM_HOSTS:
        match = INSTAGRAM_PATH_RE.match(path or "")
        if not match or ".." in (path or "") or "\\" in (path or ""):
            return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
        username_seg, kind, shortcode = match.group(1), match.group(2).lower(), match.group(3)
        if username_seg and username_seg.lower() in INSTAGRAM_RESERVED_SEGMENTS:
            return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
        if shortcode.lower() in INSTAGRAM_RESERVED_SEGMENTS:
            return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
        canon_kind = "reel" if kind in ("reel", "reels") else kind
        canonical_url = f"https://www.instagram.com/{canon_kind}/{shortcode}/"
        return True, canonical_url, None

    if "youtu.be" in hostname:
        video_id = path.lstrip("/").split("/")[0] if path else None
    elif "/watch" in path:
        query = urllib.parse.parse_qs(parsed.query)
        video_id = query.get("v", [None])[0]
    elif "/shorts/" in path:
        parts = path.split("/shorts/")
        if len(parts) > 1:
            video_id = parts[1].split("/")[0]
    elif "/live/" in path:
        parts = path.split("/live/")
        if len(parts) > 1:
            video_id = parts[1].split("/")[0]
    elif "/embed/" in path:
        parts = path.split("/embed/")
        if len(parts) > 1:
            video_id = parts[1].split("/")[0]

    # Video ID MUST strictly match 11-character base64-safe regex
    if not video_id or not re.match(r'^[a-zA-Z0-9_-]{11}$', video_id):
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])

    # ALWAYS construct strict canonical URL - NEVER pass arbitrary raw strings to yt-dlp
    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    return True, canonical_url, None


validate_media_url = validate_youtube_url


ALLOWED_BLOB_SUFFIXES = (".blob.vercel-storage.com",)


def validate_blob_media_url(url: str) -> Tuple[bool, Optional[str], Optional[FriendlyError]]:
    """
    Strictly validate a Vercel Blob client-upload URL before downloading inside a job.
    Prevents SSRF while allowing >4.5 MB client uploads stored in Vercel Blob.
    """
    if not url or not isinstance(url, str):
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
    trimmed = url.strip()
    try:
        parsed = urllib.parse.urlparse(trimmed)
    except Exception:
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
    if parsed.scheme != "https":
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
    if "@" in parsed.netloc or parsed.username or parsed.password:
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
    hostname = (parsed.hostname or "").lower()
    if not any(hostname.endswith(sfx) for sfx in ALLOWED_BLOB_SUFFIXES):
        return False, None, FriendlyError(
            code="invalid-url",
            title="Unsupported Blob Host",
            explanation="External upload URLs must originate from official *.blob.vercel-storage.com storage.",
            suggestedAction="Upload directly or use a YouTube link.",
        )
    if parsed.port and parsed.port != 443:
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
    try:
        addr_info = socket.getaddrinfo(hostname, None)
        for _, _, _, _, sockaddr in addr_info:
            if is_private_or_restricted_ip(sockaddr[0]):
                return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
    except Exception:
        return False, None, FriendlyError(code="invalid-url", **FRIENDLY_ERRORS["invalid-url"])
    return True, trimmed, None

def map_ytdlp_error(error_str: str) -> FriendlyError:
    lower = error_str.lower()
    if "private video" in lower or "this video is private" in lower or "private account" in lower:
        return FriendlyError(code="private", **FRIENDLY_ERRORS["private"])
    if "members-only" in lower or "join this channel" in lower:
        return FriendlyError(code="members-only", **FRIENDLY_ERRORS["members-only"])
    if "age-restricted" in lower or "sign in to confirm your age" in lower:
        return FriendlyError(code="age-restricted", **FRIENDLY_ERRORS["age-restricted"])
    if "not available in your country" in lower or "geo-restricted" in lower or "region" in lower:
        return FriendlyError(code="region-blocked", **FRIENDLY_ERRORS["region-blocked"])
    if "unavailable" in lower or "has been removed" in lower or "does not exist" in lower or "not found" in lower:
        return FriendlyError(code="removed", **FRIENDLY_ERRORS["removed"])
    if "live event" in lower or "is a live stream" in lower or "premieres in" in lower:
        return FriendlyError(code="live-or-premiere", **FRIENDLY_ERRORS["live-or-premiere"])
    if "too long" in lower:
        return FriendlyError(code="too-long", **FRIENDLY_ERRORS["too-long"])
    if "http error 429" in lower or "rate-limit" in lower or "too many requests" in lower:
        return FriendlyError(code="rate-limited", **FRIENDLY_ERRORS["rate-limited"])
    if (
        "not a bot" in lower
        or "sign in to confirm" in lower
        or "empty media response" in lower
        or "login page" in lower
        or "logged-in" in lower
        or "checkpoint_required" in lower
        or "challenge_required" in lower
    ):
        if "instagram" in lower or "empty media response" in lower or "logged-in" in lower or "login page" in lower:
            return FriendlyError(
                code="bot-blocked",
                title="Instagram Access Restricted",
                explanation="This Instagram Reel or post is either private, requires login, or Instagram temporarily rate-limited anonymous server requests.",
                suggestedAction="Try another public Instagram Reel/Post link, or configure INSTAGRAM_COOKIES_FILE on the server.",
            )
        return FriendlyError(code="bot-blocked", **FRIENDLY_ERRORS["bot-blocked"])

    return FriendlyError(code="upstream-changed", **FRIENDLY_ERRORS["upstream-changed"])

def inspect_video(url: str) -> Tuple[Optional[InspectResponse], Optional[FriendlyError]]:
    is_valid, canonical_url, err = validate_youtube_url(url)
    if not is_valid:
        return None, err

    ydl_opts: Dict[str, Any] = {
        **build_ytdlp_platform_opts(canonical_url),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 20,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(canonical_url, download=False)
            if not info:
                return None, FriendlyError(code="removed", **FRIENDLY_ERRORS["removed"])

            is_ig = is_instagram_url(canonical_url)
            is_live = bool(info.get("is_live") or info.get("live_status") == "is_live" or "/live/" in canonical_url)
            duration = int(info.get("duration") or 0)
            formats = info.get("formats", []) or []

            if duration <= 0 and is_live:
                # Attempt to extract DVR window duration from formats manifest
                for f in formats:
                    m_url = f.get("manifest_url") or f.get("url") or ""
                    m_dur = re.search(r'(?:playlist|manifest)_duration/(\d+)', m_url)
                    if m_dur:
                        try:
                            duration = int(m_dur.group(1))
                            break
                        except Exception:
                            pass
                if duration <= 0:
                    duration = 900  # Default 15-min DVR buffer

            probed_meta: Optional[Dict[str, Any]] = None
            if is_ig and not is_live and duration <= 0 and formats:
                probe_cand = next(
                    (f for f in reversed(formats) if f.get("url", "").startswith(("http://", "https://"))),
                    None,
                )
                if probe_cand:
                    probed_meta = probe_stream_media_info(
                        probe_cand["url"],
                        headers=probe_cand.get("http_headers") or info.get("http_headers"),
                    )
                    if probed_meta.get("duration", 0) > 0:
                        duration = int(probed_meta["duration"])

            # Allow inspecting videos up to 86,400s (24 hours) for metadata inspection and 240m multi-part clipping
            MAX_INSPECT_DURATION = 86400
            if duration and duration > MAX_INSPECT_DURATION:
                return None, FriendlyError(code="too-long", **FRIENDLY_ERRORS["too-long"])

            title = normalize_media_title(info, canonical_url)
            channel = info.get("channel") or info.get("uploader") or ("@instagram" if is_ig else "Unknown Channel")
            raw_thumb = info.get("thumbnail") or ""
            thumbnail = proxy_thumbnail_if_needed(raw_thumb) if is_ig else raw_thumb
            video_id = info.get("id", "")

            height_map: Dict[int, Dict[str, Any]] = {}
            audio_map: Dict[int, Dict[str, Any]] = {}
            best_audio_size = 0

            for f in formats:
                w = f.get("width")
                h_raw = f.get("height")
                h = normalize_eff_height(w, h_raw)
                fps = f.get("fps") or 30
                vcodec = f.get("vcodec")
                acodec = f.get("acodec")
                filesize = f.get("filesize") or f.get("filesize_approx")
                is_unknown_mp4_prog = (
                    is_ig
                    and f.get("ext") == "mp4"
                    and vcodec is None
                    and acodec == "none"
                    and probed_meta is not None
                    and probed_meta.get("vcodec")
                )

                if (h and vcodec and vcodec != "none") or is_unknown_mp4_prog:
                    eff_h = h or normalize_eff_height(probed_meta.get("width") if probed_meta else None, probed_meta.get("height") if probed_meta else None) or 720
                    eff_vcodec = (vcodec.split(".")[0] if vcodec else (probed_meta.get("vcodec") if probed_meta else "h264"))
                    if eff_h not in height_map or (filesize and not height_map[eff_h].get("filesize")):
                        height_map[eff_h] = {
                            "height": eff_h,
                            "fps": fps,
                            "vcodec": eff_vcodec,
                            "filesize": filesize
                        }

                if acodec and acodec != "none" and (not vcodec or vcodec == "none"):
                    if filesize and filesize > best_audio_size:
                        best_audio_size = filesize

                abr = f.get("abr") or (f.get("tbr") if (not vcodec or vcodec == "none") else None)
                if abr and acodec and acodec != "none":
                    rounded_abr = int(round(float(abr) / 10.0) * 10)
                    if rounded_abr not in audio_map:
                        audio_map[rounded_abr] = {
                            "bitrate": rounded_abr,
                            "acodec": acodec.split(".")[0] if acodec else None,
                            "ext": f.get("ext", "m4a")
                        }

            if not audio_map and is_ig:
                audio_map[128] = {"bitrate": 128, "acodec": "aac", "ext": "m4a"}

            if not best_audio_size and duration:
                best_audio_size = int((160 * 1000 * duration) / 8)

            available_heights: List[VideoStreamHeight] = []
            found_heights = sorted(height_map.keys(), reverse=True)
            used_found = set()
            for std_h in STANDARD_HEIGHTS:
                matched_h = None
                if std_h in found_heights and std_h not in used_found:
                    matched_h = std_h
                else:
                    candidates = [fh for fh in found_heights if fh not in used_found and abs(fh - std_h) <= max(45, int(std_h * 0.12))]
                    if candidates:
                        matched_h = min(candidates, key=lambda x: abs(x - std_h))
                if matched_h is not None:
                    used_found.add(matched_h)
                    h_info = height_map[matched_h]
                    size = h_info.get("filesize")
                    if not size and duration:
                        bitrate_est = std_h * 2500
                        size = int((bitrate_est * duration) / 8)
                    available_heights.append(VideoStreamHeight(
                        height=std_h,
                        fps=h_info.get("fps", 30),
                        vcodec=h_info.get("vcodec"),
                        approxSize=size,
                        recommended=(std_h == 1080)
                    ))

            if available_heights:
                if not any(h.recommended for h in available_heights):
                    available_heights[0].recommended = True
            elif found_heights:
                top_h = found_heights[0]
                available_heights.append(VideoStreamHeight(
                    height=top_h,
                    fps=height_map[top_h].get("fps", 30),
                    vcodec=height_map[top_h].get("vcodec"),
                    approxSize=height_map[top_h].get("filesize"),
                    recommended=True
                ))

            def _est_audio_bytes(kbps: int) -> Optional[int]:
                if not duration or duration <= 0:
                    return None
                return int((kbps * 1000 * duration) / 8)

            available_audio: List[AudioStreamInfo] = [
                AudioStreamInfo(bitrate=160, acodec="opus", ext="opus", approxSize=best_audio_size or _est_audio_bytes(160), recommended=True),
                AudioStreamInfo(bitrate=128, acodec="aac", ext="m4a", approxSize=_est_audio_bytes(128)),
                AudioStreamInfo(bitrate=320, acodec="mp3", ext="mp3", approxSize=_est_audio_bytes(320)),
                AudioStreamInfo(bitrate=256, acodec="mp3", ext="mp3", approxSize=_est_audio_bytes(256)),
                AudioStreamInfo(bitrate=192, acodec="mp3", ext="mp3", approxSize=_est_audio_bytes(192)),
                AudioStreamInfo(bitrate=750, acodec="flac", ext="flac", approxSize=_est_audio_bytes(750)),
                AudioStreamInfo(bitrate=1411, acodec="pcm", ext="wav", approxSize=_est_audio_bytes(1411)),
            ]

            subtitles: List[SubtitleInfo] = []
            seen_langs = set()
            sub_dict = info.get("subtitles") or {}
            auto_sub_dict = info.get("automatic_captions") or {}
            video_lang = (info.get("language") or "").strip()

            def _add_sub(code: str, data: Any) -> None:
                if not code or code in seen_langs or code == "live_chat":
                    return
                name = code.upper()
                if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict) and data[0].get("name"):
                    name = data[0]["name"]
                seen_langs.add(code)
                subtitles.append(SubtitleInfo(lang=code, name=name))

            # 1. Creator-uploaded manual subtitles always come first
            for code, data in sub_dict.items():
                _add_sub(code, data)

            # 2. Original/non-translated automatic ASR tracks (no tlang= parameter; these download reliably)
            for code, data in auto_sub_dict.items():
                if isinstance(data, list) and data and isinstance(data[0], dict):
                    track_url = str(data[0].get("url") or "")
                    if code.endswith("-orig") or code == video_lang or (track_url and "tlang=" not in track_url):
                        _add_sub(code, data)

            # 3. Prioritize primary spoken languages before alphabetical tail (avoid ab/aa hiding en/hi)
            priority_codes = [c for c in [video_lang, "en", "en-US", "en-GB", "hi", "es", "fr", "de", "pt", "ja", "ko", "ar", "ru", "zh-Hans", "zh-Hant"] if c]
            for code in priority_codes:
                if code in auto_sub_dict:
                    _add_sub(code, auto_sub_dict[code])

            for code, data in auto_sub_dict.items():
                if len(subtitles) >= 24:
                    break
                _add_sub(code, data)
            subtitles = subtitles[:24]

            chapters_list: List[ChapterInfo] = []
            raw_chapters = info.get("chapters") or []
            for ch in raw_chapters:
                ch_title = ch.get("title") or "Chapter"
                st = float(ch.get("start_time") or 0)
                et = float(ch.get("end_time") or 0)
                if et > st:
                    chapters_list.append(ChapterInfo(title=ch_title, startTime=st, endTime=et))

            clean_title = sanitize_filename(title)

            return InspectResponse(
                id=video_id,
                title=title,
                channel=channel,
                duration=duration,
                thumbnail=thumbnail,
                isLive=is_live,
                availableHeights=available_heights,
                availableAudio=available_audio,
                availableSubtitles=subtitles,
                chapters=chapters_list,
                defaultFilename=clean_title,
                audioSize=best_audio_size
            ), None

    except yt_dlp.utils.DownloadError as e:
        return None, map_ytdlp_error(str(e))
    except Exception as e:
        return None, map_ytdlp_error(str(e))


def extract_subtitles_text(url: str, lang: str = "en", fmt: str = "srt") -> Tuple[Optional[str], Optional[str], Optional[FriendlyError]]:
    """Download and return raw subtitle text (SRT/VTT) directly without video download."""
    is_valid, canonical_url, err = validate_youtube_url(url)
    if not is_valid or not canonical_url:
        return None, None, err

    # Sanitize and validate subtitle language code
    if not lang or not re.match(r'^[a-zA-Z0-9_-]{2,10}$', lang):
        lang = "en"

    # Restrict subtitle format to allowed safe list
    safe_fmt = fmt.lower() if fmt and fmt.lower() in ("srt", "vtt", "txt") else "srt"
    ydl_fmt = "srt" if safe_fmt == "txt" else safe_fmt

    import tempfile
    import os

    with tempfile.TemporaryDirectory() as temp_dir:
        out_tmpl = os.path.join(temp_dir, "%(title)s.%(ext)s")
        ydl_opts = {
            **build_ytdlp_runtime_opts(),
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": [lang],
            "subtitlesformat": ydl_fmt,
            "outtmpl": out_tmpl,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 20,
            "ignoreerrors": True,
            "logger": SubtitleQuietLogger(),
        }
        if is_instagram_url(canonical_url):
            ig_proxy = getattr(settings, "INSTAGRAM_PROXY", "") or settings.YOUTUBE_PROXY
            ig_cookies = getattr(settings, "INSTAGRAM_COOKIES_FILE", "") or settings.YOUTUBE_COOKIES_FILE
            if ig_proxy:
                ydl_opts["proxy"] = ig_proxy
            if ig_cookies and os.path.exists(ig_cookies):
                ydl_opts["cookiefile"] = ig_cookies
        else:
            if settings.YOUTUBE_PROXY:
                ydl_opts["proxy"] = settings.YOUTUBE_PROXY
            if settings.YOUTUBE_COOKIES_FILE:
                ydl_opts["cookiefile"] = settings.YOUTUBE_COOKIES_FILE

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(canonical_url, download=True)
                title = sanitize_filename(info.get("title", "subtitles"))
                
                # Find downloaded sub file safely within temp_dir
                for fname in os.listdir(temp_dir):
                    if fname.endswith(f".{ydl_fmt}") or fname.endswith(".srt") or fname.endswith(".vtt"):
                        fpath = os.path.join(temp_dir, fname)
                        if os.path.commonpath([temp_dir, fpath]) == temp_dir and os.path.isfile(fpath):
                            with open(fpath, "r", encoding="utf-8", errors="replace") as sf:
                                content = sf.read()
                                return content, f"{title}_{lang}.{safe_fmt}", None

                # Fallback if no matching file generated
                return None, None, FriendlyError(
                    code="no-subtitles",
                    title="Subtitles Unavailable",
                    explanation=f"No captions found for language code '{lang}'.",
                    suggestedAction="Try choosing another subtitle language or auto-generated English."
                )
        except Exception as e:
            return None, None, map_ytdlp_error(str(e))
