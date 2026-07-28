"""Gemini-backed reasoning engine.

Same manual agentic loop as the OpenAI engine — every tool call passes through
the allowlist in tools/registry.py — but Gemini's wire format differs in three
ways that matter:

  * JSON Schema types are UPPERCASE ("OBJECT", not "object"), and
    `additionalProperties` is rejected outright rather than ignored.
  * Messages are Content/Part objects, and tool results go back as a
    function_response Part rather than a dedicated role.
  * Automatic function calling must be disabled explicitly, or the SDK will
    try to invoke tools itself and bypass our allowlist.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any

from pipeline_sentinel.agents.engines.base import (
    MAX_TOOL_ITERATIONS,
    BudgetMixin,
    CredentialsMissing,
    EngineResponse,
    EngineUnavailable,
    QuotaExhausted,
)
from pipeline_sentinel.constants import DEFAULT_GEMINI_MODEL
from pipeline_sentinel.contracts.common import AgentKind
from pipeline_sentinel.contracts.run import BudgetLimits, BudgetUsage
from pipeline_sentinel.tools.registry import call_tool, tool_schemas_for

log = logging.getLogger(__name__)

MAX_RATE_LIMIT_RETRIES = 4
MAX_RETRY_WAIT_SECONDS = 65.0

_TYPE_MAP = {
    "object": "OBJECT",
    "array": "ARRAY",
    "string": "STRING",
    "integer": "INTEGER",
    "number": "NUMBER",
    "boolean": "BOOLEAN",
}


def _to_gemini_schema(schema: Any) -> Any:
    """Rewrite a JSON Schema into the dialect Gemini accepts.

    Uppercases types, drops keys Gemini rejects, and collapses nullable unions
    (["string", "null"]) into a nullable field, which is how Gemini expresses them.
    """
    if not isinstance(schema, dict):
        return schema

    out: dict[str, Any] = {}
    for key, value in schema.items():
        # Gemini rejects these outright rather than ignoring them.
        if key in ("additionalProperties", "$schema", "strict", "minItems", "maxItems"):
            continue

        if key == "type":
            if isinstance(value, list):
                non_null = [t for t in value if t != "null"]
                out["type"] = _TYPE_MAP.get(non_null[0], "STRING") if non_null else "STRING"
                if "null" in value:
                    out["nullable"] = True
            else:
                out["type"] = _TYPE_MAP.get(value, value.upper())
        elif key == "properties":
            out["properties"] = {k: _to_gemini_schema(v) for k, v in value.items()}
        elif key == "items":
            out["items"] = _to_gemini_schema(value)
        else:
            out[key] = value

    return out


class GeminiEngine(BudgetMixin):
    """Thin wrapper over generate_content with tool-loop and budget enforcement."""

    def __init__(
        self,
        limits: BudgetLimits,
        usage: BudgetUsage,
        model: str = DEFAULT_GEMINI_MODEL,
        client: Any | None = None,
    ) -> None:
        self._limits = limits
        self._usage = usage
        self._model = model
        self._client = client or self._build_client()

    @staticmethod
    def _build_client() -> Any:
        try:
            from google import genai
        except ImportError as exc:  # pragma: no cover - depends on install extras
            raise EngineUnavailable(
                "google-genai not installed — run: pip install 'pipeline-sentinel[gemini]'"
            ) from exc

        api_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise CredentialsMissing("no Google credentials found — set GOOGLE_API_KEY")
        return genai.Client(api_key=api_key)

    def _build_config(self, agent: AgentKind, system: str, output_schema: dict[str, Any]) -> Any:
        from google.genai import types

        schemas = tool_schemas_for(agent)
        tools = (
            [
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=s["name"],
                            description=s["description"],
                            parameters=_to_gemini_schema(s["input_schema"]),
                        )
                        for s in schemas
                    ]
                )
            ]
            if schemas
            else None
        )

        config: dict[str, Any] = {
            "system_instruction": system,
            # Without this the SDK executes tools itself, bypassing our allowlist.
            "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
        }
        if tools:
            config["tools"] = tools
        else:
            # Gemini rejects response_schema combined with tools, so structured
            # output is only requested on the final, tool-free turn.
            config["response_mime_type"] = "application/json"
            config["response_schema"] = _to_gemini_schema(output_schema)

        return types.GenerateContentConfig(**config)

    def run(
        self,
        agent: AgentKind,
        system: str,
        user_prompt: str,
        output_schema: dict[str, Any],
    ) -> EngineResponse:
        """Run one agent turn to completion, executing tools as requested."""
        from google.genai import types

        contents: list[Any] = [
            types.Content(role="user", parts=[types.Part(text=user_prompt)])
        ]
        tool_calls: list[str] = []
        tokens = 0

        for iteration in range(MAX_TOOL_ITERATIONS):
            self._check_budget()

            # Once tools have been used, force a tool-free turn so the schema
            # can be applied — Gemini won't accept tools and a schema together.
            final_turn = iteration == MAX_TOOL_ITERATIONS - 1
            config = self._build_config(
                agent, system, output_schema
            ) if not final_turn else self._final_config(system, output_schema)

            response = self._generate(contents, config)

            self._usage.llm_calls += 1

            usage = getattr(response, "usage_metadata", None)
            if usage is not None:
                turn_tokens = (getattr(usage, "prompt_token_count", 0) or 0) + (
                    getattr(usage, "candidates_token_count", 0) or 0
                )
                tokens += turn_tokens
                self._usage.tokens += turn_tokens

            candidate = (response.candidates or [None])[0]
            if candidate is None:
                raise EngineUnavailable("model returned no candidates")

            finish = str(getattr(candidate, "finish_reason", "") or "")
            if "SAFETY" in finish or "BLOCK" in finish:
                raise EngineUnavailable(f"request declined by safety system ({finish})")

            parts = list(getattr(candidate.content, "parts", None) or [])
            calls = [p.function_call for p in parts if getattr(p, "function_call", None)]

            if calls:
                contents.append(candidate.content)
                responses = []
                for fc in calls:
                    tool_calls.append(fc.name)
                    outcome = call_tool(agent, fc.name, **dict(fc.args or {}))
                    is_error = hasattr(outcome, "category")
                    payload = (
                        json.loads(outcome.model_dump_json())
                        if is_error
                        else json.loads(json.dumps(outcome, default=str))
                    )
                    responses.append(
                        types.Part(
                            function_response=types.FunctionResponse(
                                name=fc.name, response={"result": payload}
                            )
                        )
                    )
                contents.append(types.Content(role="user", parts=responses))
                continue

            text = "".join(p.text for p in parts if getattr(p, "text", None))
            if not text.strip():
                raise EngineUnavailable("model returned no content")

            # A tool-using run ends on a turn that had tools enabled, so the
            # schema was not applied. Re-ask once with schema and no tools.
            if tool_calls and not final_turn:
                contents.append(candidate.content)
                contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part(
                                text=(
                                    "Now return your final answer as JSON matching "
                                    "the required schema. Do not call any more tools."
                                )
                            )
                        ],
                    )
                )
                final = self._generate(
                    contents, self._final_config(system, output_schema)
                )

                self._usage.llm_calls += 1
                fu = getattr(final, "usage_metadata", None)
                if fu is not None:
                    extra = (getattr(fu, "prompt_token_count", 0) or 0) + (
                        getattr(fu, "candidates_token_count", 0) or 0
                    )
                    tokens += extra
                    self._usage.tokens += extra

                text = final.text or ""
                if not text.strip():
                    raise EngineUnavailable("model returned no content on final turn")

            return EngineResponse(
                parsed=json.loads(text),
                text=text,
                tokens_used=tokens,
                tool_calls=tool_calls,
                stop_reason=finish or None,
            )

        raise EngineUnavailable(
            f"agent {agent.value} exceeded {MAX_TOOL_ITERATIONS} tool iterations"
        )

    def _generate(self, contents: list[Any], config: Any) -> Any:
        """Call the model, retrying transient rate limits with the server's delay.

        The free tier throttles at a handful of requests per minute and tells us
        exactly how long to wait, so a run should pause rather than fail.
        """
        attempt = 0
        while True:
            try:
                return self._client.models.generate_content(
                    model=self._model, contents=contents, config=config
                )
            except Exception as exc:  # noqa: BLE001 — normalized by _classify
                error = self._classify(exc)
                delay = self._retry_delay_seconds(str(exc))
                retryable = delay is not None and not isinstance(
                    error, (CredentialsMissing, QuotaExhausted)
                )
                if not retryable or attempt >= MAX_RATE_LIMIT_RETRIES:
                    raise error from exc

                attempt += 1
                wait = min(delay + 1.0, MAX_RETRY_WAIT_SECONDS)
                log.warning(
                    "rate limited; retrying in %.1fs (attempt %d/%d)",
                    wait, attempt, MAX_RATE_LIMIT_RETRIES,
                )
                time.sleep(wait)

    def _final_config(self, system: str, output_schema: dict[str, Any]) -> Any:
        """Schema-constrained, tool-free config for the answer turn."""
        from google.genai import types

        return types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=_to_gemini_schema(output_schema),
        )

    @staticmethod
    def _retry_delay_seconds(message: str) -> float | None:
        """Extract the server's suggested retry delay, if it offered one."""
        match = re.search(r"[Pp]lease retry in ([0-9.]+)s", message)
        if match:
            return float(match.group(1))
        match = re.search(r"'retryDelay':\s*'(\d+)s'", message)
        if match:
            return float(match.group(1))
        return None

    @classmethod
    def _classify(cls, exc: Exception) -> EngineUnavailable:
        """Map SDK errors onto our permanent/transient distinction."""
        message = str(exc)
        code = getattr(exc, "code", None)

        if code in (401, 403) or "API_KEY_INVALID" in message:
            return CredentialsMissing(f"{type(exc).__name__}: {message}")

        if code == 429 or "RESOURCE_EXHAUSTED" in message:
            # A per-minute throttle is transient and carries a retry delay; a
            # depleted quota is permanent. Only the latter should abort the run.
            if cls._retry_delay_seconds(message) is not None:
                return EngineUnavailable(f"rate limited: {message}")
            return QuotaExhausted(f"{type(exc).__name__}: {message}")

        return EngineUnavailable(f"{type(exc).__name__}: {message}")
