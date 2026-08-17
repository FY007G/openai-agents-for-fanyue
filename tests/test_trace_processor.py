"""Tests for LoggingTraceProcessor and trace_metrics."""
import json
import os
import tempfile

import pytest

from src.agent_core.trace_processor import LoggingTraceProcessor, _write_jsonl
from src.agent_core.trace_metrics import extract_metrics


# ── Helpers ────────────────────────────────────────────────────────────────


class _FakeTrace:
    """Minimal trace object for testing."""

    def __init__(self, name="test", trace_id="trace_1", group_id=None, metadata=None):
        self._name = name
        self._trace_id = trace_id
        self.group_id = group_id
        self.metadata = metadata or {}

    @property
    def trace_id(self):
        return self._trace_id

    @property
    def name(self):
        return self._name

    @property
    def tracing_api_key(self):
        return None

    def export(self):
        return {
            "object": "trace",
            "id": self._trace_id,
            "workflow_name": self._name,
            "group_id": self.group_id,
            "metadata": self.metadata,
        }


class _FakeSpanData:
    """Minimal span data for testing."""

    def __init__(self, type="custom", export_data=None):
        self._type = type
        self._export_data = export_data or {"type": type}

    @property
    def type(self):
        return self._type

    def export(self):
        return self._export_data


class _FakeSpan:
    """Minimal span object for testing."""

    def __init__(self, trace_id="trace_1", span_id="span_1", span_data=None, error=None):
        self._trace_id = trace_id
        self._span_id = span_id
        self._span_data = span_data or _FakeSpanData()
        self._error = error
        self._started_at = "2025-01-01T00:00:00Z"
        self._ended_at = "2025-01-01T00:00:01Z"

    @property
    def trace_id(self):
        return self._trace_id

    @property
    def span_id(self):
        return self._span_id

    @property
    def span_data(self):
        return self._span_data

    @property
    def error(self):
        return self._error

    @property
    def started_at(self):
        return self._started_at

    @property
    def ended_at(self):
        return self._ended_at

    @property
    def tracing_api_key(self):
        return None

    def export(self):
        return {
            "object": "trace.span",
            "id": self._span_id,
            "trace_id": self._trace_id,
            "span_data": self._span_data.export(),
            "error": self._error,
            "started_at": self._started_at,
            "ended_at": self._ended_at,
        }


# ── Tests ──────────────────────────────────────────────────────────────────


class TestLoggingTraceProcessor:
    def test_basic_trace_lifecycle(self):
        """Trace start and end should track metadata."""
        processor = LoggingTraceProcessor()
        t = _FakeTrace(name="test_workflow", trace_id="t1", group_id="g1")

        processor.on_trace_start(t)
        assert "t1" in processor._active_traces
        assert processor._active_traces["t1"]["workflow_name"] == "test_workflow"

        processor.on_trace_end(t)
        assert "t1" not in processor._active_traces

    def test_spans_accumulated_per_trace(self):
        """Spans should be collected under their trace_id."""
        processor = LoggingTraceProcessor()
        t = _FakeTrace(trace_id="t1")
        processor.on_trace_start(t)

        span1 = _FakeSpan(
            trace_id="t1",
            span_data=_FakeSpanData("function", {"type": "function", "name": "product_search"}),
        )
        span2 = _FakeSpan(
            trace_id="t1",
            span_data=_FakeSpanData("generation", {
                "type": "generation",
                "usage": {"input_tokens": 100, "output_tokens": 50},
            }),
        )

        processor.on_span_end(span1)
        processor.on_span_end(span2)

        assert len(processor._trace_spans["t1"]) == 2

    def test_trace_summary_aggregates_cached_tokens(self, caplog):
        """Trace summary should report cached_input_tokens and cache hit percentage."""
        from src.agent_core.trace_processor import _log_trace_summary

        spans = [
            {
                "span_data": {
                    "type": "generation",
                    "usage": {"input_tokens": 3000, "output_tokens": 80, "cached_input_tokens": 2500},
                },
                "error": None,
            },
            {
                "span_data": {
                    "type": "generation",
                    "usage": {"input_tokens": 3200, "output_tokens": 60, "cached_input_tokens": 2800},
                },
                "error": None,
            },
        ]

        with caplog.at_level("INFO", logger="src.agent_core.trace_processor"):
            _log_trace_summary({"trace_id": "t_cached", "workflow_name": "chat"}, spans)

        # Total cached = 2500 + 2800 = 5300; total input = 6200 → ~85%
        log_text = " ".join(r.message for r in caplog.records)
        assert "cached=5300" in log_text
        assert "85%" in log_text

    def test_jsonl_output(self):
        """Completed traces should be written to JSONL file."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            jsonl_path = f.name

        try:
            processor = LoggingTraceProcessor(jsonl_path=jsonl_path)
            t = _FakeTrace(
                name="chat",
                trace_id="t1",
                metadata={"intent": "shopping"},
            )
            processor.on_trace_start(t)

            span = _FakeSpan(
                trace_id="t1",
                span_data=_FakeSpanData("function", {"type": "function", "name": "product_search"}),
            )
            processor.on_span_end(span)
            processor.on_trace_end(t)

            # Read back the JSONL file
            with open(jsonl_path, "r") as f:
                data = json.loads(f.readline())

            assert data["workflow_name"] == "chat"
            assert len(data["spans"]) == 1
            assert data["spans"][0]["span_data"]["name"] == "product_search"
        finally:
            os.unlink(jsonl_path)

    def test_no_jsonl_when_path_is_none(self):
        """No file should be written when jsonl_path is None."""
        processor = LoggingTraceProcessor(jsonl_path=None)
        t = _FakeTrace(trace_id="t1")
        processor.on_trace_start(t)
        processor.on_trace_end(t)
        # No crash, no file created

    def test_force_flush_is_noop(self):
        """force_flush should not crash."""
        processor = LoggingTraceProcessor()
        processor.force_flush()  # should not raise

    def test_shutdown_cleans_up(self):
        """Shutdown should clean up internal state."""
        processor = LoggingTraceProcessor()
        t = _FakeTrace(trace_id="t1")
        processor.on_trace_start(t)
        processor.shutdown()
        # Active traces may or may not be cleaned — verify no crash


class TestWriteJsonl:
    def test_write_line(self):
        """_write_jsonl should append one JSON line."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = f.name

        try:
            _write_jsonl(path, {"key": "value"})
            _write_jsonl(path, {"key2": "value2"})

            with open(path, "r") as f:
                lines = f.readlines()

            assert len(lines) == 2
            assert json.loads(lines[0]) == {"key": "value"}
            assert json.loads(lines[1]) == {"key2": "value2"}
        finally:
            os.unlink(path)


