"""Trace Viewer — standalone FastAPI app for visualizing agent traces.

Usage:
    python -m src.trace_viewer.server
    TRACE_JSONL_PATH=traces.jsonl python -m src.trace_viewer.server
"""
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Ensure project root is on sys.path so `from src.*` imports work
# whether launched via `python -m src.trace_viewer.server` or directly.
_project_root = str(Path(__file__).resolve().parents[2])
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)

# ── Config ──────────────────────────────────────────────────────────────────

JSONL_PATH = os.getenv("TRACE_JSONL_PATH", "traces.jsonl")
PORT = int(os.getenv("TRACE_VIEWER_PORT", "8001"))

# ── Data Store ──────────────────────────────────────────────────────────────

_traces: list[dict] = []
_trace_index: dict[str, dict] = {}
_span_index: dict[str, dict] = {}
_session_index: dict[str, list[str]] = {}


def _load_jsonl(path: str) -> list[dict[str, Any]]:
    """Load all JSON objects from a JSONL file."""
    traces = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    traces.append(json.loads(line))
                except json.JSONDecodeError:
                    logger.warning("Skipping invalid JSON line")
    except FileNotFoundError:
        logger.warning("File not found: %s", path)
    return traces


def _rebuild_indexes():
    """Parse JSONL and rebuild all indexes."""
    global _traces, _trace_index, _span_index, _session_index
    _traces = _load_jsonl(JSONL_PATH)
    _trace_index = {}
    _span_index = {}
    _session_index = {}

    for trace in _traces:
        tid = trace.get("trace_id", "")
        _trace_index[tid] = trace

        gid = trace.get("group_id", "")
        _session_index.setdefault(gid, []).append(tid)

        for span in trace.get("spans", []):
            sid = span.get("id", "")
            if sid:
                _span_index[sid] = span

    logger.info("Loaded %d traces, %d spans from %s", len(_traces), len(_span_index), JSONL_PATH)


def _trace_summary(trace: dict) -> dict:
    """Extract a lightweight summary from a trace (no span details)."""
    spans = trace.get("spans", [])
    started_at = None
    ended_at = None
    error_count = 0
    agents = set()
    intent = (trace.get("metadata") or {}).get("intent", "")

    for span in spans:
        sd = span.get("span_data", {})
        if sd.get("type") == "agent":
            agents.add(sd.get("name", ""))
        if span.get("error"):
            error_count += 1
        sa = span.get("started_at", "")
        ea = span.get("ended_at", "")
        if sa and sa == str(sa):  # not the trace_id placeholder
            try:
                t = datetime.fromisoformat(sa)
                if started_at is None or t < started_at:
                    started_at = t
            except (ValueError, TypeError):
                pass
        if ea and ea == str(ea):
            try:
                t = datetime.fromisoformat(ea)
                if ended_at is None or t > ended_at:
                    ended_at = t
            except (ValueError, TypeError):
                pass

    duration = (ended_at - started_at).total_seconds() if started_at and ended_at else 0

    return {
        "trace_id": trace.get("trace_id", ""),
        "workflow_name": trace.get("workflow_name", ""),
        "group_id": trace.get("group_id", ""),
        "intent": intent,
        "span_count": len(spans),
        "error_count": error_count,
        "agents": sorted(agents),
        "started_at": started_at.isoformat() if started_at else None,
        "duration": round(duration, 2),
    }


def _strip_generation_io(trace: dict) -> dict:
    """Return a copy of the trace with generation I/O replaced by size markers."""
    import copy
    result = copy.deepcopy(trace)
    for span in result.get("spans", []):
        sd = span.get("span_data", {})
        if sd.get("type") == "generation":
            inp = sd.get("input")
            out = sd.get("output")
            sd["input"] = {"_stripped": True, "size": len(json.dumps(inp, default=str))} if inp else None
            sd["output"] = {"_stripped": True, "size": len(json.dumps(out, default=str))} if out else None
    return result


# ── FastAPI App ─────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app):
    _rebuild_indexes()
    yield

app = FastAPI(title="Trace Viewer", version="0.1.0", lifespan=lifespan)


# ── API Endpoints ───────────────────────────────────────────────────────────


@app.get("/api/stats")
def api_stats(reload: bool = False):
    if reload:
        _rebuild_indexes()
    from src.agent_core.trace_metrics import extract_metrics
    return extract_metrics(JSONL_PATH)


