"""Trace metrics extraction — parse JSONL trace files and compute aggregates.

Usage:
    from src.agent_core.trace_metrics import extract_metrics
    metrics = extract_metrics("traces.jsonl")
    print(json.dumps(metrics, indent=2))
"""
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def extract_metrics(jsonl_path: str) -> dict[str, Any]:
    """Parse a trace JSONL file and return aggregate metrics.

    Returns:
        {
            "total_traces": int,
            "avg_spans_per_trace": float,
            "tool_call_counts": {"product_search": 5, "add_to_cart": 2, ...},
            "tool_failure_counts": {"product_search": 0, ...},
            "handoff_counts": {"SalesAgent→ServiceAgent": 3, ...},
            "guardrail_triggers": {"prompt_injection_check": 1, ...},
            "total_input_tokens": int,
            "total_output_tokens": int,
            "generation_count": int,
            "intent_distribution": {"shopping": 10, "service": 5},
        }
    """
    traces = _load_jsonl(jsonl_path)
    if not traces:
        return _empty_metrics()

    total_traces = len(traces)
    total_spans = 0
    tool_call_counts: dict[str, int] = {}
    tool_failure_counts: dict[str, int] = {}
    handoff_counts: dict[str, int] = {}
    guardrail_triggers: dict[str, int] = {}
    total_input_tokens = 0
    total_output_tokens = 0
    generation_count = 0
    intent_distribution: dict[str, int] = {}

    for trace_data in traces:
        spans = trace_data.get("spans", [])
        total_spans += len(spans)

        # Extract intent from trace metadata
        metadata = trace_data.get("metadata", {}) or {}
        intent = metadata.get("intent", "unknown")
        intent_distribution[intent] = intent_distribution.get(intent, 0) + 1

        for span in spans:
            span_data = span.get("span_data", {})
            span_type = span_data.get("type", "")

            if span_type == "function":
                name = span_data.get("name", "unknown")
                tool_call_counts[name] = tool_call_counts.get(name, 0) + 1
                if span.get("error"):
                    tool_failure_counts[name] = tool_failure_counts.get(name, 0) + 1

            elif span_type == "handoff":
                from_agent = span_data.get("from_agent", "?")
                to_agent = span_data.get("to_agent", "?")
                key = f"{from_agent}→{to_agent}"
                handoff_counts[key] = handoff_counts.get(key, 0) + 1

            elif span_type == "guardrail":
                if span_data.get("triggered"):
                    name = span_data.get("name", "unknown")
                    guardrail_triggers[name] = guardrail_triggers.get(name, 0) + 1

            elif span_type == "generation":
                generation_count += 1
                usage = span_data.get("usage", {}) or {}
                total_input_tokens += usage.get("input_tokens", 0) or 0
                total_output_tokens += usage.get("output_tokens", 0) or 0

    return {
        "total_traces": total_traces,
        "avg_spans_per_trace": round(total_spans / total_traces, 1) if total_traces else 0,
        "tool_call_counts": tool_call_counts,
        "tool_failure_counts": tool_failure_counts,
        "handoff_counts": handoff_counts,
        "guardrail_triggers": guardrail_triggers,
        "total_input_tokens": total_input_tokens,
        "total_output_tokens": total_output_tokens,
        "generation_count": generation_count,
        "intent_distribution": intent_distribution,
    }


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
                    logger.warning("[trace_metrics] Skipping invalid JSON line")
    except FileNotFoundError:
        logger.warning("[trace_metrics] File not found: %s", path)
    return traces


def _empty_metrics() -> dict[str, Any]:
    """Return an empty metrics dict."""
    return {
        "total_traces": 0,
        "avg_spans_per_trace": 0,
        "tool_call_counts": {},
        "tool_failure_counts": {},
        "handoff_counts": {},
        "guardrail_triggers": {},
        "total_input_tokens": 0,
        "total_output_tokens": 0,
        "generation_count": 0,
        "intent_distribution": {},
    }
