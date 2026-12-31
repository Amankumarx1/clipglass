import asyncio
import logging
import os
import subprocess
import time
from collections import defaultdict, OrderedDict
from typing import Dict, Tuple
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from schemas.inspect import InspectRequest, InspectResponse, FriendlyError
import re
import urllib.parse
import yt_dlp
import httpx
from services.ytdlp_service import (
    inspect_video,
    extract_subtitles_text,
    sanitize_filename,
    validate_youtube_url,
    build_ytdlp_platform_opts,
    format_headers_for_ffmpeg,
    is_allowed_thumbnail_cdn_url,
    is_instagram_url,
)
from services.security_service import get_real_client_ip
from services.redis_store import check_sliding_rate_limit
from app.config import settings

router = APIRouter(prefix="/api/v1", tags=["Inspect"])
logger = logging.getLogger(__name__)

ip_inspect_timestamps = defaultdict(list)

# In-Memory Bounded Cache + Singleflight Coalescing: { canonical_url: (InspectResponse, timestamp) }
METADATA_CACHE: OrderedDict[str, Tuple[InspectResponse, float]] = OrderedDict()
CACHE_TTL_SECONDS = 600.0  # 10 minutes
CACHE_MAX_ENTRIES = 500
_INFLIGHT_INSPECTS: Dict[str, asyncio.Future] = {}

@router.post(
    "/inspect",
    response_model=InspectResponse,
    responses={
        400: {"model": FriendlyError, "description": "Invalid URL or parameters"},
        429: {"model": FriendlyError, "description": "Rate limit exceeded"},
        500: {"model": FriendlyError, "description": "Extraction error"}
    }
)
async def inspect_endpoint(request: Request, body: InspectRequest):
    client_ip = get_real_client_ip(request)
    now = time.time()

    allowed, retry_after = check_sliding_rate_limit(
        "inspect", client_ip, 60.0, settings.RATE_LIMIT_INSPECT_PER_MINUTE, ip_inspect_timestamps
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
            detail={
                "code": "rate-limited",
                "title": "Too Many Requests",
                "explanation": f"You have reached the maximum rate of {settings.RATE_LIMIT_INSPECT_PER_MINUTE} inspect queries per minute.",
                "suggestedAction": "Please wait a moment before inspecting another video."
            }
        )

    # Fast-fail URL & SSRF validation before cache lookup or worker thread dispatch
    is_ok_url, canonical_url, url_err = validate_youtube_url(body.url)
    if not is_ok_url or not canonical_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=url_err.model_dump() if url_err else {"code": "invalid-url", "title": "Invalid URL", "explanation": "Unsupported URL.", "suggestedAction": "Use a valid YouTube link."}
        )

    cache_key = canonical_url
    cached = METADATA_CACHE.get(cache_key)
    if cached and (now - cached[1]) < CACHE_TTL_SECONDS:
        METADATA_CACHE.move_to_end(cache_key)
        return cached[0]

    # Singleflight coalescing: share concurrent yt-dlp inspection for the same canonical video
    inflight = _INFLIGHT_INSPECTS.get(cache_key)
    if inflight is not None:
        data, err = await asyncio.shield(inflight)
    else:
        loop = asyncio.get_running_loop()
        inflight_fut = loop.create_future()
        _INFLIGHT_INSPECTS[cache_key] = inflight_fut
        try:
            data, err = await asyncio.to_thread(inspect_video, canonical_url)
            if not inflight_fut.done():
                inflight_fut.set_result((data, err))
        except Exception as exc:
            if not inflight_fut.done():
                inflight_fut.set_exception(exc)
            raise
        finally:
            _INFLIGHT_INSPECTS.pop(cache_key, None)

    if err:
        status_code = status.HTTP_400_BAD_REQUEST
        if err.code == "rate-limited":
            status_code = status.HTTP_429_TOO_MANY_REQUESTS
        elif err.code in ("private", "members-only", "age-restricted", "region-blocked"):
            status_code = status.HTTP_403_FORBIDDEN
        elif err.code == "removed":
            status_code = status.HTTP_404_NOT_FOUND
        
        raise HTTPException(status_code=status_code, detail=err.model_dump())

    # Cache response with LRU cap
    if data:
        METADATA_CACHE[cache_key] = (data, now)
        METADATA_CACHE.move_to_end(cache_key)
        while len(METADATA_CACHE) > CACHE_MAX_ENTRIES:
            METADATA_CACHE.popitem(last=False)

    return data


