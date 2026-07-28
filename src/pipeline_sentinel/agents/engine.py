"""Stable public surface for the model backends.

Implementations live in pipeline_sentinel.agents.engines; this module re-exports
them so agent and orchestrator imports stay unchanged as backends come and go.
"""

from __future__ import annotations

from pipeline_sentinel.agents.engines import (
    MAX_TOOL_ITERATIONS,
    PROVIDERS,
    BudgetExhausted,
    CredentialsMissing,
    Engine,
    EngineResponse,
    EngineUnavailable,
    GeminiEngine,
    OpenAIEngine,
    QuotaExhausted,
    build_engine,
)

__all__ = [
    "MAX_TOOL_ITERATIONS",
    "PROVIDERS",
    "BudgetExhausted",
    "CredentialsMissing",
    "Engine",
    "EngineResponse",
    "EngineUnavailable",
    "GeminiEngine",
    "OpenAIEngine",
    "QuotaExhausted",
    "build_engine",
]
