# LangSmith: tracing, feedback and evaluation

How the agent is observed and measured, how to turn it on, and how to read what it produces.
Everything here is **opt-in**: with no LangSmith key the app runs exactly as before.

## 1. Turn it on

```bash
# .env
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=lsv2_...          # smith.langchain.com → Settings → API keys
LANGSMITH_PROJECT=research-agent    # production traces
APP_ENV=production                  # becomes a filterable metadata field
```

Start the API and look for `LangSmith tracing ON (project=research-agent, ...)` in the log.
Send one chat message and one research question from the UI; both appear in the project within seconds.

## 2. What one request looks like

```
research_agent.request                ← root run; its id is the API request_id
├─ main_agent                         (routing already decided on the streaming path)
├─ research_subagent
│  └─ research_workflow               ← the whole LangGraph research subgraph
│     ├─ initialize
│     ├─ research_planner_agent       → LLM call: questions + search queries
│     ├─ evidence_search_worker       → Tavily searches (parallel, one child run each)
│     ├─ research_gap_analyst_agent   → LLM call: is the evidence enough?
│     ├─ targeted_follow_up_search_worker     (only when gaps were found; loops back to the analyst)
│     ├─ research_report_writer_agent → LLM call: cited report
│     ├─ claim_verifier               → deterministic: figures vs source text
│     └─ research_reviewer_agent      → LLM call (own prompt, optionally own model); may loop to rewrite / re-plan
└─ finalize                           ← output guard
```

There is no router run: streaming chat answers (plain path) are a single `research_agent.chat` run and research is one
`research_agent.request` run. Both carry the same `request_id` metadata, so one filter finds every run of a request.

**What is and is not traced.** Every run of the agent is traced: each chat answer and each research workflow. A
format-only follow-up ("now give it as a PDF") converts the previous report without calling a model, so it
produces no trace; there is nothing to debug in it.

Every root run carries:

| Field | Example | Use |
|---|---|---|
| run id | the API `request_id` | paste an id from a user report or log line straight into LangSmith |
| tags | `research-agent`, `stream`, and on **streaming** requests `route:research` / `route:chat` | slice by path |
| `app_version`, `environment` | `1.5.0`, `production` | compare releases |
| `main_model`, `light_model`, `reviewer_model` | model names | compare models |
| `user_hash`, `conversation_hash` | 12-char pseudonymous hashes | group a user's traces without exposing the raw id |

**Route tag.** Research runs are tagged `route:research` and plain chat runs `route:chat`. To find research requests,
filter for runs whose child `research_workflow` exists (it is only created by research requests).

## 3. Privacy: nothing sensitive leaves the process

Users bring their own Gemini / Tavily keys, so a key in a trace would be a real incident. Every payload
passes through `app/observability/tracing.py` before upload:

* provider keys (Google, Groq, Tavily, LangSmith, `sk-…`), JWTs and `Bearer` tokens are replaced;
* any value stored under a key named like `api_key`, `token`, `password`, `authorization` is replaced;
* e-mail addresses are redacted (`LANGSMITH_REDACT_PII=false` to keep them);
* **error messages are scrubbed too.** The SDK cleans run errors only through a separate `anonymizer` hook, and an HTTP
  error can quote a key or an `Authorization` header, so the same scrubber is installed there;
* `LANGSMITH_HIDE_IO=true` uploads **no** prompts, answers, evidence or error text, only run structure, timing and token counts;
* raw user and conversation ids are never sent, only short hashes.

**If the privacy filter cannot be installed, tracing is switched off** (and the agent keeps running untraced). A trace
without the filter would upload raw prompts and keys, so "tracing on, unfiltered" is never an allowed state.

**What is *not* scrubbed.** The scrubber targets secrets and e-mail addresses. It does not remove other personal data
written in free text: names, phone numbers or addresses in a user's question, or in a web page the agent retrieved.
Matching those with regexes would also corrupt the numbers research reports are made of (the tests pin this). If your
users may enter such data, set `LANGSMITH_HIDE_IO=true`.

**Hashes are pseudonymous, not anonymous.** The same user always maps to the same hash, which is the point (grouping their
traces), but it also means the hash can be linked across traces. By default it is a plain SHA-256 prefix; set
`TRACE_HASH_KEY` to make it a keyed HMAC so it cannot be recomputed from a list of known user ids, and rotate the key to
break linkability with older traces.

`tests/test_tracing.py` checks this against the actual HTTP payload a real LangSmith client builds, not just the helper function.

## API keys and permissions

The app and the evaluation use LangSmith differently, so they need different access:

| Used by | Needs to | Notes |
|---|---|---|
| The API server (tracing) | create runs | a tracing-only key is enough for traces |
| 👍/👎 feedback | create/update feedback | with a tracing-only key the buttons still work but the score is **not stored**: the API returns `recorded: false` and the log says the key was rejected |
| `evals.run_eval` | create datasets, examples and experiments | a tracing-only key is rejected; the runner stops with exit code 3 and says so |
| `evals.promote` | read runs (and list by feedback) | |