@router.get(
    "/inspect",
    response_model=InspectResponse,
    responses={
        400: {"model": FriendlyError, "description": "Invalid URL or parameters"},
        429: {"model": FriendlyError, "description": "Rate limit exceeded"},
        500: {"model": FriendlyError, "description": "Extraction error"}
    }
)
async def inspect_get_endpoint(request: Request, url: str):
    return await inspect_endpoint(request, InspectRequest(url=url))



@router.get("/subtitles/download")
async def download_subtitles_endpoint(request: Request, url: str, lang: str = "en", format: str = "srt"):
    client_ip = get_real_client_ip(request)
    allowed, retry_after = check_sliding_rate_limit(
        "subtitles", client_ip, 60.0, settings.RATE_LIMIT_INSPECT_PER_MINUTE, ip_inspect_timestamps
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
            detail={
                "code": "rate-limited",
                "title": "Too Many Requests",
                "explanation": "Subtitle download rate limit exceeded. Please wait a moment."
            }
        )

    # Strict parameter sanitization
    if not re.match(r'^[a-zA-Z0-9_-]{2,10}$', lang):
        lang = "en"
    safe_format = format.lower() if format and format.lower() in ("srt", "vtt", "txt") else "srt"

    content, filename, err = await asyncio.to_thread(extract_subtitles_text, url, lang=lang, fmt=safe_format)
    if err or not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=err.model_dump() if err else {
                "code": "no-subtitles",
                "title": "Subtitles Unavailable",
                "explanation": "Could not download subtitles for this video."
            }
        )

    clean_fn = sanitize_filename(filename or "subtitles.srt")
    if not clean_fn.endswith(f".{safe_format}"):
        clean_fn = f"{clean_fn}.{safe_format}"
    from services.file_stream import build_content_disposition
    _, content_disp = build_content_disposition(clean_fn, inline=False)

    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": content_disp,
            "Cache-Control": "no-store, no-cache, must-revalidate",
        }
    )


def _extract_audio_stream_info(canonical_url: str, ydl_opts: dict):
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        return ydl.extract_info(canonical_url, download=False)


