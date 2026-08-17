"""LiteLLM Router 单例 —— 统一 LLM 调用入口，提供 fallback 与 retry。

设计要点
--------
1. **统一入口**：所有 LLM 调用（SDK 的 ``LitellmModel``、``router.py`` 的 intent 分类、
   ``clients.py`` 的翻译）最终都调用 ``litellm.acompletion``。
2. **显式 patch + 重入守卫**：``setup_router()`` 在 app 启动时把 ``litellm.acompletion``
   替换为一个包装函数：顶层调用走 ``router.acompletion``；Router 内部 ``_acompletion``
   完成 deployment 选择后会再调 ``litellm.acompletion(**input_kwargs)`` 执行真正的请求，
   此时通过 ``ContextVar`` 识别为重入，直接调用原始 ``litellm.acompletion``，避免
   ``router.acompletion → _acompletion → litellm.acompletion → router.acompletion``
   的无限递归。
3. **model group = provider 模型字符串**：``model_list`` 里 ``model_name`` 直接用
   ``LLM_PRIMARY_MODEL``（如 ``gemini/gemini-3.5-flash``），SDK 的 Gemini 专用
   消息转换逻辑（依 ``self.model`` 判断）继续生效。
4. **fallback**：主模型失败（5xx/429/timeout）且重试耗尽后，Router 切到
   ``LLM_FALLBACK_MODEL``（如 ``openai/gpt-4.1-mini``）。fallback 值必须为 list，
   否则 litellm 会按字符遍历模型名。
5. **流式 fallback**：``MidStreamFallbackError`` 由 Router 内部捕获并切换；
   若 fallback 也失败，错误冒泡到 ``src/api/streaming.py`` 的兜底分支。

参见 docs/llm-router.md。
"""
from __future__ import annotations

import contextvars
import logging

import litellm
from litellm import Router
from litellm.types.router import RetryPolicy

from src import config

logger = logging.getLogger(__name__)

_router: Router | None = None
_original_acompletion = None  # 保留原始函数，便于测试 restore
_in_router_call: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "litellm_in_router_call", default=False
)


def _build_model_list() -> list[dict]:
    """构建 Router model_list。primary 与 fallback 各一项；可选追加 router 专用模型。"""
    entries: list[dict] = []

    primary_params: dict = {"model": config.LLM_PRIMARY_MODEL}
    if config.LLM_PRIMARY_API_KEY:
        primary_params["api_key"] = config.LLM_PRIMARY_API_KEY
    if config.LLM_PRIMARY_API_BASE:
        primary_params["api_base"] = config.LLM_PRIMARY_API_BASE
    entries.append({"model_name": config.LLM_PRIMARY_MODEL, "litellm_params": primary_params})

    fallback_params: dict = {"model": config.LLM_FALLBACK_MODEL}
    if config.LLM_FALLBACK_API_KEY:
        fallback_params["api_key"] = config.LLM_FALLBACK_API_KEY
    if config.LLM_FALLBACK_API_BASE:
        fallback_params["api_base"] = config.LLM_FALLBACK_API_BASE
    entries.append({"model_name": config.LLM_FALLBACK_MODEL, "litellm_params": fallback_params})

    # Intent Router 专用轻量模型（独立 deployment，不参与 fallback 链）
    if config.LLM_ROUTER_MODEL:
        router_params: dict = {"model": config.LLM_ROUTER_MODEL}
        if config.LLM_ROUTER_API_KEY:
            router_params["api_key"] = config.LLM_ROUTER_API_KEY
        if config.LLM_ROUTER_API_BASE:
            router_params["api_base"] = config.LLM_ROUTER_API_BASE
        entries.append({"model_name": config.LLM_ROUTER_MODEL, "litellm_params": router_params})

    return entries


