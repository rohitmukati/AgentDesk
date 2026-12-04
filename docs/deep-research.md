# Deep research mode

Deep mode is an **evidence engine**, not a second pipeline. A toggle in the UI (`research_mode: "deep"`) picks which engine
gathers evidence and automatically enables extended thinking for the request; everything after evidence gathering is shared,
so deep answers get the same verification as standard ones. The default deep lead model uses `GEMINI_THINK_REASONING_EFFORT`;
an explicit `DEEP_LEAD_MODEL` override keeps its configured provider settings.

```
query → main agent loop (Deep Research switch, or the model's own research_report call)
research → engine select (toggle on + deepagents installed + kill switch on + daily quota left)
   ├─ standard: planner → search → gap analyst
   └─ deep: lead agent → plan validator (code) → parallel researcher workers → evidence ledger → coverage/gaps
        (limits: time, tokens, searches, steps; falls back to standard when nothing was gathered)
→ writer → claim verifier → citation/URL grounding → reviewer → link scrub → output guard → response
```

The response and the SSE `done` event carry `engine_used`: `standard`, `deep`, `deep_partial` (the deep run failed after
collecting some evidence) or `standard_fallback` (deep gathered nothing). Each research run logs one
`research_run engine=… attempts=… sources=… evidence=… approved=…` line.

## Why this shape
* The agent gathers; deterministic code verifies. Guardrails live outside the agent.
* The plan validator (`deep/validator.py`) drops empty, too short and near-duplicate questions, caps questions at 6 and the
  outline at 8, and rejects an unusable plan. After two rejections the original task becomes the single question.
* One evidence ledger (`EvidenceCollector`) enforces the shared budget across all workers.

## Configuration (`.env`)
| Variable | Default | Meaning |
|---|---|---|
| `DEEP_RESEARCH_ENABLED` | true | Kill switch. false makes deep requests run on the standard engine. |
| `DEEP_TIMEOUT_SECONDS` | 240 | Wall-clock limit for the deep run. |
| `DEEP_MAX_TOKENS` | 250000 | Token ceiling for the deep run. |
| `DEEP_MAX_RESEARCHERS` | 4 | Parallel workers the lead agent may launch. |
| `DEEP_DAILY_LIMIT` | 20 | Deep runs per user per UTC day. 0 = unlimited. Shared across workers when `REDIS_URL` is set. |
| `DEEP_LEAD_MODEL` / `DEEP_SUBAGENT_MODEL` | empty | Optional model overrides. |

## Runbook
* Deep mode too slow or costly: lower `DEEP_TIMEOUT_SECONDS`, `DEEP_MAX_TOKENS` or `DEEP_MAX_RESEARCHERS`, or set `DEEP_RESEARCH_ENABLED=false`.
* Many `standard_fallback` results: the model is not calling tools reliably; try `DEEP_LEAD_MODEL` with a stronger model.
* Measure it: `python -m evals.run_eval --offline --judge --engine deep --variant deep` and compare with a `standard` run.
  The `Deep engine ran cleanly` row shows how often it ran without falling back.

## Known limits
* The daily quota is counted in Redis when `REDIS_URL` is set; without it, it is per worker process (fine for one worker only).
* No checkpoint/resume of a deep run yet (needs a Postgres checkpointer).
* Not yet measured against real Gemini; run the eval before trusting cost and quality numbers.
