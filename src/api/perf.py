"""Per-request performance timing for /chat latency profiling.

Emits [perf] log lines tagged with a short request id so all stages of one
request can be correlated. Stage durations are wall-clock ms (time.perf_counter).

Usage:
    from src.api.perf import set_req_id, t, mark
    set_req_id()
    _t = t()
    _t = mark("session_load", _t)
    _t = mark("router", _t)
"""
import logging
import time
import uuid
from contextvars import ContextVar

logger = logging.getLogger("perf")
req_id_var: ContextVar[str] = ContextVar("perf_req_id", default="-")


def t() -> float:
    return time.perf_counter()


def mark(stage: str, t0: float, **extra) -> float:
    """Log duration since t0 for `stage`; return a fresh t0 for the next stage."""
    rid = req_id_var.get()
    dur_ms = (t() - t0) * 1000
    extra_str = " ".join(f"{k}={v}" for k, v in extra.items()) if extra else ""
    logger.info("[perf] rid=%s stage=%s dur_ms=%.1f %s", rid, stage, dur_ms, extra_str)
    return t()


def set_req_id() -> str:
    rid = uuid.uuid4().hex[:8]
    req_id_var.set(rid)
    return rid


def rid() -> str:
    return req_id_var.get()
