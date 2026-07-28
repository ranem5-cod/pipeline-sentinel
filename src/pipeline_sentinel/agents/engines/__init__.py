"""Pluggable model backends."""

from __future__ import annotations

from typing import Any

from pipeline_sentinel.agents.engines.base import (
    MAX_TOOL_ITERATIONS,
    BudgetExhausted,
    BudgetMixin,
    CredentialsMissing,
    Engine,
    EngineResponse,
    EngineUnavailable,
    QuotaExhausted,
)
from pipeline_sentinel.agents.engines.gemini_engine import GeminiEngine
from pipeline_sentinel.agents.engines.openai_engine import OpenAIEngine
from pipeline_sentinel.constants import DEFAULT_GEMINI_MODEL, DEFAULT_OPENAI_MODEL
from pipeline_sentinel.contracts.run import BudgetLimits, BudgetUsage

PROVIDERS = ("openai", "gemini")

_DEFAULT_MODELS = {
    "openai": DEFAULT_OPENAI_MODEL,
    "gemini": DEFAULT_GEMINI_MODEL,
}


def build_engine(
    provider: str,
    limits: BudgetLimits,
    usage: BudgetUsage,
    model: str | None = None,
    client: Any | None = None,
) -> Engine:
    """Construct the engine for `provider`, defaulting the model sensibly."""
    if provider not in PROVIDERS:
        raise EngineUnavailable(
            f"unknown provider '{provider}' — choose from {', '.join(PROVIDERS)}"
        )

    resolved = model or _DEFAULT_MODELS[provider]
    cls = OpenAIEngine if provider == "openai" else GeminiEngine
    return cls(limits=limits, usage=usage, model=resolved, client=client)


__all__ = [
    "MAX_TOOL_ITERATIONS",
    "PROVIDERS",
    "BudgetExhausted",
    "BudgetMixin",
    "CredentialsMissing",
    "Engine",
    "EngineResponse",
    "EngineUnavailable",
    "GeminiEngine",
    "OpenAIEngine",
    "QuotaExhausted",
    "build_engine",
]
