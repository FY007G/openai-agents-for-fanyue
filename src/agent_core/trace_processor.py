"""LoggingTraceProcessor — logs trace/span events and optionally writes JSONL.

Registers as an SDK trace processor via `add_trace_processor()`.
Logs human-readable summaries to Python logger, and optionally writes
one JSON object per completed trace to a JSONL file for offline analysis.

Dual-channel design:
- Main logger: only trace start/end/summary (keeps app log clean)
- trace_detail logger: full span details → separate rotating file
"""
import json
import logging
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from agents.tracing import TracingProcessor
from agents.tracing.span_data import (
    AgentSpanData,
    CustomSpanData,
    FunctionSpanData,
    GenerationSpanData,
    GuardrailSpanData,
    HandoffSpanData,
)
from agents.tracing.spans import Span
from agents.tracing.traces import Trace

logger = logging.getLogger(__name__)
trace_detail_logger = logging.getLogger("agents.trace_detail")
sse_out_logger = logging.getLogger("agents.sse_out")


def setup_trace_detail_logger(
    log_dir: str,
    max_bytes: int = 50 * 1024 * 1024,
    backup_count: int = 5,
) -> bool:
    """Configure the agents.trace_detail logger with a RotatingFileHandler.

    Idempotent — subsequent calls are no-ops if handlers already exist.
    Returns True if setup succeeded, False otherwise.
    """
    if trace_detail_logger.handlers:
        return True
    try:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            Path(log_dir) / "trace_detail.log",
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - [%(filename)s:%(lineno)d] - %(message)s"
        ))
        trace_detail_logger.addHandler(handler)
        trace_detail_logger.setLevel(logging.INFO)
        trace_detail_logger.propagate = False  # do NOT send to root handler
        return True
    except OSError as e:
        logger.warning("[TraceProcessor] Failed to setup detail logger at %s: %s", log_dir, e)
        return False


def setup_sse_out_logger(
    log_dir: str,
    max_bytes: int = 50 * 1024 * 1024,
    backup_count: int = 5,
) -> bool:
    """Configure the agents.sse_out logger with a RotatingFileHandler.

    Idempotent. Writes one line per SSE event emitted by the agent service to
    logs/sse_out.log, so each query can be reconstructed by grepping session_id.
    """
    if sse_out_logger.handlers:
        return True
    try:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            Path(log_dir) / "sse_out.log",
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        ))
        sse_out_logger.addHandler(handler)
        sse_out_logger.setLevel(logging.INFO)
        sse_out_logger.propagate = False
        return True
    except OSError as e:
        logger.warning("[TraceProcessor] Failed to setup sse_out logger at %s: %s", log_dir, e)
        return False


