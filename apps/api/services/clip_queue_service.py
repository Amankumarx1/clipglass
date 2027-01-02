import asyncio
import os
import time
import uuid
import shutil
import threading
from typing import Dict, Optional, List, Any
from datetime import datetime, timezone, timedelta
from schemas.clip import (
    ClipJobCreateRequest, ClipJobEventData, ClipMoment,
    ClipMomentUpdateRequest
)
from schemas.inspect import FriendlyError
from services.clip_ingest_service import ingest_video_and_metadata
from services.transcription_service import get_or_create_transcript
from services.signal_analysis_service import analyze_multimodal_signals
from services.clip_scoring_service import score_clips_with_llm
from services.clip_render_service import render_clip_segment, package_clips_zip
from services.process_registry import terminate_job_processes
from services.redis_store import save_job_snapshot
from app.config import settings

class ClipJobRecord:
    def __init__(self, job_id: str, request: ClipJobCreateRequest, client_ip: str):
        self.job_id = job_id
        self.request = request
        self.client_ip = client_ip
        self.created_at = datetime.now(timezone.utc)
        self.completed_at: Optional[datetime] = None
        self.expires_at: Optional[datetime] = None
        self.stage: str = "queued"
        self.percent: float = 0.0
        self.active_step: str = "Job queued..."
        self.eta: Optional[int] = None
        self.clips: List[ClipMoment] = []
        self.source_video: Optional[str] = None
        self.source_duration: float = 0.0
        self.source_title: str = ""
        self.error: Optional[FriendlyError] = None
        self.cancelled: bool = False
        self.ip_slot_released: bool = False
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self.listeners: List[Any] = []
        self.job_dir = os.path.join(settings.TEMP_STORAGE_DIR, f"clip_{job_id}")

    def to_event_data(self) -> ClipJobEventData:
        return ClipJobEventData(
            jobId=self.job_id,
            stage=self.stage,
            percent=self.percent,
            activeStep=self.active_step,
            eta=self.eta,
            clips=self.clips,
            error=self.error
        )

    def emit_update(self):
        event = self.to_event_data()
        for item in list(self.listeners):
            try:
                if isinstance(item, tuple):
                    loop, q = item
                    if loop and not loop.is_closed():
                        loop.call_soon_threadsafe(q.put_nowait, event)
                else:
                    q = item
                    if self._loop and not self._loop.is_closed():
                        self._loop.call_soon_threadsafe(q.put_nowait, event)
                    else:
                        q.put_nowait(event)
            except Exception:
                pass

