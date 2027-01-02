import time
import os
import re
import urllib.parse
import asyncio
import logging
import subprocess
import shutil
import uuid
from collections import defaultdict
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status, UploadFile, File, Form
from fastapi.responses import FileResponse, StreamingResponse
from sse_starlette.sse import EventSourceResponse
from schemas.jobs import JobCreateRequest, JobCreateResponse, JobEventData
from schemas.inspect import FriendlyError
from services.queue_service import job_manager
from services.ytdlp_service import sanitize_filename, validate_blob_media_url
from services.security_service import get_real_client_ip
from services.file_stream import build_media_download_response
from services.redis_store import check_sliding_rate_limit
from app.config import settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/jobs", tags=["Jobs"])

ip_job_timestamps = defaultdict(list)
JOB_ID_REGEX = re.compile(r'^[a-fA-F0-9]{32}$')

def validate_job_id(job_id: str) -> str:
    """Validate that job_id is strictly a 32-character hexadecimal UUID string."""
    if not job_id or not JOB_ID_REGEX.match(job_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid job ID format. Expected 32-character hex identifier."
        )
    return job_id

@router.get("")
async def list_jobs():
    """List all real-time and completed jobs managed by ClipGlass."""
    from services.sweeper_service import sweep_expired_jobs
    sweep_expired_jobs()
    all_jobs = []
    active = 0
    queued = 0
    completed = 0
    failed = 0

    for job_id, rec in list(job_manager.jobs.items()):
        event_data = rec.to_event_data().model_dump()
        clean_title = rec.filename or (getattr(rec.request, "filename", None) if rec.request else None) or "Media Stream"
        event_data["title"] = clean_title

        if rec.request:
            req_mode = getattr(rec.request, "mode", "video")
            if req_mode == "audio":
                req_fmt = getattr(rec.request, "audioFormat", "mp3") or "mp3"
            else:
                req_fmt = getattr(rec.request, "container", "mp4") or "mp4"
            req_height = getattr(rec.request, "height", None)
            req_quality = f"{req_height}P" if req_height else "BEST"
        else:
            req_mode = "video"
            req_fmt = "mp4"
            req_quality = "BEST"

        event_data["mode"] = req_mode
        event_data["format"] = req_fmt.upper()
        event_data["quality"] = req_quality
        event_data["createdAt"] = rec.created_at.isoformat() if rec.created_at else None

        if rec.state in ("downloading", "merging", "converting", "trimming", "embedding"):
            active += 1
        elif rec.state == "queued":
            queued += 1
        elif rec.state == "ready":
            completed += 1
        elif rec.state in ("failed", "cancelled"):
            failed += 1

        all_jobs.append(event_data)

    all_jobs.sort(key=lambda x: x.get("createdAt") or "", reverse=True)
    return {
        "jobs": all_jobs,
        "counts": {
            "active": active,
            "queued": queued,
            "completed": completed,
            "failed": failed
        }
    }

import zipfile

