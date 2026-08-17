"""Configuration — loaded from environment variables via python-dotenv."""
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

_env_file = os.getenv("ENV_FILE") or ("develop.env" if os.path.exists("develop.env") else None)
load_dotenv(_env_file, override=True)
# Also load agent.env to fill in variables missing from the primary env file
# (e.g. SHOPIFY_APP_SECRET, SHOPIFY_APP_API_KEY may only exist in agent.env).
# A primary env file can opt out by setting SKIP_LOCAL_ENV_FALLBACK=1 (used by
# gateway.env, which is meant to be self-contained).
_local_env = Path(__file__).resolve().parents[1] / "agent.env"
_skip_local_fallback = os.getenv("SKIP_LOCAL_ENV_FALLBACK", "").lower() in ("1", "true")
if _local_env.exists() and str(_local_env) != _env_file and not _skip_local_fallback:
    load_dotenv(str(_local_env), override=False)

# Local machine secrets (real API keys / app secrets). This file is gitignored
# and overrides the placeholder values from the template env files above, so
# the templates can be safely shared without leaking credentials.
_local_secrets = Path(__file__).resolve().parents[1] / "local_secrets.env"
if _local_secrets.exists():
    load_dotenv(str(_local_secrets), override=True)


# Elasticsearch
_es_raw = (os.getenv("ES_HOST") or "").strip()
if not _es_raw:
    ES_HOST: str = "http://localhost:9200"
elif _es_raw.startswith(("http://", "https://")):
    ES_HOST: str = _es_raw
else:
    ES_HOST: str = f"http://{_es_raw}"
ES_USERNAME: str = os.getenv("ES_USERNAME", "elastic")
ES_PASSWORD: str = os.getenv("ES_PASSWORD", "")
ES_TIMEOUT: int = int(os.getenv("ES_TIMEOUT", "10"))

# SiliconFlow
SILICONFLOW_API_KEY: str = os.getenv("SILICONFLOW_API_KEY", "")
SILICONFLOW_BASE_URL: str = os.getenv(
    "SILICONFLOW_BASE_URL", "https://api.siliconflow.cn/v1"
)
EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "BAAI/bge-large-zh-v1.5")
EMBEDDING_DIMENSIONS: int = int(os.getenv("EMBEDDING_DIMENSIONS", "1024"))
RERANK_MODEL: str = os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")

# ── LLM Router (统一入口：主模型 + fallback + retry) ──────────────────────
# 所有 LLM 调用（SDK Agent / Intent Router / 翻译）都通过 litellm.Router，
# setup_router() 在 app 启动时把 litellm.acompletion 替换为 router.acompletion。
# 详见 src/llm_router.py 和 docs/llm-router.md
LLM_PRIMARY_MODEL: str = os.getenv("LLM_PRIMARY_MODEL", "gemini/gemini-3.5-flash")
LLM_PRIMARY_API_KEY: str = os.getenv("LLM_PRIMARY_API_KEY", "")
LLM_PRIMARY_API_BASE: str = os.getenv("LLM_PRIMARY_API_BASE", "")

LLM_FALLBACK_MODEL: str = os.getenv("LLM_FALLBACK_MODEL", "openai/gpt-4.1-mini")
LLM_FALLBACK_API_KEY: str = os.getenv("LLM_FALLBACK_API_KEY", "")
LLM_FALLBACK_API_BASE: str = os.getenv("LLM_FALLBACK_API_BASE", "")

# Intent Router 用的轻量分类模型（3-class 分类 + off_topic 短回复，不需要强模型）。
# 留空则退回 LLM_PRIMARY_*（与主 Agent 共用），设置后走便宜模型以降本。
LLM_ROUTER_MODEL: str = os.getenv("LLM_ROUTER_MODEL", "")
LLM_ROUTER_API_KEY: str = os.getenv("LLM_ROUTER_API_KEY", "")
LLM_ROUTER_API_BASE: str = os.getenv("LLM_ROUTER_API_BASE", "")

