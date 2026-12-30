import subprocess
import threading
import time
from typing import Dict, List, Optional, Callable, Sequence


_LOCK = threading.Lock()
_ACTIVE_PROCS: Dict[str, List[subprocess.Popen]] = {}


def register_process(job_id: Optional[str], proc: subprocess.Popen) -> None:
    if not job_id:
        return
    with _LOCK:
        _ACTIVE_PROCS.setdefault(job_id, []).append(proc)


def unregister_process(job_id: Optional[str], proc: subprocess.Popen) -> None:
    if not job_id:
        return
    with _LOCK:
        lst = _ACTIVE_PROCS.get(job_id)
        if not lst:
            return
        if proc in lst:
            lst.remove(proc)
        if not lst:
            _ACTIVE_PROCS.pop(job_id, None)


def terminate_job_processes(job_id: Optional[str]) -> int:
    """Terminate all active child subprocesses belonging to `job_id` immediately."""
    if not job_id:
        return 0
    with _LOCK:
        procs = list(_ACTIVE_PROCS.get(job_id, []))
    terminated = 0
    for p in procs:
        try:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    p.kill()
                terminated += 1
        except Exception:
            pass
    return terminated


def run_cancellable_subprocess(
    cmd: Sequence[str],
    *,
    job_id: Optional[str] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    cwd: Optional[str] = None,
    timeout: int = 180,
) -> tuple[int, str, bool]:
    """
    Execute a subprocess while allowing immediate termination on job cancellation or timeout.
    Returns `(returncode, stderr_tail, was_cancelled)`.
    """
    proc = subprocess.Popen(
        list(cmd),
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    stderr_chunks: list[str] = []

    def _drain_stderr() -> None:
        if not proc.stderr:
            return
        try:
            while True:
                chunk = proc.stderr.read(2048)
                if not chunk:
                    break
                stderr_chunks.append(chunk)
                if len(stderr_chunks) > 16:
                    del stderr_chunks[: len(stderr_chunks) - 8]
        except Exception:
            pass
        finally:
            try:
                proc.stderr.close()
            except Exception:
                pass

    drainer = threading.Thread(target=_drain_stderr, daemon=True)
    drainer.start()

    register_process(job_id, proc)
    deadline = time.monotonic() + timeout
    cancelled = False
    try:
        while True:
            rc = proc.poll()
            if rc is not None:
                break
            if cancel_check and cancel_check():
                cancelled = True
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                break
            if time.monotonic() > deadline:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                drainer.join(timeout=0.5)
                return -1, f"Process timed out after {timeout}s", False
            time.sleep(0.15)
        drainer.join(timeout=0.5)
        stderr_data = "".join(stderr_chunks)
        return proc.returncode if proc.returncode is not None else -1, stderr_data[-400:], cancelled
    finally:
        unregister_process(job_id, proc)