def _run_trim_upload_sync(
    in_path: str,
    temp_dir: str,
    clean_name: str,
    startTime: str,
    endTime: str,
    mode: str,
    operation: str,
    out_format: str
):
    """Run blocking FFmpeg trim/remove/split operations inside worker thread."""
    fmt = (out_format or "mp4").strip().lower()
    if fmt not in ("mp4", "webm"):
        fmt = "mp4"
    base_name = os.path.splitext(clean_name)[0] or "video"
    out_filename = f"{operation}_{base_name}.{fmt}"
    out_path = os.path.join(temp_dir, out_filename)

    def parse_time_sec(t_str: str) -> float:
        try:
            parts = str(t_str).strip().split(":")
            if len(parts) == 3:
                return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
            elif len(parts) == 2:
                return float(parts[0]) * 60 + float(parts[1])
            return float(t_str)
        except Exception:
            return 0.0

    s_sec = parse_time_sec(startTime)
    e_sec = parse_time_sec(endTime)
    vcodec = "libvpx-vp9" if fmt == "webm" else "libx264"
    acodec = "libopus" if fmt == "webm" else "aac"

    # 1. SECTION REMOVING (Cut out selected range and join remaining ends)
    if operation == "remove":
        seg1_path = os.path.join(temp_dir, f"seg1_{base_name}.{fmt}")
        seg2_path = os.path.join(temp_dir, f"seg2_{base_name}.{fmt}")

        has_seg1 = s_sec > 0.1
        if has_seg1:
            cmd1 = ["ffmpeg", "-y", "-ss", "00:00:00", "-to", str(startTime), "-i", in_path]
            cmd1.extend(["-c", "copy"] if mode == "copy" else ["-c:v", vcodec, "-c:a", acodec])
            cmd1.append(seg1_path)
            subprocess.run(cmd1, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)

        cmd2 = ["ffmpeg", "-y", "-ss", str(endTime), "-i", in_path]
        cmd2.extend(["-c", "copy"] if mode == "copy" else ["-c:v", vcodec, "-c:a", acodec])
        cmd2.append(seg2_path)
        subprocess.run(cmd2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)

        if has_seg1 and os.path.exists(seg1_path) and os.path.exists(seg2_path):
            list_path = os.path.join(temp_dir, "concat.txt")
            with open(list_path, "w", encoding="utf-8") as lf:
                lf.write(f"file '{seg1_path}'\nfile '{seg2_path}'\n")
            concat_cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", out_path]
            proc = subprocess.run(concat_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
            if proc.returncode != 0 or not os.path.exists(out_path):
                reencode_cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_path, "-c:v", vcodec, "-c:a", acodec, out_path]
                subprocess.run(reencode_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        elif os.path.exists(seg2_path):
            shutil.move(seg2_path, out_path)
        elif has_seg1 and os.path.exists(seg1_path):
            shutil.move(seg1_path, out_path)

    # 2. SPLITTING VIDEO (Split into multiple parts at split marker)
    elif operation == "split":
        part1_path = os.path.join(temp_dir, f"part_1_{base_name}.{fmt}")
        part2_path = os.path.join(temp_dir, f"part_2_{base_name}.{fmt}")
        split_point = startTime if s_sec > 0.1 else (endTime if e_sec > 0.1 else "00:01:00")

        cmd_p1 = ["ffmpeg", "-y", "-ss", "00:00:00", "-to", str(split_point), "-i", in_path]
        cmd_p1.extend(["-c", "copy"] if mode == "copy" else ["-c:v", vcodec, "-c:a", acodec])
        cmd_p1.append(part1_path)
        cmd_p2 = ["ffmpeg", "-y", "-ss", str(split_point), "-i", in_path]
        cmd_p2.extend(["-c", "copy"] if mode == "copy" else ["-c:v", vcodec, "-c:a", acodec])
        cmd_p2.append(part2_path)
        subprocess.run(cmd_p1, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        subprocess.run(cmd_p2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)

        zip_filename = f"split_{base_name}.zip"
        zip_path = os.path.join(temp_dir, zip_filename)
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            if os.path.exists(part1_path) and os.path.getsize(part1_path) > 0:
                zf.write(part1_path, f"part_1_{base_name}.{fmt}")
            if os.path.exists(part2_path) and os.path.getsize(part2_path) > 0:
                zf.write(part2_path, f"part_2_{base_name}.{fmt}")

        if os.path.exists(zip_path) and os.path.getsize(zip_path) > 0:
            return zip_path, zip_filename, "application/zip"

    # 3. STANDARD TRIM (Keep selected range)
    else:
        if mode == "copy" and fmt == os.path.splitext(clean_name)[1].lstrip(".").lower():
            cmd = ["ffmpeg", "-y", "-ss", str(startTime), "-to", str(endTime), "-i", in_path, "-c", "copy", out_path]
        else:
            cmd = [
                "ffmpeg", "-y", "-ss", str(startTime), "-to", str(endTime), "-i", in_path,
                "-c:v", vcodec,
                *(["-crf", "22", "-preset", "fast"] if vcodec == "libx264" else ["-crf", "30", "-b:v", "0"]),
                "-c:a", acodec, "-b:a", "192k",
                out_path
            ]

        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
        if (proc.returncode != 0 or not os.path.exists(out_path)) and fmt == os.path.splitext(clean_name)[1].lstrip(".").lower():
            fallback_cmd = ["ffmpeg", "-y", "-i", in_path, "-ss", str(startTime), "-to", str(endTime), "-c", "copy", out_path]
            subprocess.run(fallback_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)

    media_type = "video/webm" if fmt == "webm" else "video/mp4"
    return out_path, out_filename, media_type


@router.post("/trim-upload")
async def trim_uploaded_video(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    startTime: str = Form("00:00:00"),
    endTime: str = Form("00:00:30"),
    mode: str = Form("copy"),
    operation: str = Form("trim"),
    format: str = Form("mp4")
):
    """Lossless or frame-accurate segment trimming, section removing, and splitting for local uploaded video."""
    client_ip = get_real_client_ip(request)
    allowed, retry_after = check_sliding_rate_limit(
        "trim_upload", client_ip, 600.0, settings.RATE_LIMIT_JOBS_PER_10_MINUTES, ip_job_timestamps
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
            detail="Rate limit exceeded for local trim jobs."
        )

    clean_name = re.sub(r'[^a-zA-Z0-9_\-\.]', '_', os.path.basename(file.filename or "video.mp4")).lstrip(".") or "video.mp4"
    temp_dir = os.path.join(settings.TEMP_STORAGE_DIR, f"trim_{uuid.uuid4().hex[:8]}")
    os.makedirs(temp_dir, exist_ok=True)
    in_path = os.path.join(temp_dir, f"input_{clean_name}")

    try:
        total_written = 0
        with open(in_path, "wb") as f_in:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > settings.MAX_FILE_SIZE_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail="Uploaded file exceeds maximum allowed size."
                    )
                f_in.write(chunk)

        result_path, result_filename, media_type = await asyncio.to_thread(
            _run_trim_upload_sync,
            in_path,
            temp_dir,
            clean_name,
            startTime,
            endTime,
            mode,
            operation,
            format,
        )

        if not result_path or not os.path.exists(result_path) or os.path.getsize(result_path) == 0:
            raise HTTPException(status_code=500, detail="Trimming process failed.")

        background_tasks.add_task(shutil.rmtree, temp_dir, True)
        return FileResponse(
            result_path,
            media_type=media_type,
            filename=result_filename,
            headers={"Content-Disposition": f'attachment; filename="{result_filename}"'}
        )
    except HTTPException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        logger.warning("trim_uploaded_video failed type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Video trim processing failed.")

@router.post("/trim-blob")
async def trim_blob_video(request: Request, background_tasks: BackgroundTasks):
    """Trim/remove/split large (>4.5 MB) media stored in verified Vercel Blob storage."""
    client_ip = get_real_client_ip(request)
    allowed, retry_after = check_sliding_rate_limit(
        "trim_upload", client_ip, 600.0, settings.RATE_LIMIT_JOBS_PER_10_MINUTES, ip_job_timestamps
    )
    if not allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, headers={"Retry-After": str(retry_after)}, detail="Rate limit exceeded.")

    payload = await request.json()
    blob_url = str(payload.get("blobUrl") or "").strip()
    ok_blob, clean_blob, b_err = validate_blob_media_url(blob_url)
    if not ok_blob or not clean_blob:
        raise HTTPException(status_code=400, detail=b_err.model_dump() if b_err else "Invalid Vercel Blob URL.")

    temp_dir = os.path.join(settings.TEMP_STORAGE_DIR, f"trimblob_{uuid.uuid4().hex[:8]}")
    os.makedirs(temp_dir, exist_ok=True)
    in_path = os.path.join(temp_dir, "input_blob.mp4")

    try:
        import httpx
        total = 0
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=False) as client:
            async with client.stream("GET", clean_blob) as resp:
                resp.raise_for_status()
                with open(in_path, "wb") as bf:
                    async for chunk in resp.aiter_bytes(256 * 1024):
                        total += len(chunk)
                        if total > settings.MAX_FILE_SIZE_BYTES:
                            raise HTTPException(status_code=413, detail="Blob media exceeds MAX_FILE_SIZE_BYTES.")
                        bf.write(chunk)

        result_path, result_filename, media_type = await asyncio.to_thread(
            _run_trim_upload_sync,
            in_path,
            temp_dir,
            "blob_video.mp4",
            str(payload.get("startTime") or "00:00:00"),
            str(payload.get("endTime") or "00:00:30"),
            str(payload.get("mode") or "copy"),
            str(payload.get("operation") or "trim"),
            str(payload.get("format") or "mp4"),
        )
        if not result_path or not os.path.exists(result_path) or os.path.getsize(result_path) == 0:
            raise HTTPException(status_code=500, detail="Blob trim failed.")
        background_tasks.add_task(shutil.rmtree, temp_dir, True)
        return build_media_download_response(result_path, result_filename, media_type, inline=False)
    except HTTPException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        logger.warning("trim_blob_video failed type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Blob trim processing failed.")