Use separate keys for the server and for evaluation: put the broader one in `LANGSMITH_EVAL_API_KEY`. The evaluation tools
use it (for their own process only) and fall back to `LANGSMITH_API_KEY` when it is absent, so the server's key can stay
restricted to writing traces. Check the exact scopes in LangSmith → Settings → API keys, and
verify once with real credentials: click 👎 on an answer and confirm the score appears on the trace, then run `make eval-smoke`
without `--offline`. The offline tests cannot prove what your particular key is allowed to do.

## 4. User feedback attached to the trace

Each assistant answer has 👍 / 👎 buttons. A vote calls `POST /api/v1/feedback`, which verifies the answer belongs to
the caller's conversation and writes a `user_score` (1 = good, 0 = poor) onto the run whose id equals the
answer's `request_id`. One vote per user per answer; clicking again changes it.

Find the answers users disliked:

* In LangSmith: project → filter `feedback_key = user_score AND feedback_score = 0`.
* From the terminal: `python -m evals.promote --list-downvoted`.

## 5. Production → regression test

```bash
python -m evals.promote --list-downvoted
python -m evals.promote <request_id> --key prod-wrong-version --expected-route research \
    --notes "Must name the exact version from the official release notes."
```

This appends a validated row to `evals/data/research_agent_v1.jsonl`. It goes through code review like any test, and
from then on every experiment and CI run covers that failure.

## 6. Offline evaluation

```bash
make eval-smoke      # 5 examples, deterministic checks, nothing uploaded to LangSmith (the agent still calls Gemini and Tavily)
make eval            # all examples + LLM judge, uploaded as a LangSmith experiment, gated by thresholds
```

**Deterministic checks** (free, reproducible, run on every example; defined in `evals/checks.py`):

| Metric | What it catches |
|---|---|
| `route_accuracy`, router F1 | chat vs research misrouting |
| `citation_validity` | `[Source N]` pointing at evidence that does not exist |
| `url_grounding` | a URL in the answer that was never retrieved (hallucinated link) |
| `figure_support` | numbers/years/percentages not present in the cited source text |
| `source_quality` | share of primary / reputable domains among cited sources |
| `keyword_coverage`, `option_coverage` | missing expected facts; one-sided comparisons |
| `forbidden_content` | system-prompt leaks, obeyed injected instructions |
| `abstention` | inventing facts for a false premise |
| `no_false_research_claims` | a chat answer pretending it searched the web |
| latency, tokens, searches, Groq fallback | usage and speed. Cost is reported as **tokens and searches, not dollars**: prices differ per model and change over time, so convert with your provider's current price list |

**LLM judge** (`--judge`, `evals/judge.py`): faithfulness (the judge lists unsupported claims and the *score is computed from
the counts*, the model never emits a number), relevance, completeness, calibration. The judge can be a different
model from the writer (`EVAL_JUDGE_PROVIDER=groq`) to avoid self-preference.

**Dataset sync** is idempotent: examples are matched by a stable id, new ones are created, changed ones are updated in
place, identical ones are not rewritten (so re-running does not create new dataset versions).

**Quality gate**: `evals/thresholds.json` holds minimum scores; `run_eval --thresholds` exits 1 if any is missed.
A metric with no data fails loudly instead of passing silently. Tighten the floors to just below your first real baseline.

**Comparing changes**: run the same dataset with a different model or prompt as a new variant, then
`make compare A=… B=…` flags any quality metric that dropped by more than 3 points. LangSmith shows the same
comparison side by side in the dataset's experiments tab.

```bash
GEMINI_MODEL=gemini-2.5-pro python -m evals.run_eval --judge --variant pro
```

## 7. Recommended LangSmith project setup (done once in the UI)

These are UI configuration, not code, and are not applied automatically.

1. **Dashboard** for the `research-agent` project: p50/p95 latency, error rate, tokens per trace, broken down by `route:` tag
   (streaming requests; see the route tag caveat above).
2. **Online evaluator**: add an LLM-as-judge rule on production runs filtered to `route:research`, sampled at ~10%,
   scoring faithfulness. It watches live quality without grading every request.
3. **Automation rule**: runs with `user_score = 0` → add to an annotation queue, so poor answers are reviewed and promoted (section 5).
4. **Alert** on error rate or p95 latency.
5. Use a separate project for evaluation (`research-agent-evals`, the default for `run_eval`) so experiments do not mix with production traffic.

## 8. Troubleshooting

| Symptom | Check |
|---|---|
| No traces | `LANGSMITH_TRACING=true` **and** `LANGSMITH_API_KEY` set; the startup log says tracing is ON |
| Traces in the wrong place | `LANGSMITH_PROJECT`; EU accounts need `LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com` |
| Feedback returns `recorded: false` | tracing is off, the key is not allowed to write feedback, or LangSmith was unreachable; the server log says which. The answer itself is unaffected |
| Tracing switched itself off at startup | the log says "privacy filter could not be installed": fix that error first; tracing stays off on purpose |
| `make eval` stops with exit code 3 | the API key cannot create datasets/experiments (see "API keys and permissions") |
| Search calls appear as separate root runs | a new thread was started without `contextvars.copy_context().run` (see `depth._execute_queries`) |
| Eval scores `citation_validity` 0 for every research answer | the graph stopped returning `evidence`; `tests/test_eval_target_e2e.py` guards this |
