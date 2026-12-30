import os
import re
from typing import Dict, Optional
from fastapi import Response
from fastapi.responses import FileResponse, StreamingResponse


def is_vercel_runtime() -> bool:
    """Return True when executing inside Vercel Functions or Vercel Container runtime."""
    return bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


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
    headers: Dict[str, str] = {"Accept-Ranges": "bytes"}
    if extra_headers:
        headers.update(extra_headers)
    if content_disposition:
        headers["Content-Disposition"] = content_disposition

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
                if "Content-Disposition" not in range_headers:
                    disp = "inline" if inline else "attachment"
                    range_headers["Content-Disposition"] = f'{disp}; filename="{filename}"'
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

        stream_headers = dict(headers)
        if "Content-Disposition" not in stream_headers:
            disp = "inline" if inline else "attachment"
            stream_headers["Content-Disposition"] = f'{disp}; filename="{filename}"'
        return StreamingResponse(
            iter_stream(),
            media_type=media_type,
            headers=stream_headers,
        )

    return FileResponse(
        path=file_path,
        filename=filename,
        media_type=media_type,
        headers=headers,
    )