@router.post("", response_model=JobCreateResponse)
async def create_job(request: Request, body: JobCreateRequest):
    if not body.consent:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "consent-required",
                "title": "Consent Required",
                "explanation": "You must confirm you have legal permission or ownership before downloading.",
                "suggestedAction": "Please check the consent checkbox to proceed."
            }
        )

    client_ip = get_real_client_ip(request)
    allowed, retry_after = check_sliding_rate_limit(
        "download_jobs", client_ip, 600.0, settings.RATE_LIMIT_JOBS_PER_10_MINUTES, ip_job_timestamps
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
            detail={
                "code": "rate-limited",
                "title": "Job Rate Limit Reached",
                "explanation": f"You can create at most {settings.RATE_LIMIT_JOBS_PER_10_MINUTES} download jobs per 10 minutes.",
                "suggestedAction": "Please wait a few minutes before starting a new job."
            }
        )

    try:
        job_id = job_manager.create_job(body, client_ip)
        return JobCreateResponse(jobId=job_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))
    except Exception as exc:
        logger.warning("create_job failed type=%s", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to enqueue download job.")

@router.get("/{job_id}/events")
async def job_events(job_id: str, request: Request):
    valid_id = validate_job_id(job_id)
    record = job_manager.get_job(valid_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")

    async def event_generator():
        initial_event = record.to_event_data()
        yield {
            "event": "update",
            "data": initial_event.model_dump_json()
        }

        if record.state in ("ready", "failed", "cancelled"):
            return

        q = asyncio.Queue()
        listener = (asyncio.get_running_loop(), q)
        record.listeners.append(listener)

        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event: JobEventData = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield {
                        "event": "update",
                        "data": event.model_dump_json()
                    }
                    if event.state in ("ready", "failed", "cancelled"):
                        break
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        break
                    yield {
                        "event": "ping",
                        "data": "{}"
                    }
                    if record.state in ("ready", "failed", "cancelled"):
                        break
        finally:
            if listener in record.listeners:
                record.listeners.remove(listener)

    return EventSourceResponse(event_generator())

@router.get("/{job_id}/status", response_model=JobEventData)
async def get_job_status(job_id: str):
    valid_id = validate_job_id(job_id)
    record = job_manager.get_job(valid_id)
    if not record:
        if job_manager.is_expired(valid_id):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="Job has expired.")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return record.to_event_data()

@router.get("/{job_id}/peaks")
async def get_job_peaks(job_id: str):
    """Return ~800 normalized audio amplitude waveform peaks generated via FFmpeg."""
    valid_id = validate_job_id(job_id)
    record = job_manager.get_job(valid_id)
    if not record:
        if job_manager.is_expired(valid_id):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="Job has expired.")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")

    if not record.peaks:
        if record.file_path and os.path.exists(record.file_path):
            from services.queue_service import compute_peaks_from_file
            record.peaks = compute_peaks_from_file(record.file_path, 800)
        else:
            import math
            record.peaks = [round(abs(math.sin(i * 0.08) * 0.7 + 0.15), 3) for i in range(800)]

    return {
        "jobId": valid_id,
        "count": len(record.peaks),
        "peaks": record.peaks
    }

