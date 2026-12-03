"""Background job registry for the AI advisor.

WeChat's ``callContainer`` gateway aborts a request after roughly 15 seconds
(error ``102002``), and its private protocol cannot consume an SSE stream. A
full DeepSeek answer routinely takes longer than 15s, so ``/api/ai/chat-json``
hands the work to a background thread and returns a job id the client polls.

Two storage modes:

* **memory** (default) — a module-level dict, matching the single-process
  ``ThreadingHTTPServer`` deployment. Nothing survives a restart and a poll that
  lands on a different replica returns 404.
* **shared file store** — set ``AI_JOB_STORE_DIR`` to a directory all replicas
  can see (a mounted volume or a network share). Jobs are written with an atomic
  ``os.replace``, so a poll can be answered by any process and a finished job
  survives a restart until its TTL expires.

The file store deliberately reuses the filesystem rather than requiring Redis:
the deployment already has a volume for the Parquet cache, and adding a broker
here would make the reference architecture harder to run, not better. It does
**not** make the store transactional — two processes racing on the same job id
would be last-write-wins — but job ids are per-process unique, so in practice
one writer owns each record.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional


logger = logging.getLogger("dashboard")

JOB_TTL_SECONDS = float(os.environ.get("AI_JOB_TTL_SECONDS", "600"))
MAX_JOBS = int(os.environ.get("AI_MAX_JOBS", "64"))
STORE_DIR = os.environ.get("AI_JOB_STORE_DIR", "").strip()

PENDING = "pending"
DONE = "done"
ERROR = "error"

_lock = threading.RLock()
_jobs: Dict[str, Dict[str, Any]] = {}


def _store_path(job_id: str) -> Optional[Path]:
    """Record path when a shared store is configured, else ``None``."""
    if not STORE_DIR:
        return None
    return Path(STORE_DIR) / f"{job_id}.json"


def _persist_locked(job_id: str, job: Dict[str, Any]) -> None:
    """Write one record atomically so a poller never reads a partial file."""
    path = _store_path(job_id)
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        staging = path.with_suffix(".json.tmp")
        staging.write_text(
            json.dumps({"jobId": job_id, **job}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(staging, path)
    except OSError as exc:
        # A broken shared volume must not fail the answer itself; the client
        # falls back to polling memory (and 404s only if it hits another node).
        logger.warning("AI 任务落盘失败 %s: %s", job_id, exc)


def _read_from_store(job_id: str) -> Optional[Dict[str, Any]]:
    path = _store_path(job_id)
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("AI 任务读取失败 %s: %s", job_id, exc)
        return None
    if not isinstance(data, dict):
        return None
    data.pop("jobId", None)
    return data


def _discard_file(job_id: str) -> None:
    path = _store_path(job_id)
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("AI 任务清理失败 %s: %s", job_id, exc)


def create_job() -> str:
    """Register a new pending job and return its id."""
    with _lock:
        now = time.time()
        # Timestamp + random suffix: a counter alone collides across processes,
        # which matters as soon as the shared store is used by two replicas.
        job_id = f"ai-{int(now * 1000)}-{uuid.uuid4().hex[:8]}"
        _jobs[job_id] = {
            "status": PENDING,
            "createdAt": now,
            "startedAt": now,
            "finishedAt": None,
            "elapsedSeconds": None,
            "answer": None,
            "usage": None,
            "error": None,
        }
        _persist_locked(job_id, _jobs[job_id])
        _reap_locked()
        return job_id


def finish_job(
    job_id: str, *, answer: str | None = None, usage: Any = None, error: str | None = None
) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        now = time.time()
        job["finishedAt"] = now
        job["elapsedSeconds"] = round(now - job.get("createdAt", now), 2)
        if error is not None:
            job["status"] = ERROR
            job["error"] = error
        else:
            job["status"] = DONE
            job["answer"] = answer or ""
            job["usage"] = usage
        _persist_locked(job_id, job)


def snapshot(job_id: str) -> Optional[Dict[str, Any]]:
    """Public view of a job, or ``None`` when unknown/expired."""
    with _lock:
        job = _jobs.get(job_id)
        if job is not None and STORE_DIR and job.get("status") == PENDING:
            # Another replica may own this job; a pending record is the only
            # state worth re-reading, and polling is a few times per answer.
            stored = _read_from_store(job_id)
            if stored is not None:
                job = stored
                _jobs[job_id] = stored
        elif job is None:
            stored = _read_from_store(job_id)
            if stored is None:
                return None
            job = stored
            _jobs[job_id] = stored

        now = time.time()
        if JOB_TTL_SECONDS > 0 and now - job["createdAt"] > JOB_TTL_SECONDS:
            del _jobs[job_id]
            _discard_file(job_id)
            return None
        elapsed = job.get("elapsedSeconds")
        if elapsed is None and job["status"] == PENDING:
            elapsed = round(now - job["createdAt"], 2)
        return {
            "jobId": job_id,
            "status": job["status"],
            "answer": job["answer"],
            "usage": job["usage"],
            "error": job["error"],
            "elapsedSeconds": elapsed,
        }


def job_stats() -> Dict[str, Any]:
    """Return active count and status breakdown of current background jobs."""
    with _lock:
        _reap_locked()
        pending = sum(1 for j in _jobs.values() if j.get("status") == PENDING)
        done = sum(1 for j in _jobs.values() if j.get("status") == DONE)
        error = sum(1 for j in _jobs.values() if j.get("status") == ERROR)
        return {
            "total": len(_jobs),
            "pending": pending,
            "done": done,
            "error": error,
            "store": "file" if STORE_DIR else "memory",
        }


def clear_jobs() -> None:
    """Clear the in-memory registry and any records in the shared store."""
    with _lock:
        _jobs.clear()
        if not STORE_DIR:
            return
        try:
            for path in Path(STORE_DIR).glob("ai-*.json"):
                path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("AI 任务目录清理失败: %s", exc)


def _reap_locked() -> None:
    """Drop expired / overflow jobs (and their files) so the store stays bounded."""
    now = time.time()
    if JOB_TTL_SECONDS > 0:
        expired = [k for k, v in _jobs.items() if now - v["createdAt"] > JOB_TTL_SECONDS]
        for job_id in expired:
            del _jobs[job_id]
            _discard_file(job_id)
    while len(_jobs) > MAX_JOBS:
        oldest = min(_jobs, key=lambda k: _jobs[k]["createdAt"])
        del _jobs[oldest]
        _discard_file(oldest)


def purge_store(max_age_seconds: float | None = None) -> int:
    """Delete records older than the TTL, including other processes' orphans.

    ``_reap_locked`` only knows jobs this process created, so a crashed replica
    can leave files behind forever. Callers sweep the directory on startup.
    """
    if not STORE_DIR:
        return 0
    limit = JOB_TTL_SECONDS if max_age_seconds is None else max_age_seconds
    if limit <= 0:
        return 0
    cutoff = time.time() - limit
    removed = 0
    try:
        for path in Path(STORE_DIR).glob("ai-*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
    except OSError as exc:
        logger.warning("AI 任务目录扫描失败: %s", exc)
    if removed:
        logger.info("清理过期 AI 任务记录 %d 条", removed)
    return removed
