# Pipeline Sentinel

An agentic system for **log analysis**, **data pipeline debugging**, and **alerting**.

Three LLM-powered agents run in sequence. Each has its own tool allowlist, its
own reasoning effort, and a schema-constrained output contract. Two backends are
supported — **Gemini** (default) and **OpenAI** — behind one `Engine` protocol:

| Agent | Job | Effort |
|---|---|---|
| `log_analyst` | Triage the log stream into evidence-backed findings | medium |
| `pipeline_debugger` | Rank root-cause hypotheses; compute blast radius | high |
| `alert_strategist` | Decide what is actually worth paging a human about | low |

## Package map

```text
src/pipeline_sentinel/
  contracts/      Pydantic contracts (observations, findings, alerts, run)
  agents/         engine + the three agents + output schemas
  tools/          mock observability tools with allowlist enforcement
  alerting/       dedup, throttle, routing, console + webhook sinks
  scenarios/      mock fixtures with known-correct answers
  runtime/        injectable clock and ID generation
  orchestrator.py sequential run: logs -> root cause -> alerts
  cli.py          command-line entry point
```

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[llm,dev]'

# Pick one:
export GOOGLE_API_KEY=...      # --provider gemini (default)
export OPENAI_API_KEY=sk-...   # --provider openai
```

Choose the backend with `--provider` (or `PIPELINE_SENTINEL_PROVIDER`); each has a
sensible default model that `--model` overrides. Without a usable key the run fails
cleanly with setup instructions rather than a traceback, and three failure modes are
reported distinctly because the fixes differ: a missing key, a depleted quota, and a
transient rate limit (retried automatically using the server's suggested delay).

## Run

```bash
# Upstream renamed a column; transform fails, downstream stages skip.
pipeline-sentinel --scenario schema_drift

# Everything reports SUCCESS but row counts collapsed ~85%.
pipeline-sentinel --scenario silent_throughput_drop

# A throttled source API inflates every downstream stage.
pipeline-sentinel --scenario cascading_latency

# Control case — correct behavior is to find nothing and alert on nothing.
pipeline-sentinel --scenario healthy
```

Useful flags:

```bash
--dry-run                    # run agents and suppression, deliver nothing
--provider openai            # switch backend (default: gemini)
--model gemini-flash-latest  # override the provider's default model
--webhook-url https://...    # enable the webhook sink alongside console
--min-severity high          # suppress anything below this
--max-llm-calls 4            # hard budget ceiling
-v                           # debug logging
```

Exit codes: `0` clean, `1` findings reported, `2` run failed or budget exhausted.

## Scenarios

Each fixture encodes a failure mode with a known-correct answer, so agent quality
can be evaluated without a live data source:

- **`schema_drift`** — Root cause is the *extract* (`amount_usd` → `order_amount_usd`),
  not the transform that threw the exception. Tests whether the debugger traces
  upstream instead of blaming the first stage to report an error.
- **`silent_throughput_drop`** — Every stage logs `SUCCESS`; only row counts reveal
  the problem. Tests whether the system catches failures that logs alone miss.
- **`cascading_latency`** — One throttled source API slows five stages. Tests
  whether the strategist emits *one* alert about the cause rather than five about
  symptoms.
- **`healthy`** — Nothing is wrong. Tests whether the system stays quiet.

## Design notes

**Evidence is mandatory.** Every `Finding` requires at least one `Evidence` entry
whose `sample` holds verbatim log lines the agent actually retrieved. The contract
enforces `minItems: 1`, and the parser drops findings that arrive without it. This
is the main guard against a model asserting things the data does not support.

**Tools are allowlisted per agent.** The alert strategist cannot read raw logs; the
log analyst cannot diff schemas. `tool_schemas_for()` only offers each agent its own
tools, and `call_tool()` refuses out-of-allowlist calls with a `POLICY_DENIAL` error
record rather than executing them — so a model that asks for the wrong tool gets a
correction, not a crash.

**Suppression order is deliberate.** Dedup runs *before* the rate limiter, so a
single flapping alert cannot consume the window's budget and starve genuinely new
alerts. Within a window, alerts are dispatched most-severe-first for the same reason.

**Failures degrade rather than abort.** If the log analyst fails, the debugger still
runs. Partial findings with no root cause is more useful to an on-call engineer than
a stack trace. Two failures are the exception and short-circuit immediately, since
every later agent would fail identically: missing credentials, and `insufficient_quota`
(a permanent 429 — distinguished from a retryable rate limit by its error code).

**Everything is deterministic under test.** `FixedClock` and sequential IDs mean
timestamps and identifiers are reproducible; `tests/stub_client.py` replays scripted
Chat Completions responses so the full orchestrator, tool loop, and alerting pipeline
are tested end-to-end with no API key and no network.

**Provider quirks are contained in the engines.** The agents, prompts, contracts, and
alerting are backend-agnostic; only `agents/engines/` knows the difference.

*OpenAI* — tool arguments arrive as a JSON *string* that can be malformed, so the engine
returns a parse error to the model as a tool result rather than letting the run die.
Structured output uses `response_format` strict mode, which requires
`additionalProperties:false` and a fully-populated `required` on every nested object;
`_strictify()` enforces that, because a violation is a hard 400.

*Gemini* — schema types are UPPERCASE and `additionalProperties` is rejected outright,
so `_to_gemini_schema()` rewrites the dialect (nullable unions collapse to a `nullable`
flag). Tools and `response_schema` cannot be combined, so a tool-using turn is followed
by one schema-constrained, tool-free turn — which is why Gemini costs roughly one extra
call per agent. Automatic function calling is disabled explicitly; left on, the SDK
would execute tools itself and bypass the allowlist.

## Tests

```bash
.venv/bin/python -m pytest -q      # 49 tests
.venv/bin/python -m ruff check src tests
```

Coverage includes allowlist enforcement, error-signature normalization, schema-diff
detection, dedup/throttle/routing/severity behavior, sink failure isolation, budget
exhaustion, refusal handling, malformed tool arguments, Gemini schema translation, and
the credential and quota short-circuits.

## Status

The deterministic half — tools, contracts, alerting, orchestration — is fully tested.

**The agents have been run live against Gemini on `schema_drift`, and they passed the
scenario's central test.** The debugger correctly attributed the failure to the upstream
column rename (`amount_usd` → `order_amount_usd`) rather than the transform stage that
threw the exception, independently surfaced a `schema_drift` finding the log analyst had
missed, and produced correct remediation plus an honest caveat that the data cannot show
whether the rename was intentional. The log analyst produced evidence-backed findings
with sane severity ranking and correctly declined to diagnose root cause.

Two caveats. The debugger returned `1.00` confidence on its single hypothesis, which is
overconfident for a bounded log window — the prompt now caps the scale below 1.0 and
asks for an alternative hypothesis, but that change is **not yet re-verified live**. And
`silent_throughput_drop`, `cascading_latency`, and `healthy` remain unexercised: the
Google key is free-tier and capped at 20 requests/day/model, which one full three-agent
run very nearly exhausts. The OpenAI key authenticates but has no billing credit.

## Extending

**Real data sources.** The tools read from an `ObservationWindow` held by
`ToolRuntime`. To go live, build that window from your actual backend (Datadog,
CloudWatch, Airflow metadata) and call `set_tool_runtime()`. No agent or contract
code changes.

**More sinks.** Implement the `AlertSink` protocol — `name`, `kind`, and
`deliver(alert)` that raises on failure — then register it in the dispatcher's sink
map. Slack and PagerDuty are each a small adapter over `WebhookSink`.