class LoggingTraceProcessor(TracingProcessor):
    """Logs all trace/span events to Python logger + optional JSONL file.

    Usage:
        from agents.tracing import add_trace_processor
        add_trace_processor(LoggingTraceProcessor(jsonl_path="traces.jsonl"))  # or pass absolute path

    JSONL format: one line per completed trace, each line is:
        {"trace_id": "...", "workflow_name": "...", "spans": [...]}
    """

    def __init__(self, jsonl_path: str | None = None, detail_log_dir: str | None = None):
        self._jsonl_path = jsonl_path
        self._lock = threading.Lock()
        # trace_id → trace metadata
        self._active_traces: dict[str, dict[str, Any]] = {}
        # trace_id → list of span export dicts
        self._trace_spans: dict[str, list[dict[str, Any]]] = {}

        # Setup detail log file
        # Priority: 1) explicit config 2) same dir as JSONL 3) project-local logs/
        _detail_setup = False
        if detail_log_dir:
            _detail_setup = setup_trace_detail_logger(detail_log_dir)
        if not _detail_setup and jsonl_path:
            _dir = str(Path(jsonl_path).parent)
            _detail_setup = setup_trace_detail_logger(_dir)
            if _detail_setup:
                detail_log_dir = _dir
        if not _detail_setup:
            # Fallback: project-local logs/ (relative to this file)
            _dir = str(Path(__file__).resolve().parents[2] / "logs")
            _detail_setup = setup_trace_detail_logger(_dir)
            if _detail_setup:
                detail_log_dir = _dir

        # SSE output logger shares the same directory as the detail logger.
        _sse_dir = detail_log_dir or str(Path(__file__).resolve().parents[2] / "logs")
        setup_sse_out_logger(_sse_dir)

        if jsonl_path:
            logger.info(f"[TraceProcessor] JSONL output: {jsonl_path}")
        if detail_log_dir and _detail_setup:
            logger.info(f"[TraceProcessor] Detail log dir: {detail_log_dir}")
        if not _detail_setup:
            logger.warning("[TraceProcessor] Detail logger not configured — detail logs will be lost")

    # ── Trace lifecycle ────────────────────────────────────────────────────

    def on_trace_start(self, trace: Trace) -> None:
        trace_export = trace.export()
        if not trace_export:
            return

        trace_id = trace.trace_id
        with self._lock:
            self._active_traces[trace_id] = {
                "trace_id": trace_id,
                "workflow_name": trace.name,
                "group_id": trace.group_id,
                "metadata": trace.metadata,
                "started_at": trace_export.get("id", trace_id),
            }
            self._trace_spans[trace_id] = []

        logger.info(
            "[Trace] START workflow=%s trace_id=%s group_id=%s",
            trace.name, trace_id, trace.group_id,
        )

    def on_trace_end(self, trace: Trace) -> None:
        trace_id = trace.trace_id

        with self._lock:
            trace_meta = self._active_traces.pop(trace_id, {})
            spans = self._trace_spans.pop(trace_id, [])

        if not trace_meta:
            return

        span_count = len(spans)
        logger.info(
            "[Trace] END workflow=%s trace_id=%s spans=%d",
            trace_meta.get("workflow_name", "?"),
            trace_id,
            span_count,
        )

        # Log summary of key span types
        _log_trace_summary(trace_meta, spans)

        # Write to JSONL
        if self._jsonl_path:
            _write_jsonl(self._jsonl_path, {
                **trace_meta,
                "spans": spans,
            })

    # ── Span lifecycle ─────────────────────────────────────────────────────

    def on_span_start(self, span: Span[Any]) -> None:
        """Log when a span begins — gives real-time visibility into agent activity."""
        data = span.span_data
        if isinstance(data, AgentSpanData):
            trace_detail_logger.info(
                "[Span.START] agent=%s model=%s",
                data.name, getattr(data, "model", "?"),
            )
        elif isinstance(data, FunctionSpanData):
            trace_detail_logger.info(
                "[Span.START] tool_call=%s input=%s",
                data.name, _truncate(data.input or "", 2000),
            )
        elif isinstance(data, GenerationSpanData):
            trace_detail_logger.info(
                "[Span.START] generation model=%s",
                data.model,
            )
        elif isinstance(data, HandoffSpanData):
            trace_detail_logger.info(
                "[Span.START] handoff %s → %s",
                data.from_agent, data.to_agent,
            )

    def on_span_end(self, span: Span[Any]) -> None:
        trace_id = span.trace_id
        span_export = span.export()
        if not span_export:
            return

        # Log a one-line summary
        _log_span(span)

        with self._lock:
            if trace_id in self._trace_spans:
                self._trace_spans[trace_id].append(span_export)

    # ── Shutdown ───────────────────────────────────────────────────────────

    def shutdown(self) -> None:
        """Flush any remaining traces on shutdown."""
        self.force_flush()

    def force_flush(self) -> None:
        """No-op — traces are written on on_trace_end, nothing buffered."""
        pass


# ── Logging helpers ────────────────────────────────────────────────────────


