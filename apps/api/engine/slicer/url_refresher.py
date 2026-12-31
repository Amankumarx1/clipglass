import time
from typing import Dict, Any, Optional, Tuple
import yt_dlp
from app.config import settings
from services.ytdlp_service import build_ytdlp_platform_opts, normalize_eff_height, is_instagram_url

def refresh_dash_stream_urls(url: str) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, str]]]:
    """
    Extracts fresh, signed DASH or progressive video and audio stream URLs directly
    via yt-dlp metadata extraction to recover from HTTP 403 Forbidden or expired tokens.
    """
    ydl_opts: Dict[str, Any] = {
        **build_ytdlp_platform_opts(url),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 15
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            meta = ydl.extract_info(url, download=False)
            if not meta:
                return None, None, None

            is_ig = is_instagram_url(url)
            formats = meta.get("formats") or []
            v_url = None
            best_v_h = 0
            a_url = None
            muxed_url = None
            headers = meta.get("http_headers") or {}

            # Find best DASH video <= 1080p (landscape & portrait safe)
            for f in formats:
                vcodec = f.get("vcodec")
                acodec = f.get("acodec") or "none"
                eff_h = normalize_eff_height(f.get("width"), f.get("height")) or 0
                if vcodec and vcodec != "none" and acodec == "none" and f.get("url"):
                    if vcodec.startswith("avc1") and eff_h <= 1080 and eff_h >= best_v_h:
                        v_url = f.get("url")
                        best_v_h = eff_h
                    elif not v_url and eff_h <= 1080:
                        v_url = f.get("url")
                        best_v_h = eff_h
                elif f.get("url") and f.get("ext") in ("mp4", "webm") and (
                    (vcodec and vcodec != "none" and acodec != "none")
                    or (is_ig and vcodec is None)
                ):
                    if eff_h <= 1080 or eff_h == 0:
                        muxed_url = f.get("url")

            # Find best DASH audio
            for f in formats:
                vcodec = f.get("vcodec") or "none"
                acodec = f.get("acodec") or "none"
                if acodec != "none" and vcodec == "none" and f.get("url"):
                    if f.get("ext") == "m4a":
                        a_url = f.get("url")
                        break
                    elif not a_url:
                        a_url = f.get("url")

            if not v_url and muxed_url:
                v_url = muxed_url
            if not a_url and muxed_url:
                a_url = muxed_url

            return v_url, a_url, headers
    except Exception:
        return None, None, None
