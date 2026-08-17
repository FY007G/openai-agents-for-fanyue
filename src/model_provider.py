"""Configured LiteLLM provider for the OpenAI Agents SDK.

Router (``src/llm_router.py``) 在 app 启动时已 patch ``litellm.acompletion``，
所以 SDK 的 ``LitellmModel`` 内部调用自动走 Router 的 fallback + retry。
这里只需返回一个 ``LitellmModel`` 实例，不再注入 ``api_key`` / ``base_url``
（由 Router 的 ``model_list`` 单一控制）。
"""
from __future__ import annotations

from agents import Model
from agents.extensions.models.litellm_model import LitellmModel
from agents.extensions.models.litellm_provider import LitellmProvider
from agents.models.default_models import get_default_model

from src import config


class ConfiguredLitellmProvider(LitellmProvider):
    """LiteLLM provider backed by the shared Router (see src/llm_router.py)."""

    def get_model(self, model_name: str | None) -> Model:
        return LitellmModel(
            model=model_name or config.LLM_PRIMARY_MODEL,
            api_key=None,
            base_url=None,
        )


# Singleton — import this instead of LitellmProvider()
provider = ConfiguredLitellmProvider()
