import os
import re
import urllib.parse
from typing import Dict, Optional, Tuple
from fastapi import Response
from fastapi.responses import FileResponse, StreamingResponse


def is_vercel_runtime() -> bool:
    """Return True when executing inside Vercel Functions or Vercel Container runtime."""
    return bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


def build_content_disposition(filename: str, inline: bool = False) -> Tuple[str, str]:
    """
    Build an HTTP latin-1-safe RFC 6266 Content-Disposition header alongside a clean ASCII fallback
    filename so Unicode titles and emojis (common on YouTube & Instagram Reels) never raise UnicodeEncodeError.
    """
    disp = "inline" if inline else "attachment"
    safe_utf8 = (filename or "clipglass_media").replace('"', "").replace("\r", "").replace("\n", "").strip()
    if not safe_utf8:
        safe_utf8 = "clipglass_media"
    if "." in safe_utf8:
        stem, ext = safe_utf8.rsplit(".", 1)
        ascii_stem = re.sub(r'\s+', ' ', stem.encode("ascii", "ignore").decode("ascii")).strip(" ._")
        ascii_ext = re.sub(r'[^a-zA-Z0-9]', '', ext)[:10] or "bin"
        ascii_fallback = f"{ascii_stem or 'clipglass_media'}.{ascii_ext}"
    else:
        ascii_fallback = re.sub(r'\s+', ' ', safe_utf8.encode("ascii", "ignore").decode("ascii")).strip(" ._") or "clipglass_media"
    encoded = urllib.parse.quote(safe_utf8, safe="")
    return ascii_fallback, f'{disp}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


def build_media_download_response(
    file_path: str,
    filename: str,
    media_type: str,
    range_header: Optional[str] = None,
    inline: bool = False,
    content_disposition: Optional[str] = None,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Response:
    """
    Serve a completed media or archive file with HTTP 206 Range support and chunked
    streaming fallback on Vercel so responses stream past the non-streamed 4.5 MB cap.
    """
    file_size = os.path.getsize(file_path)
    ascii_filename, default_cd = build_content_disposition(filename, inline=inline)
    safe_cd = content_disposition
    if safe_cd:
        try:
            safe_cd.encode("latin-1")
        except UnicodeEncodeError:
            safe_cd = default_cd
    else:
        safe_cd = default_cd

    headers: Dict[str, str] = {"Accept-Ranges": "bytes"}
    if extra_headers:
        headers.update(extra_headers)
    headers["Content-Disposition"] = safe_cd

    if range_header:
        range_match = re.match(r"bytes=(\d+)-(\d*)", range_header.strip())
        if range_match:
            start_b = int(range_match.group(1))
            end_b = int(range_match.group(2)) if range_match.group(2) else file_size - 1
            if 0 <= start_b <= end_b < file_size:
                length = end_b - start_b + 1

                def iter_range():
                    with open(file_path, "rb") as f:
                        f.seek(start_b)
                        bytes_left = length
                        while bytes_left > 0:
                            chunk = f.read(min(bytes_left, 64 * 1024))
                            if not chunk:
                                break
                            bytes_left -= len(chunk)
                            yield chunk

                range_headers = {
                    **headers,
                    "Content-Range": f"bytes {start_b}-{end_b}/{file_size}",
                    "Content-Length": str(length),
                    "Content-Type": media_type,
                }
                return StreamingResponse(
                    iter_range(),
                    status_code=206,
                    headers=range_headers,
                    media_type=media_type,
                )

    if is_vercel_runtime():
        def iter_stream():
            with open(file_path, "rb") as f:
                while True:
                    chunk = f.read(64 * 1024)
                    if not chunk:
                        break
                    yield chunk

        return StreamingResponse(
            iter_stream(),
            media_type=media_type,
            headers=dict(headers),
        )

    return FileResponse(
        path=file_path,
        filename=ascii_filename,
        media_type=media_type,
        headers=headers,
    )
