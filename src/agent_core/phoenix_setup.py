"""Phoenix observability setup — call init() once at startup."""
import logging
import os
import urllib.request

logger = logging.getLogger(__name__)

_initialized = False


def _phoenix_reachable(endpoint: str, timeout: float = 2) -> bool:
    try:
        req = urllib.request.Request(endpoint, method="HEAD")
        urllib.request.urlopen(req, timeout=timeout)
        return True
    except Exception:
        return False


def init() -> bool:
    """Register Phoenix OTel tracer with auto-instrumentation for the Agents SDK.

    Safe to call multiple times — only registers once.
    Gracefully degrades: if Phoenix is unreachable, the app runs normally.

    Returns True if Phoenix was initialized, False otherwise.
    """
    global _initialized
    if _initialized:
        return True

    endpoint = os.getenv("PHOENIX_COLLECTOR_ENDPOINT", "http://localhost:6006")
    project_name = os.getenv("PHOENIX_PROJECT_NAME", "ai-sales-chatbot")

    # Probe the base endpoint before registering — avoids noisy retry errors
    # when Phoenix is not running locally.
    if not _phoenix_reachable(endpoint):
        logger.warning("[Phoenix] Endpoint %s unreachable, skipping trace export", endpoint)
        from agents.tracing import set_trace_processors

        set_trace_processors([])
        return False

    # The OTLP HTTP exporter uses the endpoint as-is when passed explicitly.
    # Phoenix's SimpleSpanProcessor falls back to HTTP when protocol inference
    # fails, but does not append /v1/traces — causing POST / → 405.
    # Fix: append the traces path so the exporter POSTs to the right URL.
    if not endpoint.rstrip("/").endswith("/v1/traces"):
        endpoint = endpoint.rstrip("/") + "/v1/traces"

    try:
        from phoenix.otel import register

        register(
            endpoint=endpoint,
            project_name=project_name,
            auto_instrument=True,
        )
        _initialized = True
        logger.info("[Phoenix] Initialized — endpoint=%s project=%s", endpoint, project_name)

        # Remove the SDK's default BackendSpanExporter — it tries to POST
        # traces to api.openai.com which requires OPENAI_API_KEY.
        # Phoenix OTel handles all trace export now.
        from agents.tracing import set_trace_processors

        set_trace_processors([])

        return True
    except Exception as e:
        logger.warning("[Phoenix] Failed to initialize (app will continue without tracing UI): %s", e)
        from agents.tracing import set_trace_processors

        set_trace_processors([])
        return False