def get_router() -> Router:
    """返回 Router 单例。第一次调用时构建。"""
    global _router
    if _router is None:
        # primary→fallback 链由 litellm Router 自动处理。
        # router 专用模型（DeepSeek）的 fallback 在 _classify_with_llm 里手动处理，
        # 因为 litellm Router fallback 时不会按 provider 重算 extra_body，
        # DeepSeek 的 {"thinking":...} 传给 Gemini 会 400。
        fallbacks = [{config.LLM_PRIMARY_MODEL: [config.LLM_FALLBACK_MODEL]}]
        _router = Router(
            model_list=_build_model_list(),
            fallbacks=fallbacks,
            num_retries=config.LLM_ROUTER_NUM_RETRIES,
            retry_after=config.LLM_ROUTER_RETRY_AFTER,
            cooldown_time=config.LLM_ROUTER_COOLDOWN_TIME,
            allowed_fails=config.LLM_ROUTER_ALLOWED_FAILS,
            retry_policy=RetryPolicy(
                RateLimitErrorRetries=3,        # 429
                TimeoutErrorRetries=2,
                InternalServerErrorRetries=3,   # 500/502/503/504
            ),
            timeout=60,
        )
        logger.info(
            "[LLM Router] initialized — primary=%s fallback=%s num_retries=%d",
            config.LLM_PRIMARY_MODEL,
            config.LLM_FALLBACK_MODEL,
            config.LLM_ROUTER_NUM_RETRIES,
        )
    return _router


def _normalize_tool_schema(schema):
    """Rewrite ``anyOf: [T, null]`` → ``T`` in tool parameter schemas.

    OpenAI Agents SDK emits ``str | None`` as
    ``{"anyOf": [{"type": "string"}, {"type": "null"}]}``. GPUGeek's Gemini
    endpoint rejects ``anyOf`` in function-calling schemas with a misleading
    "model overloaded" 400, so we collapse the union into the non-null branch
    while preserving sibling keys (description, default, ...). Other providers
    (OpenAI/DeepSeek/SiliconFlow) accept either form, so normalizing globally
    is safe.
    """
    if not isinstance(schema, dict):
        return schema
    if isinstance(schema.get("properties"), dict):
        schema["properties"] = {k: _normalize_tool_schema(v) for k, v in schema["properties"].items()}
    if isinstance(schema.get("items"), dict):
        schema["items"] = _normalize_tool_schema(schema["items"])
    if isinstance(schema.get("anyOf"), list):
        schema["anyOf"] = [_normalize_tool_schema(t) for t in schema["anyOf"]]
    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        non_null = [t for t in any_of if not (isinstance(t, dict) and t.get("type") == "null")]
        if 0 < len(non_null) < len(any_of):
            merged = {k: v for k, v in schema.items() if k != "anyOf"}
            if len(non_null) == 1:
                merged.update(non_null[0])
            else:
                merged["anyOf"] = non_null
            schema = merged
    return schema


def _normalize_tools(tools):
    """Normalize the ``tools`` kwarg before forwarding to litellm."""
    if not isinstance(tools, list):
        return tools
    for tool in tools:
        if isinstance(tool, dict) and tool.get("type") == "function":
            fn = tool.get("function")
            if isinstance(fn, dict) and isinstance(fn.get("parameters"), dict):
                fn["parameters"] = _normalize_tool_schema(fn["parameters"])
    return tools


async def _patched_acompletion(*args, **kwargs):
    """``litellm.acompletion`` 的重入安全包装。

    - 顶层调用（``_in_router_call`` 为 False）：走 ``router.acompletion``，享受 fallback/retry。
      同时剥掉 ``api_key/base_url/api_base`` 中的 None，避免 SDK 传入的 None 覆盖
      model_list 里 deployment 级别的凭证。
    - Router 内部 ``_acompletion`` 选完 deployment 后再调 ``litellm.acompletion`` 时
      （``_in_router_call`` 为 True）：直接调原始 ``litellm.acompletion``，避免递归。
    """
    if _in_router_call.get():
        return await _original_acompletion(*args, **kwargs)
    for k in ("api_key", "base_url", "api_base"):
        if kwargs.get(k) is None:
            kwargs.pop(k, None)
    if "tools" in kwargs:
        kwargs["tools"] = _normalize_tools(kwargs["tools"])
    token = _in_router_call.set(True)
    try:
        return await get_router().acompletion(*args, **kwargs)
    finally:
        _in_router_call.reset(token)


def setup_router() -> None:
    """在 app 启动时调用一次。把 ``litellm.acompletion`` 替换为重入安全的包装函数。

    幂等：多次调用不会重复 patch。
    """
    global _original_acompletion
    if _original_acompletion is None:
        _original_acompletion = litellm.acompletion
    litellm.acompletion = _patched_acompletion
    logger.info("[LLM Router] litellm.acompletion patched → router.acompletion (re-entry safe)")


def restore_acompletion() -> None:
    """还原 ``litellm.acompletion``，仅供测试使用。"""
    global _router, _original_acompletion
    if _original_acompletion is not None:
        litellm.acompletion = _original_acompletion
        _original_acompletion = None
    _router = None