@router.get("/audio-stream")
async def audio_stream_endpoint(request: Request, url: str):
    """
    Stream audio directly from a YouTube or media URL as MP3 for live Studio playback.
    """
    if not url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing url parameter")

    client_ip = get_real_client_ip(request)
    allowed, retry_after = check_sliding_rate_limit(
        "audio_stream", client_ip, 60.0, settings.RATE_LIMIT_INSPECT_PER_MINUTE, ip_inspect_timestamps
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
            detail="Audio stream rate limit exceeded. Please wait a moment."
        )

    is_valid, canonical_url, err = validate_youtube_url(url)
    if not is_valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err.model_dump() if err else "Invalid URL")

    # 1. Check if an active/ready job already has this exact canonical audio downloaded
    try:
        from services.queue_service import job_manager
        for job_id, rec in job_manager.jobs.items():
            if rec.request and rec.state == "ready" and rec.file_path and os.path.exists(rec.file_path):
                is_valid_rec, canonical_rec, _ = validate_youtube_url(rec.request.url)
                if is_valid_rec and canonical_rec == canonical_url:
                    from fastapi.responses import FileResponse
                    return FileResponse(
                        path=rec.file_path,
                        media_type="audio/mpeg",
                        headers={
                            "Content-Disposition": 'inline; filename="stream.mp3"',
                            "Accept-Ranges": "bytes",
                            "Cache-Control": "no-cache",
                        }
                    )
    except Exception:
        pass

    # 2. Extract direct audio format using yt-dlp (off event loop)
    ydl_opts = build_ytdlp_platform_opts(canonical_url, {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 15,
    })

    try:
        info = await asyncio.to_thread(_extract_audio_stream_info, canonical_url, ydl_opts)
        if not info:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video stream not found")

        formats = [f for f in info.get("formats", []) if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none") and f.get("url")]
        if not formats:
            # Fallback to progressive muxed MP4 streams (common for Instagram Reels)
            formats = [f for f in info.get("formats", []) if f.get("url") and f.get("ext") in ("mp4", "m4a", "webm")]
        if not formats:
            formats = [f for f in info.get("formats", []) if f.get("url")]

        if not formats:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No suitable audio format found")

        audio_source_url = formats[-1]["url"]

        # Stream transcoded MP3 via FFmpeg with required headers to prevent 403
        http_hdrs = formats[-1].get("http_headers") or info.get("http_headers") or {}
        if "User-Agent" not in http_hdrs:
            http_hdrs = {**http_hdrs, "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        header_str = format_headers_for_ffmpeg(http_hdrs)

        cmd = [
            "ffmpeg", "-y",
            "-headers", header_str,
            "-reconnect", "1", "-reconnect_streamed", "1",
            "-reconnect_delay_max", "5",
            "-ss", "0",
            "-i", audio_source_url,
            "-t", "420",
            "-vn",
            "-f", "mp3",
            "-acodec", "libmp3lame",
            "-b:a", "192k",
            "pipe:1"
        ]

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=64 * 1024
        )

        def iter_audio():
            try:
                while True:
                    chunk = proc.stdout.read(64 * 1024)
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    if proc.stdout:
                        proc.stdout.close()
                except Exception:
                    pass
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass

        return StreamingResponse(
            iter_audio(),
            media_type="audio/mpeg",
            headers={
                "Content-Disposition": 'inline; filename="stream.mp3"',
                "Accept-Ranges": "bytes",
                "Cache-Control": "no-cache",
            }
        )

    except HTTPException:
        raise
    except Exception as e:
        err_msg = str(e)
        if "unavailable" in err_msg.lower():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This video is unavailable from its source platform.")
        if "sign in" in err_msg.lower() or "bot" in err_msg.lower() or "logged-in" in err_msg.lower():
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Source platform requires sign-in or verification for this video.")
        logger.warning("audio stream preview failed type=%s", type(e).__name__)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Audio streaming preview failed. Please try another track.")


@router.get("/thumbnail-proxy")
async def thumbnail_proxy_endpoint(request: Request, url: str):
    """
    SSRF-hardened thumbnail image proxy strictly allowlisted to YouTube & Instagram CDN hosts.
    Avoids Cross-Origin-Resource-Policy blocks on Instagram CDN thumbnails.
    """
    if not is_allowed_thumbnail_cdn_url(url):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Thumbnail URL host is not allowlisted.")

    target_url = url.strip()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            resp = await client.get(target_url, headers=headers)
            hops = 0
            while resp.is_redirect and hops < 2:
                loc = resp.headers.get("location")
                if not loc or not is_allowed_thumbnail_cdn_url(loc):
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Disallowed thumbnail redirect.")
                resp = await client.get(loc, headers=headers)
                hops += 1

        if resp.status_code != 200:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Upstream thumbnail unavailable.")

        ctype = (resp.headers.get("content-type") or "image/jpeg").split(";")[0].strip().lower()
        allowed_image_types = {"image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif", "image/avif"}
        if ctype not in allowed_image_types:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported upstream image type.")
        if len(resp.content) > 5 * 1024 * 1024:
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Thumbnail too large.")

        return Response(
            content=resp.content,
            media_type=ctype,
            headers={
                "Cache-Control": "public, max-age=1800",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Content-Security-Policy": "default-src 'none'; img-src 'self'",
            },
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Failed to fetch thumbnail.")


