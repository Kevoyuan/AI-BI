"""Primary HTTP server for the AI-BI Web Dashboard.

Serves ``web_dashboard/`` and the live ``/api/dashboard`` endpoint from the
same origin. PosPal credentials are loaded from the project-root ``.env``.

Usage:
    python3 web_dashboard_server.py --host 127.0.0.1 --port 8600
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import mimetypes
import os
import re
import threading
from datetime import date
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

from modules import ai_jobs
from modules.dashboard_snapshots import SnapshotLedger
from modules.dashboard_api import DashboardQuery
from modules.dashboard_cache import (
    BUILDING,
    ERROR,
    STALE,
    get as get_cached_dashboard,
    get_cached,
    start_background_prewarm,
    warmup_status,
)

logger = logging.getLogger("dashboard")


DASHBOARD_SNAPSHOTS = SnapshotLedger()

STATIC_DIR = ROOT / "web_dashboard"


def _env_number(name: str, default: float, minimum: float = 0.0) -> float:
    """Read a numeric env var, falling back to ``default`` on bad input."""
    try:
        value = float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value) or value < minimum:
        return default
    return value


# Upper bound for request bodies. The AI endpoints only carry a question, a
# compact payload and a short history, so anything larger is a mistake or abuse.
MAX_REQUEST_BODY_BYTES = int(_env_number("MAX_REQUEST_BODY_BYTES", 512 * 1024, 1024))
# 0 disables the hard cutoff; set a positive value to bound streaming answers.
AI_STREAM_TIMEOUT_SECONDS = _env_number("AI_STREAM_TIMEOUT_SECONDS", 0, 0)

# The browser owns the transcript and posts the last few turns. The server
# re-validates rather than trusting the client: a buggy or hostile caller can
# post thousands of turns or a single megabyte message, and every one of those
# characters would be billed as input tokens on every tool round.
MAX_HISTORY_MESSAGES = 10
MAX_HISTORY_CONTENT_CHARS = 6000


def _normalize_history(raw: Any) -> list[dict]:
    """Keep only well-formed ``user``/``assistant`` turns within the budget.

    Anything else (wrong container type, unknown role, non-string content,
    empty text) is dropped instead of being coerced, so a malformed client
    cannot smuggle tool-shaped roles into the graph's message list.
    """
    if not isinstance(raw, list):
        return []
    turns: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if role not in ("user", "assistant"):
            continue
        content = item.get("content")
        if not isinstance(content, str):
            continue
        content = content.strip()
        if not content:
            continue
        turns.append({"role": role, "content": content[:MAX_HISTORY_CONTENT_CHARS]})
    return turns[-MAX_HISTORY_MESSAGES:]


class DashboardHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/healthz":
            self._send_json({"ok": True, "service": "retail-bi-api"})
            return
        if parsed.path == "/api/warmup":
            self._send_json({"ok": True, "service": "retail-bi-api", **warmup_status()})
            return
        if parsed.path == "/api/ai/result":
            self._handle_ai_result(parsed.query)
            return
        if parsed.path == "/api/dashboard/diagnosis":
            self._handle_revenue_diagnosis(parsed.query)
            return
        if parsed.path == "/api/dashboard/sample":
            self._handle_sample_dashboard()
            return
        if parsed.path == "/api/dashboard":
            self._handle_dashboard_api(parsed.query)
            return
        if parsed.path == "/api/ai/cost-config":
            self._handle_ai_cost_config()
            return
        self._handle_static(parsed.path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/ai/chat":
            self._handle_ai_chat()
            return
        if parsed.path == "/api/ai/chat-json":
            self._handle_ai_chat_json()
            return
        self._send_json({"error": "not found"}, status=404)

    def _read_json_body(self) -> dict | None:
        raw_length = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw_length)
        except (TypeError, ValueError):
            self._send_json({"error": "invalid Content-Length"}, status=400)
            return None
        if length < 0:
            self._send_json({"error": "invalid Content-Length"}, status=400)
            return None
        if length > MAX_REQUEST_BODY_BYTES:
            self._send_json(
                {"error": f"request body exceeds {MAX_REQUEST_BODY_BYTES} bytes"},
                status=413,
            )
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"error": "request body must be valid JSON"}, status=400)
            return None
        if not isinstance(body, dict):
            self._send_json({"error": "request body must be a JSON object"}, status=400)
            return None
        return body

    def _prepare_ai_request(self, body: dict) -> tuple | None:
        question = str(body.get("question") or "").strip()
        payload = body.get("payload") or {}
        history = _normalize_history(body.get("history"))
        if not question:
            self._send_json({"error": "question is required"}, status=400)
            return None

        if not os.getenv("DEEPSEEK_API_KEY"):
            self._send_json(
                {"error": "DEEPSEEK_API_KEY 未设置，AI 助手不可用"},
                status=503,
            )
            return None

        try:
            from modules.ai_assistant import build_context_from_payload, stream_answer
        except Exception as exc:
            logger.exception("AI 助手模块初始化失败: %s", exc)
            self._send_json(
                {"error": "AI 助手服务初始化失败，请检查服务配置"},
                status=500,
            )
            return None

        label = body.get("range") or ""
        query = _query_from_range(label)
        if label and query is None:
            self._send_json({"error": "所选日期范围无效，请刷新看板", "code": "invalid_range"}, status=422)
            return None

        def unavailable():
            self._send_json({"error": "所选看板数据已失效，请刷新看板后重新提问",
                             "code": "snapshot_expired"}, status=409)

        server_source = False
        if "snapshotId" in body:
            source = DASHBOARD_SNAPSHOTS.read(body["snapshotId"])
            if source is None or (query and (source.get("meta") or {}).get("range") != query.label()):
                unavailable()
                return None
            server_source = True
        elif query is not None:
            # Older clients sent a range, sometimes also a small dashboard payload.
            # Honor that range, even if it is not warm; never substitute this month.
            try:
                source = _get_cached_payload(query, refresh=False)
                server_source = True
            except RuntimeError:
                source = payload
            source_meta = source.get("meta") if isinstance(source, dict) else None
            if not isinstance(source_meta, dict) or source_meta.get("range") != query.label():
                unavailable()
                return None
        elif isinstance(payload, dict) and payload:
            source = payload
        else:
            try:
                source = _get_cached_payload(DashboardQuery.current(), refresh=False)
                server_source = True
            except RuntimeError:
                source = {}

        # Legacy browser-provided payloads lack server-attested identity.
        # Do not let them spoof a snapshot or supply a computed diagnosis.
        if source and isinstance(source.get("meta"), dict) and "snapshotId" not in body:
            source = {**source, "meta": {k: v for k, v in source["meta"].items()
                                         if k not in ("generatedAt", "snapshotId")}}
            source.pop("revenueDiagnosis", None)
        try:
            context = build_context_from_payload(source)
        except Exception:
            logger.exception("构建 AI 上下文失败")
            self._send_json({"error": "经营数据无法解析，请刷新看板后重试"}, status=503)
            return None

        # Policy comes from the same authoritative projection as the answer
        # context, not from caller-provided payloads, flags, or model arguments.
        meta = source.get("meta") if isinstance(source, dict) else None
        sample_only = server_source and isinstance(meta, dict) and meta.get("sourceKind") == "bundled_sample"
        if sample_only:
            stream_answer = partial(stream_answer, sample_only=True)
        # Sample requests must not reopen an existing live tool transcript.
        # Browser-supplied history still supports ordinary sample follow-ups.
        thread_id = None if sample_only or history else body.get("thread_id")
        return question, context, history, thread_id, stream_answer

    def _handle_ai_cost_config(self) -> None:
        try:
            from modules.ai_assistant import get_ai_cost_config

            self._send_json(get_ai_cost_config())
        except Exception as exc:
            logger.exception("读取 AI 费用配置失败: %s", exc)
            self._send_json({"error": "AI 费用配置暂不可用"}, status=500)

    def _handle_ai_chat(self) -> None:
        body = self._read_json_body()
        if body is None:
            return
        prepared = self._prepare_ai_request(body)
        if prepared is None:
            return
        question, context, history, thread_id, stream_answer = prepared
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:

            async def _run() -> None:
                connected = True

                def _send(data: str) -> bool:
                    try:
                        self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        return True
                    except (BrokenPipeError, ConnectionResetError):
                        return False

                async def _consume() -> None:
                    nonlocal connected
                    async for item in stream_answer(
                        question, context, history, thread_id=thread_id
                    ):
                        data = json.dumps(item, ensure_ascii=False)
                        if not _send(data):
                            connected = False
                            return

                try:
                    if AI_STREAM_TIMEOUT_SECONDS > 0:
                        await asyncio.wait_for(_consume(), timeout=AI_STREAM_TIMEOUT_SECONDS)
                    else:
                        await _consume()
                except asyncio.TimeoutError:
                    logger.warning("AI 流式回答超过 %.0f 秒，已终止", AI_STREAM_TIMEOUT_SECONDS)
                    err = json.dumps(
                        {"error": f"AI 查询超过 {AI_STREAM_TIMEOUT_SECONDS:.0f} 秒，已自动停止，请重试"},
                        ensure_ascii=False,
                    )
                    connected = _send(err)
                except Exception:
                    logger.exception("AI 流式回答失败")
                    err = json.dumps(
                        {"error": "AI 服务暂时不可用，请稍后重试"}, ensure_ascii=False
                    )
                    connected = _send(err)
                if connected:
                    _send("[DONE]")

            loop.run_until_complete(_run())
        finally:
            try:
                loop.close()
            except Exception:
                pass

    def _handle_ai_chat_json(self) -> None:
        """Submit an AI answer job for native mini-program clients.

        The browser keeps using SSE. WeChat's private protocol cannot consume a
        stream and aborts at ~15s (``102002``), while a full answer often takes
        longer — so the stream is collected in a background thread and the
        client polls ``/api/ai/result``.

        Responds 202 ``{"jobId": ..., "status": "pending"}``. Posting back the
        ``jobId`` (instead of a question) returns the job snapshot directly.
        """
        body = self._read_json_body()
        if body is None:
            return
        job_id = str(body.get("jobId") or "").strip()
        if job_id:
            snapshot = ai_jobs.snapshot(job_id)
            if snapshot is None:
                self._send_json({"error": "AI 任务不存在或已过期"}, status=404)
            else:
                self._send_json(snapshot)
            return

        prepared = self._prepare_ai_request(body)
        if prepared is None:
            return
        question, context, history, thread_id, stream_answer = prepared

        job_id = ai_jobs.create_job()

        async def _collect() -> dict:
            tokens: list[str] = []
            usage = None
            async for item in stream_answer(
                question, context, history, thread_id=thread_id
            ):
                if item.get("error"):
                    # Return the message instead of raising: the generic handler
                    # below would replace an actionable hint ("拆成更具体的问题")
                    # with a useless "服务暂时不可用".
                    return {
                        "answer": "",
                        "usage": item.get("usage"),
                        "error": str(item["error"]),
                    }
                if item.get("token"):
                    tokens.append(str(item["token"]))
                if item.get("usage"):
                    usage = item["usage"]
            return {"answer": "".join(tokens), "usage": usage, "error": None}

        def _run() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                if AI_STREAM_TIMEOUT_SECONDS > 0:
                    result = loop.run_until_complete(
                        asyncio.wait_for(_collect(), timeout=AI_STREAM_TIMEOUT_SECONDS)
                    )
                else:
                    result = loop.run_until_complete(_collect())
                if result.get("error"):
                    ai_jobs.finish_job(job_id, error=result["error"])
                else:
                    ai_jobs.finish_job(
                        job_id, answer=result["answer"], usage=result["usage"]
                    )
            except asyncio.TimeoutError:
                ai_jobs.finish_job(
                    job_id,
                    error=f"AI 查询超过 {AI_STREAM_TIMEOUT_SECONDS:.0f} 秒，请重试",
                )
            except Exception:
                logger.exception("AI JSON 回答失败")
                ai_jobs.finish_job(
                    job_id, error="AI 服务暂时不可用，请稍后重试"
                )
            finally:
                try:
                    loop.close()
                except Exception:
                    pass

        threading.Thread(target=_run, name=f"ai-job-{job_id}", daemon=True).start()
        self._send_json({"jobId": job_id, "status": ai_jobs.PENDING}, status=202)

    def _handle_ai_result(self, query_string: str) -> None:
        snapshot = ai_jobs.snapshot(parse_qs(query_string).get("jobId", [""])[0])
        if snapshot is None:
            self._send_json({"error": "AI 任务不存在或已过期"}, status=404)
            return
        self._send_json(snapshot)

    def _handle_revenue_diagnosis(self, query_string: str) -> None:
        snapshot_id = parse_qs(query_string).get("snapshotId", [""])[0]
        if not snapshot_id:
            self._send_json({"error": "snapshotId is required"}, status=400)
            return
        source = DASHBOARD_SNAPSHOTS.read(snapshot_id)
        if source is None:
            self._send_json({"error": "所选看板数据已失效，请刷新看板",
                             "code": "snapshot_expired"}, status=409)
            return
        diagnosis = source.get("revenueDiagnosis")
        if diagnosis is None:
            from modules.revenue_diagnosis import diagnose_revenue_change
            diagnosis = diagnose_revenue_change(None, None, reason="comparison_unavailable")
        self._send_json({**diagnosis, "snapshotId": snapshot_id})

    def _handle_sample_dashboard(self) -> None:
        try:
            from modules.demo_dashboard import get_sample_dashboard
            payload = dict(get_sample_dashboard())
            payload["snapshotId"] = DASHBOARD_SNAPSHOTS.remember(payload)
        except Exception:
            logger.exception("bundled sample dashboard unavailable")
            self._send_json({"error": "脱敏样本暂不可用"}, status=503)
            return
        self._send_json(payload)

    def _handle_dashboard_api(self, query_string: str) -> None:
        query = parse_qs(query_string)
        current = DashboardQuery.current()
        preset = query.get("preset", [""])[0]
        if preset in (
            "today",
            "yesterday",
            "before_yesterday",
            "day_before_yesterday",
            "week",
            "last_week",
            "month",
            "last_month",
        ):
            q = DashboardQuery.from_preset(preset)
        else:
            year = _int_param(query, "year", current.year)
            month = _int_param(query, "month", current.month)
            q = DashboardQuery(year=year, month=month)

        # Optional explicit date override.
        # Supports both API-style date_from/date_to and short from/to aliases.
        date_from = _first_param(query, "date_from", "from", "start_date", "start")
        date_to = _first_param(query, "date_to", "to", "end_date", "end")
        if date_from or date_to:
            if not (date_from and date_to):
                self._send_json(
                    {"error": "date_from and date_to must be provided together"},
                    status=400,
                )
                return
            try:
                parsed_from = date.fromisoformat(date_from)
                parsed_to = date.fromisoformat(date_to)
            except ValueError:
                self._send_json({"error": "dates must use YYYY-MM-DD"}, status=400)
                return
            if parsed_from > parsed_to:
                self._send_json(
                    {"error": "date_from cannot be later than date_to"}, status=400
                )
                return
            q = DashboardQuery(
                year=_int_param(query, "year", q.year),
                month=_int_param(query, "month", q.month),
                date_from=date_from,
                date_to=date_to,
            )
        refresh = query.get("refresh", ["0"])[0] == "1"
        # The mini program only renders a handful of sections; ``compact=1``
        # drops the raw row dump so the response stays small enough to clear
        # the WeChat gateway quickly.
        compact = query.get("compact", ["0"])[0] == "1"

        try:
            state, payload = get_cached_dashboard(q, refresh=refresh)
        except Exception:
            logger.exception("dashboard payload failed: %s", q.label())
            self._send_json(
                {"error": "经营数据暂时不可用，请稍后重试", "type": "internal_error"},
                status=500,
            )
            return

        if state == BUILDING:
            self._send_json(
                {
                    "status": BUILDING,
                    "cacheState": BUILDING,
                    "message": "经营数据正在准备中，请稍后重试",
                    "range": q.label(),
                },
                status=202,
            )
            return

        if state == ERROR or payload is None:
            self._send_json(
                {
                    "error": "经营数据暂时不可用，请稍后重试",
                    "cacheState": ERROR,
                    "range": q.label(),
                },
                status=503,
            )
            return

        payload["snapshotId"] = DASHBOARD_SNAPSHOTS.remember(payload)
        payload["cacheState"] = state
        if compact:
            payload.pop("raw", None)
        if state == STALE:
            # Tell the client it can poll again to pick up the refresh.
            payload["retryAfter"] = 3
        self._send_json(payload)

    def _handle_static(self, path: str) -> None:
        rel_path = path.lstrip("/") or "index.html"
        if rel_path == "dashboard":
            rel_path = "index.html"

        static_root = STATIC_DIR.resolve()
        try:
            target = (static_root / rel_path).resolve()
            # Component-wise containment check: a plain string prefix test
            # would accept ``../web_dashboard_server.py`` when the static root
            # happens to share a prefix with the resolved path.
            target.relative_to(static_root)
        except (ValueError, OSError):
            target = static_root / "index.html"

        if not target.exists():
            target = static_root / "index.html"

        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        content = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, payload: object, status: int = 200) -> None:
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format: str, *args: object) -> None:
        print("%s - %s" % (self.address_string(), format % args))


def _int_param(query: dict[str, list[str]], key: str, default: int) -> int:
    try:
        return int(query.get(key, [str(default)])[0])
    except (TypeError, ValueError):
        return default


def _first_param(query: dict[str, list[str]], *keys: str) -> str | None:
    for key in keys:
        value = query.get(key, [""])[0].strip()
        if value:
            return value
    return None


def _query_from_range(range_str: str) -> DashboardQuery | None:
    """Parse a dashboard ``meta.range`` label back into a DashboardQuery.

    Accepts presets, calendar months, single days, and closed date ranges.
    Invalid dates and reversed ranges return None.
    """
    if not range_str:
        return None
    label = str(range_str).strip()
    if label in (
        "today",
        "yesterday",
        "before_yesterday",
        "day_before_yesterday",
        "week",
        "last_week",
        "month",
        "last_month",
    ):
        return DashboardQuery.from_preset(label)
    m = re.fullmatch(r"(\d{4})-(\d{2})", label)
    try:
        if m:
            start = date(int(m[1]), int(m[2]), 1)
            return DashboardQuery(year=start.year, month=start.month)
        m = re.fullmatch(
            r"(\d{4}-\d{2}-\d{2})(?:\s*(?:→|至|~|-)\s*(\d{4}-\d{2}-\d{2}))?", label
        )
        if m:
            start, end = date.fromisoformat(m[1]), date.fromisoformat(m[2] or m[1])
            if start <= end:
                return DashboardQuery(year=start.year, month=start.month,
                                      date_from=start.isoformat(), date_to=end.isoformat())
    except ValueError:
        pass
    return None


def _get_cached_payload(query: DashboardQuery, refresh: bool = False) -> dict:
    """Return a warm dashboard payload for secondary consumers (AI context).

    Never blocks on the PosPal pipeline — that blows the ~15s WeChat gateway
    ceiling. Raises when nothing is cached yet so callers can fall back to an
    empty context while the background prewarm finishes.
    """
    cached = get_cached(query)
    if cached is not None:
        return cached
    raise RuntimeError("看板数据尚未就绪")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8600)
    parser.add_argument(
        "--no-prewarm", action="store_true", help="禁用启动时的后台数据预热"
    )
    args = parser.parse_args()

    if not args.no_prewarm:
        start_background_prewarm()
    ai_jobs.purge_store()
    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    logger.info("Dashboard running at http://localhost:%d", args.port)
    server.serve_forever()


if __name__ == "__main__":
    main()