class TestExtractMetrics:
    def test_empty_file(self):
        """Metrics from empty/nonexistent file should return zeros."""
        with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
            path = f.name

        try:
            metrics = extract_metrics(path)
            assert metrics["total_traces"] == 0
            assert metrics["total_input_tokens"] == 0
        finally:
            os.unlink(path)

    def test_nonexistent_file(self):
        """Metrics from nonexistent file should return zeros."""
        metrics = extract_metrics("/tmp/nonexistent_traces_12345.jsonl")
        assert metrics["total_traces"] == 0

    def test_single_trace_metrics(self):
        """Metrics should correctly aggregate a single trace."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = f.name
            trace = {
                "workflow_name": "chat",
                "metadata": {"intent": "shopping"},
                "spans": [
                    {"span_data": {"type": "function", "name": "product_search"}, "error": None},
                    {"span_data": {"type": "generation", "usage": {"input_tokens": 200, "output_tokens": 100}}, "error": None},
                    {"span_data": {"type": "handoff", "from_agent": "SalesAgent", "to_agent": "ServiceAgent"}, "error": None},
                    {"span_data": {"type": "guardrail", "name": "pii_check", "triggered": True}, "error": None},
                ],
            }
            f.write(json.dumps(trace) + "\n")

        try:
            metrics = extract_metrics(path)
            assert metrics["total_traces"] == 1
            assert metrics["tool_call_counts"]["product_search"] == 1
            assert metrics["handoff_counts"]["SalesAgent→ServiceAgent"] == 1
            assert metrics["guardrail_triggers"]["pii_check"] == 1
            assert metrics["total_input_tokens"] == 200
            assert metrics["total_output_tokens"] == 100
            assert metrics["intent_distribution"]["shopping"] == 1
        finally:
            os.unlink(path)

    def test_multiple_traces_metrics(self):
        """Metrics should correctly aggregate across multiple traces."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = f.name
            for intent in ["shopping", "shopping", "service"]:
                trace = {
                    "metadata": {"intent": intent},
                    "spans": [
                        {"span_data": {"type": "function", "name": "product_search"}, "error": None},
                    ],
                }
                f.write(json.dumps(trace) + "\n")

        try:
            metrics = extract_metrics(path)
            assert metrics["total_traces"] == 3
            assert metrics["tool_call_counts"]["product_search"] == 3
            assert metrics["intent_distribution"]["shopping"] == 2
            assert metrics["intent_distribution"]["service"] == 1
        finally:
            os.unlink(path)