@app.get("/api/traces")
def api_traces(session: str = "", has_errors: bool = False, reload: bool = False):
    if reload:
        _rebuild_indexes()
    summaries = [_trace_summary(t) for t in _traces]
    if session:
        summaries = [s for s in summaries if s["group_id"] == session]
    if has_errors:
        summaries = [s for s in summaries if s["error_count"] > 0]
    return summaries


@app.get("/api/traces/{trace_id}")
def api_trace_detail(trace_id: str):
    trace = _trace_index.get(trace_id)
    if not trace:
        return {"error": "Trace not found"}
    return _strip_generation_io(trace)


@app.get("/api/spans/{span_id}/io")
def api_span_io(span_id: str, truncate: int = 5000):
    span = _span_index.get(span_id)
    if not span:
        return {"error": "Span not found"}
    sd = span.get("span_data", {})

    def _truncate_str(s: str) -> str:
        if len(s) > truncate:
            return s[:truncate] + f"\n... (truncated, total {len(s)} chars)"
        return s

    def _truncate_input(val):
        """Truncate generation input: shorten long message content but preserve structure."""
        if val is None:
            return None
        if isinstance(val, list):
            result = []
            for item in val:
                if isinstance(item, dict) and "content" in item:
                    content = item["content"]
                    if isinstance(content, str) and len(content) > truncate:
                        item = {**item, "content": _truncate_str(content)}
                    elif isinstance(content, list):
                        # Truncate each content part
                        item = {**item, "content": [
                            {**c, "text": _truncate_str(c["text"])} if isinstance(c, dict) and "text" in c and len(c["text"]) > truncate else c
                            for c in content
                        ]}
                    result.append(item)
                else:
                    s = json.dumps(item, default=str, ensure_ascii=False)
                    result.append(_truncate_str(s) if len(s) > truncate else item)
            return result
        # Fallback for non-list input
        s = json.dumps(val, default=str, ensure_ascii=False)
        if len(s) > truncate:
            return _truncate_str(s)
        return val

    def _truncate_output(val):
        """Truncate generation output: shorten text content but preserve structure."""
        if val is None:
            return None
        if isinstance(val, list):
            result = []
            for resp in val:
                if isinstance(resp, dict) and "output" in resp:
                    new_resp = {k: v for k, v in resp.items() if k != "output"}
                    new_items = []
                    for item in resp.get("output", []):
                        if isinstance(item, dict) and item.get("type") == "message":
                            # Truncate text in message content
                            new_content = []
                            for c in (item.get("content", []) if isinstance(item.get("content"), list) else []):
                                if isinstance(c, dict) and "text" in c and len(c.get("text", "")) > truncate:
                                    new_content.append({**c, "text": _truncate_str(c["text"])})
                                else:
                                    new_content.append(c)
                            new_items.append({**item, "content": new_content})
                        else:
                            new_items.append(item)
                    new_resp["output"] = new_items
                    result.append(new_resp)
                else:
                    s = json.dumps(resp, default=str, ensure_ascii=False)
                    result.append(_truncate_str(s) if len(s) > truncate else resp)
            return result
        s = json.dumps(val, default=str, ensure_ascii=False)
        if len(s) > truncate:
            return _truncate_str(s)
        return val

    return {
        "span_id": span_id,
        "type": sd.get("type", ""),
        "name": sd.get("name", ""),
        "input": _truncate_input(sd.get("input")),
        "output": _truncate_output(sd.get("output")),
    }


@app.get("/api/sessions")
def api_sessions():
    sessions = []
    for gid, trace_ids in _session_index.items():
        traces = [_trace_index[tid] for tid in trace_ids if tid in _trace_index]
        summaries = [_trace_summary(t) for t in traces]
        started = [s["started_at"] for s in summaries if s["started_at"]]
        sessions.append({
            "group_id": gid,
            "trace_count": len(traces),
            "started_at": min(started) if started else None,
            "duration": sum(s["duration"] for s in summaries),
            "total_spans": sum(s["span_count"] for s in summaries),
        })
    return sorted(sessions, key=lambda s: s["started_at"] or "")


@app.get("/api/sessions/{group_id}")
def api_session_detail(group_id: str):
    trace_ids = _session_index.get(group_id, [])
    traces = [_trace_index[tid] for tid in trace_ids if tid in _trace_index]
    summaries = [_trace_summary(t) for t in traces]
    summaries.sort(key=lambda s: s.get("started_at") or "")
    return summaries


# ── Static + Index ──────────────────────────────────────────────────────────

_static_dir = Path(__file__).parent / "static"


@app.get("/")
def index():
    return FileResponse(_static_dir / "index.html")


app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")


# ── Main ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT)