LLM_ROUTER_NUM_RETRIES: int = int(os.getenv("LLM_ROUTER_NUM_RETRIES", "3"))
LLM_ROUTER_RETRY_AFTER: int = int(os.getenv("LLM_ROUTER_RETRY_AFTER", "2"))
LLM_ROUTER_COOLDOWN_TIME: int = int(os.getenv("LLM_ROUTER_COOLDOWN_TIME", "30"))
LLM_ROUTER_ALLOWED_FAILS: int = int(os.getenv("LLM_ROUTER_ALLOWED_FAILS", "3"))

ROUTER_LLM_OFF_TOPIC_CONFIDENCE: float = float(os.getenv("ROUTER_LLM_OFF_TOPIC_CONFIDENCE", "0.85"))

# Gemini 2.5/3.5 Flash are thinking models: they emit invisible reasoning tokens
# before the first visible token, adding 10-30s to time-to-first-token for large
# system prompts. Setting thinkingBudget=0 disables the thinking phase.
# 0 = disabled (fast TTFT), >0 = allow that many thinking tokens.
LLM_THINKING_BUDGET: int = int(os.getenv("LLM_THINKING_BUDGET", "0"))

# Build the extra_body payload used to disable Gemini thinking. Only applied when
# the primary model is a Gemini model (the Google API accepts thinkingConfig;
# other providers ignore unknown extra_body keys but we scope it to be safe).
#
# IMPORTANT: Gemini 3+ models (gemini-3-flash, gemini-3.5-flash, ...) do NOT
# support thinkingBudget=0 as a way to disable thinking — sending it triggers a
# slow path on Google's backend (~19s vs ~3s for the same prompt in testing).
# Gemini 3+ uses thinkingLevel instead; "minimal" is the lowest level it
# supports and is the closest equivalent to "disabled". See litellm's
# _map_reasoning_effort_to_thinking_level() for the same fallback.
def gemini_thinking_extra_body() -> dict | None:
    if not (LLM_PRIMARY_MODEL.startswith("gemini/") and LLM_THINKING_BUDGET == 0):
        return None
    if "gemini-3" in LLM_PRIMARY_MODEL:
        return {"generationConfig": {"thinkingConfig": {
            "thinkingLevel": "minimal",
            "includeThoughts": False,
        }}}
    return {"generationConfig": {"thinkingConfig": {"thinkingBudget": 0}}}

# Intent Router 专用模型 thinking 关闭开关。DeepSeek-V4 默认开启 thinking
# (effort=high)，会先输出 reasoning_content 再输出正文，对 3-class 分类这种
# 轻量任务纯属浪费 token 和延迟。设为 true 时通过 extra_body={"thinking":
# {"type": "disabled"}} 关闭（见 https://api-docs.deepseek.com/guides/thinking_mode）。
LLM_ROUTER_DISABLE_THINKING: bool = os.getenv("LLM_ROUTER_DISABLE_THINKING", "true").lower() in ("1", "true")

def router_thinking_extra_body() -> dict | None:
    """Build extra_body to disable thinking for the router LLM.

    - DeepSeek 模型：发送 {"thinking": {"type": "disabled"}}
    - Gemini 模型：复用 gemini_thinking_extra_body() 的语义（仅当主模型也是 Gemini 时）
    - 其他/未设置：None
    """
    model = LLM_ROUTER_MODEL or LLM_PRIMARY_MODEL
    if model.startswith("deepseek/"):
        return {"thinking": {"type": "disabled"}} if LLM_ROUTER_DISABLE_THINKING else None
    if model.startswith("gemini/"):
        return gemini_thinking_extra_body()
    return None

# Gate the system_prompt_snapshot trace span (which rebuilds the full system
# prompt every turn) behind a flag — default off because it is pure tracing
# overhead on the time-to-first-token path.
TRACE_SYSTEM_PROMPT: bool = os.getenv("TRACE_SYSTEM_PROMPT", "false").lower() == "true"