def _log_generation_decisions(data: GenerationSpanData) -> None:
    """Extract and log the LLM's decisions from a generation span.

    Parses the output to identify:
    - Which tools the LLM chose to call (function_call name + arguments)
    - What text the LLM produced (for transparency on non-tool responses)
    """
    output = data.output
    if not output:
        return

    # output can be a list of API response objects or a string
    if isinstance(output, str):
        trace_detail_logger.debug("[Span.Generation] output(text)=%s", _truncate(output, 2000))
        return

    if not isinstance(output, list):
        return

    for resp in output:
        if not isinstance(resp, dict):
            continue
        resp_output = resp.get("output", [])
        resp_usage = resp.get("usage", {})

        # Log usage from the API response if available
        if resp_usage:
            cached = (
                (resp_usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
                if isinstance(resp_usage.get("input_tokens_details"), dict)
                else 0
            )
            if cached:
                trace_detail_logger.info(
                    "[Span.Generation] usage input_tokens=%s output_tokens=%s cached=%s",
                    resp_usage.get("input_tokens", "?"),
                    resp_usage.get("output_tokens", "?"),
                    cached,
                )
            else:
                trace_detail_logger.info(
                    "[Span.Generation] usage input_tokens=%s output_tokens=%s",
                    resp_usage.get("input_tokens", "?"),
                    resp_usage.get("output_tokens", "?"),
                )

        if not isinstance(resp_output, list):
            continue

        for item in resp_output:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type", "")

            if item_type == "function_call":
                trace_detail_logger.info(
                    "[Span.Generation] DECISION tool_call name=%s arguments=%s",
                    item.get("name", "?"),
                    _truncate(str(item.get("arguments", "")), 2000),
                )
            elif item_type == "message":
                content = item.get("content", [])
                if isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "text":
                            trace_detail_logger.info(
                                "[Span.Generation] DECISION text_response=%s",
                                _truncate(part.get("text", ""), 2000),
                            )
                            break
                elif isinstance(content, str) and content:
                    trace_detail_logger.info(
                        "[Span.Generation] DECISION text_response=%s",
                        _truncate(content, 2000),
                    )


def _log_span(span: Span[Any]) -> None:
    """Log span details with full input/output for debugging."""
    data = span.span_data

    if isinstance(data, AgentSpanData):
        trace_detail_logger.info(
            "[Span] agent=%s tools=%s handoffs=%s output_type=%s",
            data.name, data.tools, data.handoffs, data.output_type,
        )
    elif isinstance(data, FunctionSpanData):
        input_str = data.input or ""
        output_str = str(data.output) if data.output is not None else ""
        trace_detail_logger.info(
            "[Span] tool=%s input=%s output=%s",
            data.name, input_str, output_str,
        )
    elif isinstance(data, GenerationSpanData):
        usage = data.usage or {}
        input_tokens = usage.get("input_tokens", "?")
        output_tokens = usage.get("output_tokens", "?")
        cached_tokens = usage.get("cached_input_tokens", 0) or 0
        if cached_tokens:
            trace_detail_logger.info(
                "[Span] generation model=%s tokens=%s/%s cached=%s",
                data.model, input_tokens, output_tokens, cached_tokens,
            )
        else:
            trace_detail_logger.info(
                "[Span] generation model=%s tokens=%s/%s",
                data.model, input_tokens, output_tokens,
            )
        # Log the LLM's decision: extract function_calls and text from output
        _log_generation_decisions(data)
    elif isinstance(data, HandoffSpanData):
        trace_detail_logger.info(
            "[Span] handoff %s → %s",
            data.from_agent, data.to_agent,
        )
    elif isinstance(data, GuardrailSpanData):
        if data.triggered:
            # Guardrail triggers are important — log to BOTH channels
            logger.warning(
                "[Span] guardrail TRIGGERED name=%s",
                data.name,
            )
            trace_detail_logger.warning(
                "[Span] guardrail TRIGGERED name=%s",
                data.name,
            )
        else:
            trace_detail_logger.info(
                "[Span] guardrail name=%s triggered=False",
                data.name,
            )
    elif isinstance(data, CustomSpanData):
        trace_detail_logger.info("[Span] custom name=%s data=%s", data.name, data.data)
    else:
        trace_detail_logger.debug("[Span] type=%s", getattr(data, "type", "unknown"))


def _log_trace_summary(trace_meta: dict, spans: list[dict]) -> None:
    """Log a concise summary of what happened in a completed trace."""
    tool_calls = 0
    tool_failures = 0
    handoffs = 0
    guardrail_triggers = 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_cached_tokens = 0

    for span in spans:
        span_data = span.get("span_data") or {}
        span_type = span_data.get("type", "")

        if span_type == "function":
            tool_calls += 1
            if span.get("error"):
                tool_failures += 1
        elif span_type == "handoff":
            handoffs += 1
        elif span_type == "guardrail":
            if span_data.get("triggered"):
                guardrail_triggers += 1
        elif span_type == "generation":
            usage = span_data.get("usage") or {}
            total_input_tokens += usage.get("input_tokens", 0) or 0
            total_output_tokens += usage.get("output_tokens", 0) or 0
            total_cached_tokens += usage.get("cached_input_tokens", 0) or 0

    parts = [f"tools={tool_calls}"]
    if tool_failures:
        parts.append(f"tool_failures={tool_failures}")
    if handoffs:
        parts.append(f"handoffs={handoffs}")
    if guardrail_triggers:
        parts.append(f"guardrail_triggers={guardrail_triggers}")
    if total_input_tokens or total_output_tokens:
        parts.append(f"tokens={total_input_tokens}/{total_output_tokens}")
    if total_cached_tokens:
        cache_pct = (total_cached_tokens / total_input_tokens * 100) if total_input_tokens else 0
        parts.append(f"cached={total_cached_tokens}({cache_pct:.0f}%)")

    logger.info(
        "[Trace] SUMMARY trace_id=%s %s",
        trace_meta.get("trace_id", "?"),
        " ".join(parts),
    )


def _truncate(text: str, max_len: int = 500) -> str:
    """Truncate text to max_len characters, appending '…' if truncated."""
    if len(text) <= max_len:
        return text
    return text[:max_len] + "…"


# ── JSONL writer ──────────────────────────────────────────────────────────


def _write_jsonl(path: str, data: dict[str, Any]) -> None:
    """Append one JSON line to the JSONL file."""
    try:
        from pathlib import Path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(data, default=str, ensure_ascii=False)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        logger.warning("[TraceProcessor] Failed to write JSONL: %s", e)
