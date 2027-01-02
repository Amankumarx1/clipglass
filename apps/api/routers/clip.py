import os
import re
import time
import shutil
import asyncio
import logging
import uuid
from datetime import datetime, timezone
from collections import defaultdict
from fastapi import APIRouter, Request, HTTPException, status, Header, UploadFile, File, Form
from fastapi.responses import FileResponse, StreamingResponse, Response
from sse_starlette.sse import EventSourceResponse
from schemas.clip import (
    ClipJobCreateRequest, ClipJobEventData, ClipMoment,
    ClipMomentUpdateRequest, ClipFeedbackRequest, EditBoxCommandRequest
)
from services.clip_queue_service import clip_job_manager
from services.clip_render_service import render_clip_segment, package_clips_zip
from services.edit_box_service import EditBoxParser
from services.polish_pack_service import get_available_polish_styles
from services.ytdlp_service import validate_youtube_url, validate_blob_media_url
from services.security_service import get_real_client_ip
from services.file_stream import build_media_download_response
from services.redis_store import check_sliding_rate_limit
from app.config import settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/clip", tags=["Auto Clip"])

JOB_ID_REGEX = re.compile(r'^[a-fA-F0-9]{32}$')
CLIP_ID_REGEX = re.compile(r'^[a-zA-Z0-9_-]{1,32}$')

ip_clip_timestamps = defaultdict(list)

def validate_job_id(job_id: str) -> str:
    if not job_id or not JOB_ID_REGEX.match(job_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid clip job ID format."
        )
    return job_id

def validate_clip_id(cid: str) -> str:
    if not cid or not CLIP_ID_REGEX.match(cid):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid clip moment ID format."
        )
    return cid

def _get_active_clip_record(valid_id: str):
    record = clip_job_manager.get_job(valid_id)
    if not record:
        if clip_job_manager.is_expired(valid_id):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="Clip job has expired and ephemeral files were purged.")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip job not found.")
    if record.expires_at and datetime.now(timezone.utc) > record.expires_at:
        clip_job_manager.expired_jobs.add(valid_id)
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Clip job has expired and ephemeral files were purged.")
    return record

def _build_fallback_srt(matched_clip: ClipMoment) -> str:
    if matched_clip.words:
        lines = []
        chunk = []
        idx = 1
        for w in matched_clip.words:
            chunk.append(w)
            if len(chunk) >= 6:
                st = max(0.0, chunk[0].start - matched_clip.start)
                en = max(st + 0.2, chunk[-1].end - matched_clip.start)
                lines.append(f"{idx}\n{_fmt_srt_ts(st)} --> {_fmt_srt_ts(en)}\n{' '.join(x.word for x in chunk)}\n")
                idx += 1
                chunk = []
        if chunk:
            st = max(0.0, chunk[0].start - matched_clip.start)
            en = max(st + 0.2, chunk[-1].end - matched_clip.start)
            lines.append(f"{idx}\n{_fmt_srt_ts(st)} --> {_fmt_srt_ts(en)}\n{' '.join(x.word for x in chunk)}\n")
        return "\n".join(lines)
    dur = max(1.0, matched_clip.end - matched_clip.start)
    text = (matched_clip.transcriptText or matched_clip.hook or matched_clip.title or "Clip").strip()
    return f"1\n00:00:00,000 --> {_fmt_srt_ts(dur)}\n{text}\n"

def _fmt_srt_ts(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000)))
    hrs = ms // 3600000
    ms %= 3600000
    mins = ms // 60000
    ms %= 60000
    secs = ms // 1000
    rem = ms % 1000
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{rem:03d}"

@router.get("/polish-styles")
async def list_polish_styles():
    """Returns available pre-rendered design-time Polish Pack styles."""
    styles = get_available_polish_styles()
    return {"styles": styles}