@router.get("/{job_id}/file")
async def download_job_file(job_id: str, request: Request):
    valid_id = validate_job_id(job_id)
    record = job_manager.get_job(valid_id)
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    if not record:
        if job_manager.is_expired(valid_id):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="The requested download has expired and its ephemeral storage was purged.")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found or has expired.")

    if record.state == "expired" or (record.expires_at and now > record.expires_at):
        job_manager.expired_jobs.add(valid_id)
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="The requested download has expired and its ephemeral storage was purged.")

    if record.state != "ready" or not record.file_path or not os.path.exists(record.file_path):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File is not ready or has been deleted.")

    # Strict Path Traversal Prevention: Ensure file strictly resides within TEMP_STORAGE_DIR
    real_storage_dir = os.path.realpath(settings.TEMP_STORAGE_DIR)
    real_file_path = os.path.realpath(record.file_path)
    if os.path.commonpath([real_storage_dir, real_file_path]) != real_storage_dir:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied: file path is outside storage sandbox.")

    clean_fn = sanitize_filename(record.filename or "download")
    ext = record.file_path.split(".")[-1].lower()
    if not clean_fn.endswith(f".{ext}"):
        clean_fn = f"{clean_fn}.{ext}"

    content_types = {
        "mp3": "audio/mpeg",
        "m4a": "audio/mp4",
        "aac": "audio/aac",
        "flac": "audio/flac",
        "wav": "audio/wav",
        "ogg": "audio/ogg",
        "opus": "audio/opus",
        "mp4": "video/mp4",
        "webm": "video/webm",
        "mkv": "video/x-matroska",
    }
    media_type = content_types.get(ext, "application/octet-stream")

    inline = request.query_params.get("inline") == "1" or request.query_params.get("stream") == "1"

    return build_media_download_response(
        file_path=record.file_path,
        filename=clean_fn,
        media_type=media_type,
        range_header=request.headers.get("range"),
        inline=inline,
        extra_headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )

@router.get("/{job_id}/subtitle")
async def download_job_subtitle(job_id: str):
    valid_id = validate_job_id(job_id)
    record = job_manager.get_job(valid_id)
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    if not record:
        if job_manager.is_expired(valid_id):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="Job expired.")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if record.expires_at and now > record.expires_at:
        job_manager.expired_jobs.add(valid_id)
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Job expired.")
    if not record.subtitle_path or not os.path.exists(record.subtitle_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No extracted subtitle file found for this job.")

    real_storage_dir = os.path.realpath(settings.TEMP_STORAGE_DIR)
    real_sub_path = os.path.realpath(record.subtitle_path)
    if os.path.commonpath([real_storage_dir, real_sub_path]) != real_storage_dir:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    clean_sub_name = sanitize_filename(os.path.basename(record.subtitle_path))
    return build_media_download_response(
        file_path=record.subtitle_path,
        filename=clean_sub_name,
        media_type="text/plain; charset=utf-8",
        inline=False,
    )

@router.get("/{job_id}/thumbnail")
async def download_job_thumbnail(job_id: str):
    valid_id = validate_job_id(job_id)
    record = job_manager.get_job(valid_id)
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    if not record:
        if job_manager.is_expired(valid_id):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="Job expired.")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if record.expires_at and now > record.expires_at:
        job_manager.expired_jobs.add(valid_id)
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Job expired.")
    if not record.thumbnail_path or not os.path.exists(record.thumbnail_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No extracted cover image found for this job.")

    real_storage_dir = os.path.realpath(settings.TEMP_STORAGE_DIR)
    real_img_path = os.path.realpath(record.thumbnail_path)
    if os.path.commonpath([real_storage_dir, real_img_path]) != real_storage_dir:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    ext = record.thumbnail_path.rsplit(".", 1)[-1].lower()
    mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(ext, "image/jpeg")
    clean_img_name = sanitize_filename(os.path.basename(record.thumbnail_path))
    return build_media_download_response(
        file_path=record.thumbnail_path,
        filename=clean_img_name,
        media_type=mime,
        inline=False,
    )

@router.delete("/{job_id}")
async def cancel_job(job_id: str):
    valid_id = validate_job_id(job_id)
    success = job_manager.cancel_job(valid_id)
    if not success:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return {"success": True, "message": "Job cancelled and associated files purged."}