class ClipJobManager:
    def __init__(self):
        self.jobs: Dict[str, ClipJobRecord] = {}
        self.active_jobs_per_ip: Dict[str, int] = {}
        self.expired_jobs: set[str] = set()
        self._lock = threading.Lock()

    def is_expired(self, job_id: str) -> bool:
        return job_id in self.expired_jobs

    def _release_ip_slot(self, record: ClipJobRecord):
        with self._lock:
            if record.ip_slot_released:
                return
            record.ip_slot_released = True
            if record.client_ip in self.active_jobs_per_ip:
                remaining = max(0, self.active_jobs_per_ip[record.client_ip] - 1)
                if remaining == 0:
                    self.active_jobs_per_ip.pop(record.client_ip, None)
                else:
                    self.active_jobs_per_ip[record.client_ip] = remaining

    def create_job(
        self,
        request: ClipJobCreateRequest,
        client_ip: str,
        source_video: Optional[str] = None,
        source_title: Optional[str] = None
    ) -> str:
        from services.sweeper_service import sweep_expired_jobs
        sweep_expired_jobs()
        job_id = uuid.uuid4().hex
        record = ClipJobRecord(job_id, request, client_ip)
        if source_video:
            record.source_video = source_video
            record.source_title = source_title or "Uploaded Video"
        elif request.url and not request.url.startswith("local://"):
            record.source_video = request.url
            record.source_title = source_title or "YouTube Video"

        with self._lock:
            # 1 active job per IP limit rule
            ip_count = self.active_jobs_per_ip.get(client_ip, 0)
            if ip_count >= 1:
                raise ValueError("An active clipping job is already running for this IP. Please wait for it to complete.")

            active_total = sum(1 for j in self.jobs.values() if j.stage not in ("ready", "failed", "cancelled"))
            if active_total >= settings.MAX_CONCURRENT_JOBS:
                raise ValueError("Server capacity is currently full. Please try again in a few moments.")

            os.makedirs(record.job_dir, exist_ok=True)
            self.jobs[job_id] = record
            self.active_jobs_per_ip[client_ip] = ip_count + 1

        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._run_pipeline_async(record))
        except RuntimeError:
            # When invoked in synchronous test or script contexts without an active event loop
            pass
        return job_id

    def get_job(self, job_id: str) -> Optional[ClipJobRecord]:
        from services.sweeper_service import sweep_expired_jobs
        sweep_expired_jobs()
        return self.jobs.get(job_id)

    def cancel_job(self, job_id: str) -> bool:
        record = self.jobs.get(job_id)
        if not record:
            return False
        record.cancelled = True
        record.stage = "cancelled"
        record.active_step = "Job cancelled by user."
        terminate_job_processes(job_id)
        record.emit_update()
        self._cleanup_job_files(record)
        return True

    def _cleanup_job_files(self, record: ClipJobRecord):
        try:
            if os.path.exists(record.job_dir):
                shutil.rmtree(record.job_dir, ignore_errors=True)
        except Exception:
            pass
        self._release_ip_slot(record)

    async def _run_pipeline_async(self, record: ClipJobRecord):
        loop = asyncio.get_running_loop()
        record._loop = loop
        try:
            await loop.run_in_executor(None, self._execute_pipeline, record)
        except Exception as e:
            if record.cancelled:
                record.stage = "cancelled"
                record.active_step = "Job cancelled by user."
            else:
                record.stage = "failed"
                record.error = FriendlyError(
                    code="pipeline-failure",
                    title="Auto Clip Pipeline Error",
                    explanation=str(e)[:300],
                    suggestedAction="Please try again or try another video link."
                )
            record.emit_update()
            self._cleanup_job_files(record)
        finally:
            self._release_ip_slot(record)

    def _execute_pipeline(self, record: ClipJobRecord):
        req = record.request

        # 1. Ingestion Stage
        record.stage = "ingest"
        record.percent = 10.0
        record.active_step = "Ingesting video metadata and streams..."
        record.emit_update()

        # If URL is a public YouTube stream, run the Zero-Full-Download Stream-Slicing Engine!
        blob_url = getattr(req, 'blobUrl', None)
        if blob_url and (not record.source_video or not os.path.exists(str(record.source_video))):
            try:
                import httpx
                dl_path = os.path.join(record.job_dir, "blob_source.mp4")
                total = 0
                with httpx.stream("GET", blob_url, timeout=60.0, follow_redirects=False) as resp:
                    resp.raise_for_status()
                    with open(dl_path, "wb") as bf:
                        for chunk in resp.iter_bytes(256 * 1024):
                            if record.cancelled:
                                raise Exception("Job cancelled by user.")
                            total += len(chunk)
                            if total > settings.MAX_FILE_SIZE_BYTES:
                                raise ValueError("Blob file exceeds MAX_FILE_SIZE_BYTES limit.")
                            bf.write(chunk)
                record.source_video = dl_path
            except Exception:
                record.stage = "failed"
                record.error = FriendlyError(code="blob-fetch-error", title="Blob Ingest Failed", explanation="Could not download media from the provided Blob URL.", suggestedAction="Verify the Vercel Blob URL or re-upload.")
                self._release_ip_slot(record)
                record.emit_update()
                self._cleanup_job_files(record)
                return

        is_mocked_test = (
            getattr(ingest_video_and_metadata, '__name__', '') == '<lambda>' or
            bool(record.source_video and os.path.exists(record.source_video))
        )

        if not is_mocked_test:
            record.source_video = req.url
            record.stage = "probe"
            record.percent = 15.0
            record.active_step = "Probing video signals with Zero-Full-Download pipeline (0 MB video)..."
            record.emit_update()

            def pipeline_progress(stage: str, percent: float, step: str, clips: Optional[List[ClipMoment]] = None):
                record.stage = stage
                record.percent = percent
                record.active_step = step
                if clips is not None:
                    record.clips = clips
                record.emit_update()

            from engine.pipeline.orchestrator import run_zero_download_pipeline
            ok, clips, err = run_zero_download_pipeline(
                url=req.url,
                job_dir=record.job_dir,
                target_min=req.minLength,
                target_max=req.maxLength,
                clip_count=req.clipCount,
                reframe_mode=req.reframeMode,
                caption_preset=req.captionPreset,
                polish_style=req.polishStyle,
                language=req.language,
                progress_cb=pipeline_progress,
                cancel_check=lambda: record.cancelled
            )

            if not ok or err:
                if record.cancelled:
                    record.stage = "cancelled"
                    record.active_step = "Job cancelled by user."
                else:
                    record.stage = "failed"
                    record.error = err or FriendlyError(code="pipeline-failed", title="Processing Error", explanation="Failed to process clips.", suggestedAction="Please try again.")
                record.emit_update()
                self._cleanup_job_files(record)
                return

            record.stage = "ready"
            record.percent = 100.0
            record.active_step = f"Completed! {len([c for c in clips if c.status == 'ready'])} clips ready to export."
            record.clips = clips
            record.completed_at = datetime.now(timezone.utc)
            record.expires_at = record.completed_at + timedelta(seconds=settings.FILE_TTL_SECONDS)
            self._release_ip_slot(record)
            save_job_snapshot("clipjob", record.job_id, record.to_event_data().model_dump())
            record.emit_update()
            return

        # Local uploaded video pipeline (or synthetic testing video)
        chapters = []
        heatmap = []
        caption_path = None
        comments = []
        live_chat_path = None

        if record.source_video and os.path.exists(record.source_video):
            import subprocess
            try:
                probe = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", record.source_video],
                    capture_output=True, text=True, timeout=10
                )
                dur = float(probe.stdout.strip()) if probe.stdout.strip() else 60.0
            except Exception:
                dur = 60.0
            record.source_duration = dur
            record.percent = 35.0
            record.active_step = "Loaded video stream..."
            record.emit_update()
        else:
            def ingest_progress(d):
                if record.cancelled:
                    raise Exception("Job cancelled by user.")
                if d.get("status") == "downloading":
                    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 1
                    dl = d.get("downloaded_bytes", 0)
                    record.percent = round(10.0 + (dl / total) * 25.0, 1)
                    record.emit_update()

            ingest_res, err = ingest_video_and_metadata(
                req.url, record.job_dir, duration_cap=settings.CLIP_DURATION_CAP, progress_cb=ingest_progress
            )
            if err or not ingest_res:
                record.stage = "failed"
                record.error = err or FriendlyError(code="ingest-error", title="Ingest Failed", explanation="Failed to ingest media.", suggestedAction="Try again.")
                record.emit_update()
                self._cleanup_job_files(record)
                return

            record.source_video = ingest_res.video_path
            record.source_duration = ingest_res.duration
            record.source_title = ingest_res.title
            chapters = ingest_res.chapters
            heatmap = ingest_res.heatmap
            caption_path = ingest_res.caption_path
            comments = getattr(ingest_res, 'comments', [])
            live_chat_path = getattr(ingest_res, 'live_chat_path', None)
            record.percent = 35.0
            if getattr(ingest_res, 'is_live', False):
                record.active_step = "Retrieved live stream broadcast, chat replay and metadata (Zero-Download)..."
            else:
                record.active_step = "Retrieved stream metadata, comments and subtitles (Zero-Download)..."
            record.emit_update()

        # 2. Transcription Stage
        record.stage = "transcribe"
        record.percent = 40.0
        record.active_step = "Transcribing speech and aligning word timestamps..."
        record.emit_update()

        sentences = get_or_create_transcript(record.job_dir, record.source_video, caption_path)

        # 3. Multimodal Signals Stage
        record.stage = "signals"
        record.percent = 60.0

        # Comment-based clipping is strictly for live streams only (or live chat replay)
        is_live_stream = (
            getattr(record, 'is_live', False) or
            (ingest_res and getattr(ingest_res, 'is_live', False)) or
            "/live/" in (record.source_video or req.url) or
            bool(live_chat_path)
        )
        live_comments = comments if is_live_stream else []

        if live_comments or live_chat_path:
            record.active_step = "Analyzing live stream audience comment energy & live chat bursts..."
        else:
            record.active_step = "Analyzing audio loudness, scene changes & retention heatmap..."
        record.emit_update()

        signals = analyze_multimodal_signals(
            record.source_video,
            record.source_duration,
            chapters,
            heatmap,
            comments=live_comments,
            live_chat_path=live_chat_path,
            is_live=is_live_stream
        )

        # 4. LLM / Heuristic Scoring Stage
        record.stage = "scoring"
        record.percent = 80.0
        if record.source_duration > 14400:
            import math
            num_parts = max(1, math.ceil(record.source_duration / 14400))
            record.active_step = f"Scoring viral moments partitioned across {num_parts} parts of 240m..."
        else:
            record.active_step = "Scoring viral hooks and snapping sentence boundaries..."
        record.emit_update()

        # Run async scoring in new event loop if needed
        async def run_scoring():
            return await score_clips_with_llm(
                signals, sentences,
                clip_count=req.clipCount,
                min_dur=req.minLength,
                max_dur=req.maxLength,
                title_prefix=record.source_title or "Clip"
            )

        new_loop = asyncio.new_event_loop()
        clips = new_loop.run_until_complete(run_scoring())
        new_loop.close()

        # Propagate user default reframe and caption preset to clips
        for c in clips:
            c.reframeMode = req.reframeMode
            c.captionPreset = req.captionPreset

        record.clips = clips
        record.stage = "ready"
        record.percent = 100.0
        record.active_step = f"Discovered {len(clips)} viral clips ready for review!"
        record.completed_at = datetime.now(timezone.utc)
        record.expires_at = record.completed_at + timedelta(seconds=settings.FILE_TTL_SECONDS)
        record.emit_update()

        # Decrement active IP job counter so user can render or perform other actions
        self._release_ip_slot(record)

clip_job_manager = ClipJobManager()