@router.post("/jobs")
async def create_clip_job(request: Request, body: ClipJobCreateRequest):
    if not body.consent:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "consent-required",
                "title": "Consent Required",
                "explanation": "You must confirm you own this video or have legal permission to clip it.",
                "suggestedAction": "Check the consent checkbox to proceed."
            }
        )

    client_ip = get_real_client_ip(request)

    allowed, retry_after = check_sliding_rate_limit(
        "clip_jobs", client_ip, 600.0, settings.RATE_LIMIT_JOBS_PER_10_MINUTES, ip_clip_timestamps
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
            detail={
                "code": "rate-limited",
                "title": "Job Rate Limit Reached",
                "explanation": f"You can create at most {settings.RATE_LIMIT_JOBS_PER_10_MINUTES} Auto Clip jobs per 10 minutes.",
                "suggestedAction": "Please wait a few minutes before starting a new job."
            }
        )

    if body.blobUrl:
        ok_blob, clean_blob, b_err = validate_blob_media_url(body.blobUrl)
        if not ok_blob or not clean_blob:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=b_err.model_dump() if b_err else "Invalid Vercel Blob media URL."
            )
        body.blobUrl = clean_blob
    else:
        # Bulletproof SSRF & Domain Validation: ensure URL is public YouTube and not private IP / userinfo spoof
        is_valid, canonical_url, err = validate_youtube_url(body.url)
        if not is_valid or not canonical_url:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=err.model_dump() if err else {
                    "code": "invalid-media-url",
                    "title": "Invalid Media URL",
                    "explanation": "Auto Clip supports public YouTube videos (youtube.com, youtu.be) and Instagram Reels (instagram.com/reel/...).",
                    "suggestedAction": "Please paste a valid YouTube video link."
                }
            )
        body.url = canonical_url

    try:
        job_id = clip_job_manager.create_job(body, client_ip)
        return {"jobId": job_id, "message": "Auto Clip job initiated."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))
    except Exception as exc:
        logger.warning("create_clip_job failed type=%s", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to initiate Auto Clip job.")

@router.post("/upload")
async def upload_clip_job(
    request: Request,
    file: UploadFile = File(...),
    consent: bool = Form(True),
    clipCount: int = Form(3),
    minLength: int = Form(15),
    maxLength: int = Form(60),
    reframeMode: str = Form("follow-face"),
    captionPreset: str = Form("viral_pop")
):
    if not consent:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "consent-required",
                "title": "Consent Required",
                "explanation": "You must confirm you own this video or have legal permission to clip it.",
                "suggestedAction": "Check the consent checkbox to proceed."
            }
        )

    client_ip = get_real_client_ip(request)
    with clip_job_manager._lock:
        if clip_job_manager.active_jobs_per_ip.get(client_ip, 0) >= 1:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="An active clipping job is already running for this IP. Please wait for it to complete."
            )

    now = time.time()
    cutoff = now - 600.0
    timestamps = [t for t in ip_clip_timestamps[client_ip] if t > cutoff]
    if len(timestamps) >= settings.RATE_LIMIT_JOBS_PER_10_MINUTES:
        ip_clip_timestamps[client_ip] = timestamps
        retry_after = int(600.0 - (now - timestamps[0]))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(max(1, retry_after))},
            detail={
                "code": "rate-limited",
                "title": "Job Rate Limit Reached",
                "explanation": f"You can create at most {settings.RATE_LIMIT_JOBS_PER_10_MINUTES} Auto Clip jobs per 10 minutes.",
                "suggestedAction": "Please wait a few minutes before starting a new job."
            }
        )
    timestamps.append(now)
    ip_clip_timestamps[client_ip] = timestamps

    # Stream upload with strict size limit
    safe_filename = re.sub(r'[^a-zA-Z0-9_\-\.]', '_', os.path.basename(file.filename or "uploaded.mp4")).lstrip(".") or "uploaded.mp4"
    temp_dir = os.path.join(settings.TEMP_STORAGE_DIR, f"clip_upload_{uuid.uuid4().hex[:8]}")
    os.makedirs(temp_dir, exist_ok=True)
    temp_video_path = os.path.join(temp_dir, safe_filename)

    try:
        total_written = 0
        with open(temp_video_path, "wb") as f_out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > settings.MAX_FILE_SIZE_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"Uploaded file exceeds maximum allowed size of {settings.MAX_FILE_SIZE_BYTES // (1024*1024)} MB."
                    )
                f_out.write(chunk)

        req_body = ClipJobCreateRequest(
            url=f"local://{safe_filename}",
            clipCount=clipCount,
            minLength=minLength,
            maxLength=maxLength,
            reframeMode=reframeMode,
            captionPreset=captionPreset,
            consent=consent
        )

        job_id = clip_job_manager.create_job(
            req_body, client_ip,
            source_video=temp_video_path,
            source_title=safe_filename
        )
        # Relocate uploaded media inside record.job_dir so job cleanup deletes it cleanly
        record = clip_job_manager.get_job(job_id)
        if record:
            moved_path = os.path.join(record.job_dir, safe_filename)
            shutil.move(temp_video_path, moved_path)
            record.source_video = moved_path
            shutil.rmtree(temp_dir, ignore_errors=True)
        return {"jobId": job_id, "message": "Auto Clip job initiated from file upload."}
    except HTTPException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except ValueError as e:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        logger.warning("upload_clip_job failed type=%s", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to process uploaded video.")

@router.post("/jobs/{job_id}/cancel")
async def cancel_clip_job(job_id: str):
    valid_id = validate_job_id(job_id)
    success = clip_job_manager.cancel_job(valid_id)
    if not success:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip job not found or already ended.")
    return {"message": "Clip job cancelled.", "jobId": valid_id}

@router.get("/jobs/{job_id}/events")
async def clip_job_events(job_id: str, request: Request):
    valid_id = validate_job_id(job_id)
    record = _get_active_clip_record(valid_id)

    async def event_generator():
        initial = record.to_event_data()
        yield {"event": "update", "data": initial.model_dump_json()}

        if record.stage in ("ready", "failed", "cancelled"):
            return

        q = asyncio.Queue()
        listener = (asyncio.get_running_loop(), q)
        record.listeners.append(listener)
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield {"event": "update", "data": event.model_dump_json()}
                    if event.stage in ("ready", "failed", "cancelled"):
                        break
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        break
                    yield {"event": "ping", "data": "keep-alive"}
                    if record.stage in ("ready", "failed", "cancelled"):
                        break
        finally:
            if listener in record.listeners:
                record.listeners.remove(listener)

    return EventSourceResponse(event_generator())

@router.get("/jobs/{job_id}/clips")
async def get_job_clips(job_id: str):
    valid_id = validate_job_id(job_id)
    record = _get_active_clip_record(valid_id)
    return {"jobId": valid_id, "stage": record.stage, "clips": record.clips, "error": record.error}

@router.patch("/jobs/{job_id}/clips/{cid}")
async def update_clip_moment(job_id: str, cid: str, body: ClipMomentUpdateRequest):
    valid_id = validate_job_id(job_id)
    valid_cid = validate_clip_id(cid)
    record = _get_active_clip_record(valid_id)

    matched_clip = next((c for c in record.clips if c.clipId == valid_cid), None)
    if not matched_clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip moment not found.")

    cmd_result = None
    if body.command:
        cmd_result = EditBoxParser.parse_and_apply(body.command, matched_clip)

    if body.start is not None: matched_clip.start = body.start
    if body.end is not None: matched_clip.end = body.end
    if body.start is not None or body.end is not None:
        matched_clip.duration = round(matched_clip.end - matched_clip.start, 2)
    if body.hook is not None: matched_clip.hook = body.hook
    if body.title is not None: matched_clip.title = body.title
    if body.hashtags is not None: matched_clip.hashtags = body.hashtags
    if body.reframeMode is not None: matched_clip.reframeMode = body.reframeMode
    if body.captionPreset is not None: matched_clip.captionPreset = body.captionPreset
    if body.platformPreset is not None: matched_clip.platformPreset = body.platformPreset
    if body.polishStyle is not None: matched_clip.polishStyle = body.polishStyle
    if body.fontSize is not None: matched_clip.fontSize = body.fontSize
    if body.verticalPos is not None: matched_clip.verticalPos = body.verticalPos
    if body.highlightColor is not None: matched_clip.highlightColor = body.highlightColor
    if body.fontFamily is not None: matched_clip.fontFamily = body.fontFamily
    if body.animationStyle is not None: matched_clip.animationStyle = body.animationStyle
    if body.smartZoom is not None: matched_clip.smartZoom = body.smartZoom
    if body.kineticPunch is not None: matched_clip.kineticPunch = body.kineticPunch
    if body.audioPolish is not None: matched_clip.audioPolish = body.audioPolish
    if body.transcriptText is not None:
        matched_clip.transcriptText = body.transcriptText
        if body.words is None and body.transcriptText.strip():
            from schemas.clip import TranscriptWord
            tokens = [t for t in body.transcriptText.strip().split() if t]
            dur_clip = max(1.0, matched_clip.end - matched_clip.start)
            step = dur_clip / max(1, len(tokens))
            matched_clip.words = [
                TranscriptWord(
                    word=tok,
                    start=round(matched_clip.start + idx * step, 2),
                    end=round(matched_clip.start + (idx + 1) * step, 2),
                )
                for idx, tok in enumerate(tokens)
            ]
    if body.words is not None: matched_clip.words = body.words
    if body.feedback is not None: matched_clip.feedback = body.feedback

    # Invalidate rendered status on boundary or style edits
    matched_clip.status = 'discovered'
    matched_clip.videoUrl = None

    record.emit_update()
    return {
        "message": "Clip updated successfully",
        "clip": matched_clip,
        "commandResult": cmd_result
    }

@router.post("/jobs/{job_id}/clips/{cid}/command")
async def execute_edit_box_command(job_id: str, cid: str, body: EditBoxCommandRequest):
    """Executes a plain-language edit box command on a clip candidate."""
    valid_id = validate_job_id(job_id)
    valid_cid = validate_clip_id(cid)
    record = clip_job_manager.get_job(valid_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip job not found.")

    matched_clip = next((c for c in record.clips if c.clipId == valid_cid), None)
    if not matched_clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip moment not found.")

    cmd_result = EditBoxParser.parse_and_apply(body.command, matched_clip)
    if cmd_result.success:
        matched_clip.status = 'discovered'
        matched_clip.videoUrl = None
        record.emit_update()

    return {"result": cmd_result, "clip": matched_clip}

@router.post("/jobs/{job_id}/clips/{cid}/feedback")
async def record_clip_feedback(job_id: str, cid: str, body: ClipFeedbackRequest):
    """Records local thumbs up / thumbs down feedback on a clip."""
    valid_id = validate_job_id(job_id)
    valid_cid = validate_clip_id(cid)
    record = clip_job_manager.get_job(valid_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip job not found.")

    matched_clip = next((c for c in record.clips if c.clipId == valid_cid), None)
    if not matched_clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip moment not found.")

    matched_clip.feedback = body.thumb
    record.emit_update()
    return {"message": "Feedback recorded", "clipId": valid_cid, "thumb": body.thumb}

@router.post("/jobs/{job_id}/clips/{cid}/render")
async def render_clip(job_id: str, cid: str):
    valid_id = validate_job_id(job_id)
    valid_cid = validate_clip_id(cid)
    record = _get_active_clip_record(valid_id)

    matched_clip = next((c for c in record.clips if c.clipId == valid_cid), None)
    if not matched_clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip moment not found.")

    source_video = record.source_video or (record.request.url if record.request and not record.request.url.startswith("local://") else None)
    is_remote = source_video and (source_video.startswith("http://") or source_video.startswith("https://"))
    if not source_video or (not is_remote and not os.path.exists(source_video)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Source video is not available.")

    record.source_video = source_video
    matched_clip.status = 'rendering'
    record.emit_update()

    success, mp4_path, err_msg = await asyncio.to_thread(
        render_clip_segment,
        source_video,
        record.job_dir,
        matched_clip,
        job_id=valid_id,
        cancel_check=lambda: record.cancelled,
    )

    if not success or not mp4_path:
        matched_clip.status = 'failed'
        record.emit_update()
        logger.warning("render_clip failed job_id=%s cid=%s", valid_id, valid_cid)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Clip rendering failed. Please try another format or segment.")

    matched_clip.status = 'ready'
    matched_clip.videoUrl = f"/api/clip/jobs/{job_id}/clips/{valid_cid}/download"
    matched_clip.srtUrl = f"/api/clip/jobs/{job_id}/clips/{valid_cid}/srt"
    record.emit_update()

    return {"message": "Clip rendered successfully", "clip": matched_clip}

@router.get("/jobs/{job_id}/clips/{cid}/srt")
async def download_clip_srt(job_id: str, cid: str):
    valid_id = validate_job_id(job_id)
    valid_cid = validate_clip_id(cid)
    record = _get_active_clip_record(valid_id)

    matched_clip = next((c for c in record.clips if c.clipId == valid_cid), None)
    if not matched_clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip moment not found.")

    srt_filename = f"clip_{valid_cid}.srt"
    real_job_dir = os.path.realpath(record.job_dir)
    srt_path = os.path.realpath(os.path.join(record.job_dir, srt_filename))
    if os.path.commonpath([real_job_dir, srt_path]) != real_job_dir:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    if os.path.exists(srt_path):
        return FileResponse(srt_path, media_type="application/x-subrip; charset=utf-8", filename=srt_filename)

    content = _build_fallback_srt(matched_clip)
    return Response(
        content=content,
        media_type="application/x-subrip; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{srt_filename}"'}
    )

@router.get("/jobs/{job_id}/clips/{cid}/stream")
@router.get("/jobs/{job_id}/clips/{cid}/download")
async def download_clip(job_id: str, cid: str, range: str = Header(None)):
    valid_id = validate_job_id(job_id)
    valid_cid = validate_clip_id(cid)
    record = _get_active_clip_record(valid_id)

    mp4_filename = f"clip_{valid_cid}.mp4"
    real_job_dir = os.path.realpath(record.job_dir)
    file_path = os.path.realpath(os.path.join(record.job_dir, mp4_filename))

    # Strict Path Traversal Prevention
    if os.path.commonpath([real_job_dir, file_path]) != real_job_dir:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied: file path outside storage sandbox.")

    if not os.path.exists(file_path):
        matched_clip = next((c for c in record.clips if c.clipId == valid_cid), None)
        if matched_clip:
            source_video = record.source_video or (record.request.url if record.request and not record.request.url.startswith("local://") else None)
            record.source_video = source_video
            success, _, err = await asyncio.to_thread(
                render_clip_segment,
                source_video,
                record.job_dir,
                matched_clip,
                job_id=valid_id,
                cancel_check=lambda: record.cancelled,
            )
            if success and os.path.exists(file_path):
                matched_clip.status = "ready"
                matched_clip.videoUrl = f"/api/clip/jobs/{job_id}/clips/{valid_cid}/download"
                matched_clip.srtUrl = f"/api/clip/jobs/{job_id}/clips/{valid_cid}/srt"
                record.emit_update()
            else:
                logger.warning("download_clip render failed job_id=%s cid=%s", valid_id, valid_cid)
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to render requested clip.")
        else:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rendered clip file not found.")

    return build_media_download_response(
        file_path=file_path,
        filename=mp4_filename,
        media_type="video/mp4",
        range_header=range,
        inline=True,
    )

@router.get("/jobs/{job_id}/export-all")
async def export_all_clips(job_id: str):
    valid_id = validate_job_id(job_id)
    record = _get_active_clip_record(valid_id)

    # Render any unrendered clips first without blocking event loop
    source_video = record.source_video or (record.request.url if record.request and not record.request.url.startswith("local://") else None)
    record.source_video = source_video
    for clip in record.clips:
        if clip.status != 'ready':
            success, _, _ = await asyncio.to_thread(render_clip_segment, source_video, record.job_dir, clip)
            if success:
                clip.status = 'ready'

    zip_path = await asyncio.to_thread(package_clips_zip, record.job_dir, record.clips)
    if not zip_path or not os.path.exists(zip_path):
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to assemble ZIP export bundle.")

    return build_media_download_response(
        file_path=zip_path,
        filename=f"clipglass_{job_id[:8]}_all_clips.zip",
        media_type="application/zip",
        inline=False,
    )