# Shopify
SHOPIFY_ACCESS_TOKEN: str = os.getenv("SHOPIFY_ACCESS_TOKEN", "")
SHOPIFY_STORE_DOMAIN: str = os.getenv("SHOPIFY_STORE_DOMAIN", "")
SHOPIFY_STOREFRONT_ACCESS_TOKEN: str = os.getenv("SHOPIFY_STOREFRONT_ACCESS_TOKEN", "")

# 17track (third-party logistics tracking)
TRACKING_API_KEY: str = os.getenv("TRACKING_API_KEY", "")
TRACKING_BASE_URL: str = os.getenv("TRACKING_BASE_URL", "https://api.17track.net/track/v2.2")

# Redis (optional)
REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
REDIS_DB: int = int(os.getenv("REDIS_DB", "0"))
REDIS_PASSWORD: str = os.getenv("REDIS_PASSWORD", "")
_redis_user = f":{REDIS_PASSWORD}@" if REDIS_PASSWORD else ""
REDIS_URL: str = f"redis://{_redis_user}{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}"

# MySQL (shop registry)
MYSQL_HOST: str = os.getenv("MYSQL_HOST", "localhost")
MYSQL_PORT: int = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER: str = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD: str = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DATABASE: str = os.getenv("MYSQL_DATABASE", "chatbot")
MYSQL_POOL_MIN_SIZE: int = int(os.getenv("MYSQL_POOL_MIN_SIZE", "2"))
MYSQL_POOL_MAX_SIZE: int = int(os.getenv("MYSQL_POOL_MAX_SIZE", "5"))
MYSQL_CONNECT_TIMEOUT: int = int(os.getenv("MYSQL_CONNECT_TIMEOUT", "10"))

# Comma-separated shop names to pre-warm (settings + credentials) at startup
PREWARM_SHOPS: str = os.getenv("PREWARM_SHOPS", "")

# Hybrid search defaults
HYBRID_SEARCH_ENABLED: bool = os.getenv("HYBRID_SEARCH_ENABLED", "true").lower() == "true"
RERANK_ENABLED: bool = os.getenv("RERANK_ENABLED", "true").lower() == "true"

# Product search backend: "elasticsearch" (default) or "shopify" (Admin API GraphQL)
PRODUCT_SEARCH_BACKEND: str = os.getenv("PRODUCT_SEARCH_BACKEND", "elasticsearch")

# Multi-tenant shared index migration (see docs/es-index-migration-plan.md)
# false = legacy per-shop indices (shop_{name}_products_index)
# true  = shared alias (products_read / knowledge_read) + routing=shop_name + shop_name filter
ES_MULTI_TENANT_INDEX_ENABLED: bool = os.getenv("ES_MULTI_TENANT_INDEX_ENABLED", "false").lower() == "true"
# Shared index aliases (used when ES_MULTI_TENANT_INDEX_ENABLED=true)
ES_PRODUCTS_READ_ALIAS: str = os.getenv("ES_PRODUCTS_READ_ALIAS", "products_read")
ES_PRODUCTS_WRITE_ALIAS: str = os.getenv("ES_PRODUCTS_WRITE_ALIAS", "products_write")
ES_KNOWLEDGE_READ_ALIAS: str = os.getenv("ES_KNOWLEDGE_READ_ALIAS", "knowledge_read")
ES_KNOWLEDGE_WRITE_ALIAS: str = os.getenv("ES_KNOWLEDGE_WRITE_ALIAS", "knowledge_write")
# Per-shop grayscale whitelist for multi-tenant read cutover.
# Comma-separated shop names. Empty or "*" = all shops use new index when flag is on.
# When set, only listed shops read from the shared alias; others still read per-shop indices.
ES_MULTI_TENANT_SHOP_WHITELIST: str = os.getenv("ES_MULTI_TENANT_SHOP_WHITELIST", "")


def _parse_shop_whitelist(raw: str) -> set[str] | None:
    """Return None when all shops use multi-tenant (empty or `*`), else a set of shop names."""
    raw = (raw or "").strip()
    if not raw or raw == "*":
        return None
    return {s.strip() for s in raw.split(",") if s.strip()}


ES_MULTI_TENANT_SHOP_WHITELIST_SET: set[str] | None = _parse_shop_whitelist(ES_MULTI_TENANT_SHOP_WHITELIST)

# Session
SESSION_DB_PATH: str = os.getenv("SESSION_DB_PATH", "sessions.db")
SESSION_HISTORY_ITEMS_LIMIT: int = int(os.getenv("SESSION_HISTORY_ITEMS_LIMIT", "10"))

# User profile (shares sessions.db or use separate DB)
USER_PROFILE_DB_PATH: str = os.getenv("USER_PROFILE_DB_PATH", "sessions.db")

# Shopify webhook
SHOPIFY_WEBHOOK_SECRET: str = os.getenv("SHOPIFY_WEBHOOK_SECRET", "")

# Knowledge upload
KNOWLEDGE_UPLOAD_DIR: str = os.getenv("KNOWLEDGE_UPLOAD_DIR", "./workspace")

# Tracing / Observability
_PROJECT_ROOT = Path(__file__).resolve().parents[1]  # src/config.py → project root
TRACE_JSONL_PATH: str = os.getenv("TRACE_JSONL_PATH", str(_PROJECT_ROOT / "traces.jsonl"))
TRACE_LOG_LEVEL: str = os.getenv("TRACE_LOG_LEVEL", "INFO")
TRACE_DETAIL_LOG_DIR: str = os.getenv("TRACE_DETAIL_LOG_DIR", "")

# SMTP (for EventAnalysisAgent email sending)
SMTP_HOST: str = os.getenv("SMTP_HOST", "")
SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER: str = os.getenv("SMTP_USER", "")
SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM_ADDRESS: str = os.getenv("SMTP_FROM_ADDRESS", "")
SMTP_USE_TLS: bool = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

# Reply language detection
LANG_CONFIDENCE_THRESHOLD: float = float(os.getenv("LANG_CONFIDENCE_THRESHOLD", "0.53"))

# ── Gateway ──────────────────────────────────────────────────────────────
GATEWAY_PORT: int = int(os.getenv("GATEWAY_PORT", "8001"))
AGENTS_URL: str = os.getenv("AGENTS_URL", "http://localhost:8000")
SHOPIFY_APP_SECRET: str = os.getenv("SHOPIFY_APP_SECRET", "") or os.getenv("SHOPIFY_API_SECRET", "")
SHOPIFY_APP_API_KEY: str = os.getenv("SHOPIFY_APP_API_KEY", "")
SHOPIFY_APP_SCOPES: str = os.getenv("SHOPIFY_APP_SCOPES", "")
GATEWAY_MYSQL_DATABASE: str = os.getenv("GATEWAY_MYSQL_DATABASE", MYSQL_DATABASE)
GATEWAY_PUBLIC_URL: str = os.getenv("GATEWAY_PUBLIC_URL", "")
GATEWAY_URL: str = os.getenv("GATEWAY_URL", f"http://localhost:{GATEWAY_PORT}")
GATEWAY_AGENT_SHARED_SECRET: str = os.getenv("GATEWAY_AGENT_SHARED_SECRET", "")

# ── Chatbot backend (human handoff, etc.) ────────────────────────────────
CHATBOT_BACKEND_BASE_URL: str = os.getenv("CHATBOT_BACKEND_BASE_URL", "")

# Human handoff delivery path:
#   "tool" (default) → transfer_to_human tool POSTs to CHATBOT_BACKEND_BASE_URL
#   "sse"            → emit `human_handoff` SSE event, frontend collects email
#                     and POSTs /api/human-handoff to gateway (no external call)
HUMAN_HANDOFF_MODE: str = os.getenv("HUMAN_HANDOFF_MODE", "tool")
