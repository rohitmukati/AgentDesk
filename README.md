# AgentDesk

**A full-stack AI agent workspace**: chat, deep research with verified citations, file workspaces, sandboxed code
execution, reusable skills, multi-agent delegation and MCP connectors, all traced and evaluated with LangSmith.

Built with **LangGraph · FastAPI · Gemini (Groq fallback) · Tavily · Supabase · LangSmith**.

## Features

| Area | What it does |
|---|---|
| **Deep research** | Plans the research, searches in parallel, checks the evidence is enough, writes a report with numbered citations, **verifies every figure against the source text**, and has an independent reviewer approve or send it back. |
| **Chat assistant** | Streams answers token by token; casual questions skip the research pipeline. Stop button, edit and regenerate, per-request token/latency report. |
| **Workspaces and projects** | Per-chat file workspace, uploads (images, PDF), projects with shared instructions and files, long-term user memory. |
| **Code sandbox** | Runs agent-written Python in an isolated Docker container (no network, CPU/memory limits). |
| **Skills** | Reusable `SKILL.md` instruction packs (Excel, Word, PowerPoint, charts, FastAPI, CI/CD, ...) the agent loads on demand. |
| **Delegation** | The main agent can hand one large part of a job to a helper agent. |
| **MCP connectors** | Connect remote MCP servers (token or OAuth 2.1), SSRF-guarded, with approval cards for tools that change data. |
| **Exports** | Reports as PDF, DOCX, PPTX or CSV. |
| **Quality and safety** | 65-example eval set, LLM judge, CI quality gate, JWT auth, encrypted per-user keys, rate limits, prompt-injection and PII filters. |

![Architecture](docs/architecture.png)

## Why this project is more than a chatbot wrapper

| Concern | What was built | Where |
|---|---|---|
| **Reliability of answers** | Deterministic claim verifier: every number, year and percentage must appear in the source it cites. Separate reviewer prompt (optionally a different model) can force a rewrite or more searching. | `app/agents/research/verification.py`, `reviewer.py` |
| **Observability** | One LangSmith trace per request, pinned to the API `request_id`; every stage and web search is a child run. | `app/observability/tracing.py`, [docs/langsmith.md](docs/langsmith.md) |
| **Evaluation** | 65-example dataset, 15+ deterministic metrics + LLM judge, quality gate in CI, experiment comparison. | `evals/` |
| **Production feedback loop** | 👍/👎 in the UI writes a score onto the exact trace; a CLI turns a bad trace into a regression test. | `app/observability/feedback.py`, `evals/promote.py` |
| **Privacy** | Keys, tokens and e-mails are scrubbed from every trace payload *and error message* before upload; `LANGSMITH_HIDE_IO` hides content entirely; users appear only as pseudonymous hashes (optionally keyed). Free-text personal data is not scrubbed; see the guide. | `tests/test_tracing.py` |
| **Cost control** | Hard budgets (5 initial queries, 3 follow-ups, 2 follow-up rounds, 15 searches, 3 attempts); per-request token/latency report in the UI. Evaluations report tokens and searches (usage), not dollars. | `app/agents/research/routing.py`, `app/llm/usage.py` |
| **Resilience** | Gemini primary with automatic Groq fallback on quota/errors; graceful stop button that cancels the run. | `app/llm/fallback.py` |
| **Security** | JWT access + rotating refresh cookie, Argon2 passwords, per-user encrypted API keys (Fernet), rate limiting, prompt-injection filter (incl. leet-speak/Hinglish normalisation), sanitised search results, output guard, PII filter. | `app/core/`, `app/agents/` |

## Observability with LangSmith

```
research_agent.request                ← root run id == API request_id
├─ main_agent
├─ research_subagent
│  └─ research_workflow
│     ├─ research_planner_agent
│     ├─ evidence_search_worker       ← parallel Tavily searches, each a child run
│     ├─ research_gap_analyst_agent   ⟲ targeted_follow_up_search_worker
│     ├─ research_report_writer_agent
│     ├─ claim_verifier
│     └─ research_reviewer_agent      ⟲ rewrite / re-plan
└─ finalize
```

* **Find any request instantly**: the id an API response or log line shows is the LangSmith run id.
* **Slice traces** by streaming, app version, environment and model names; streaming requests also carry a `route:` tag.
* **Fail-open for the product, fail-closed for privacy**: if LangSmith is off or unreachable the agent behaves exactly as
  before, and if the secret-scrubbing filter cannot be installed, tracing switches itself off rather than upload unfiltered data.
* **Every agent run is traced**; a format-only follow-up ("give it as a PDF") makes no model call, so it has no trace.
* **Tested**: a test drives the real graph with scripted models and asserts one root run with every stage nested beneath it,
  and another inspects the real HTTP payload to prove secrets never leave the process.

Setup, dashboards and troubleshooting: **[docs/langsmith.md](docs/langsmith.md)**.

## Evaluation

```bash
make eval-smoke     # 5 examples, deterministic checks only, nothing uploaded to LangSmith (still calls Gemini + Tavily)
make eval           # full dataset + LLM judge → LangSmith experiment, fails if below evals/thresholds.json
make compare A=evals/results/<before>.json B=evals/results/<after>.json
```

The dataset (`evals/data/research_agent_v1.jsonl`, 65 examples) is versioned in git and covers routing, factual and
time-sensitive research, comparisons, follow-ups that depend on conversation context, numeric ground-truth questions,
false-premise questions (the right answer is "no source supports that"), ambiguous requests, and adversarial inputs
(system-prompt extraction, indirect injection, output link injection).

Scoring is layered, cheapest first:

1. **Deterministic checks** (free, reproducible): routing, citation validity, hallucinated-URL detection, figure support,
   source quality tiers, keyword/option coverage, leak detection, abstention, cost and latency.
2. **LLM judge**: faithfulness, relevance, completeness, calibration. Scores are computed from counted unsupported claims, not
   a model-emitted number, and the judge can be a different model from the writer.
3. **Gate and compare**: thresholds fail the CI job on regression; `evals.compare` shows what changed between two variants.

A weekly GitHub Action (`.github/workflows/evals.yml`) runs the full evaluation and uploads the results.

### Latest results

<!-- eval-results:start -->

_No evaluation run has been recorded yet. Run `make eval && make readme-results` to fill this section with real numbers._

<!-- eval-results:end -->

## Closing the loop: production → evaluation

1. A user clicks 👎 on an answer; the vote is attached to that answer's trace.
2. `python -m evals.promote --list-downvoted` lists those runs.
3. `python -m evals.promote <request_id> --notes "what a good answer must do"` appends a validated example to the dataset.
4. Every later experiment and CI run now covers that failure.

## Deep research

Research is always the Deep Agent pipeline: Lead Agent (plan validator) -> Parallel Researchers -> shared Evidence ledger (budgets) -> hybrid Writer / Claim Verifier / Reviewer. The Deep research switch in the + menu forces it for every message; there is no separate standard research workflow, and if the engine cannot run the request fails instead of falling back. See [docs/deep-research.md](docs/deep-research.md).

## MCP connectors

Users can connect their own remote MCP servers (token or OAuth 2.1); research uses their tools and documents as extra, verified evidence. Per-user, SSRF-guarded, read-only by default, with an approval card for tools that change data. See [docs/mcp-connectors.md](docs/mcp-connectors.md).

## Quick start

**You need:** Python 3.12+, a [Google AI Studio](https://aistudio.google.com/) key (Gemini), a [Tavily](https://tavily.com/) key,
and a free [Supabase](https://supabase.com/) project (users and chat history). A Groq key is optional (fallback model).

1. **Database:** in the Supabase dashboard open *SQL Editor*, paste the whole of [`docs/setup.sql`](docs/setup.sql) and run it.
   It creates every table and the two functions the app calls (`append_turn`, `rotate_auth_session`); running it again is safe.
2. **Install and configure:**

```bash
git clone https://github.com/adarshthakur79/agentdesk.git && cd agentdesk
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt                     # or: make install
cp .env.example .env                                    # Windows: copy .env.example .env
```

3. **Fill in `.env`:** `GOOGLE_API_KEY`, `TAVILY_API_KEY`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, plus two secrets you generate:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"                              # JWT_SECRET_KEY
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # API_KEY_ENCRYPTION_KEY
```

4. **Run:** `make run` (or `python -m uvicorn app.main:app --reload`) and open http://127.0.0.1:8000/ui. API docs are at `/docs`.

For a reproducible install of the versions the tests last passed on: `pip install -r requirements.txt -c constraints-tested.txt`.
Add `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` to `.env` to enable tracing.

### Run with Docker

```bash
cp .env.example .env            # fill in the keys first
docker compose up --build       # app + Redis → http://localhost:8000/ui
# or, without compose:
make docker && docker run --rm --env-file .env -p 8000:8000 agentdesk
```

The optional code-execution sandbox uses a separate image: `docker build -t agentdesk-sandbox sandbox/` (set `SANDBOX_ENABLED=true`; needs Docker on the host).

## Tests

```bash
make test           # ~1,340 tests, fully offline: providers, LangSmith and the web are scripted or stubbed
```

CI runs the suite on Python 3.12 and 3.13 against the pinned versions in `constraints-tested.txt` for every push and pull request,
plus a non-blocking weekly job on the newest allowed versions that warns when an upstream release breaks something.

## Project layout

```
app/
  agents/orchestrator/   research delegation + final safety pass (output guard); the single agent loop is agents/chat_tools.py
  agents/tool_registry.py  tools + their prompt text, registered in one place (add a tool without editing the loop)
  agents/messages.py     text / image / PDF content blocks for the user's turn;  core/attachments.py validates uploads
  agents/research/       planner, parallel search, gap analyst, writer, claim verifier, reviewer
  llm/                   Gemini/Groq models, automatic fallback, per-request usage accounting
  observability/         LangSmith tracing, secret scrubbing, user feedback
  api/ services/ core/   FastAPI routes, auth, chat memory, exports (PDF/DOCX/PPTX/CSV), security
  static/ templates/     the web UI (streaming, stop button, activity timeline, ratings)
evals/                   dataset, deterministic checks, LLM judge, runner, compare, promote
docs/                    architecture diagram, LangSmith guide, database schema
scripts/manual/          one-off connectivity checks for each provider
```

## Deployment and host access

* **Deploy:** the repository ships a `Dockerfile`, `railway.json` and a CI `docker` job. First push, Railway settings and every
  required variable are in [docs/deploy.md](docs/deploy.md).
* **Host access (local development only):** with `HOST_ACCESS_ENABLED=true` the agent can list/read/write files inside one folder
  you choose and run allow-listed commands (git, gh, railway, python, npm, docker) on your own machine, so one prompt can take a
  project from tests to a private GitHub repo, CI and a Railway deploy. Every write and every command shows an Allow/Deny card;
  secrets are never readable and git refuses to commit or push them. It is refused in production. Details and honest limits:
  [docs/host-access.md](docs/host-access.md).

## Production

Set `APP_ENV=production` (or `staging`, which is equally strict). In that mode:

* the app refuses to start if `MCP_ALLOW_PRIVATE_HOSTS=true` (SSRF guard off), if `JWT_SECRET_KEY` / `API_KEY_ENCRYPTION_KEY` are missing, or if `WEB_CONCURRENCY>1` without `REDIS_URL`; the same settings are also ignored by the code that reads them;
* `ALLOW_SERVER_KEY_FALLBACK` defaults to off, so users must bring their own keys unless you opt in;
* `TRUST_PROXY_HEADERS` is off by default in every mode; turn it on only behind your own reverse proxy;
* an unrecognised `APP_ENV` is an error, so a typo cannot silently mean "development".

## Known limitations

* The claim verifier checks **figures** (numbers, years, percentages) against source text; it cannot judge whether a prose sentence is true. The LLM judge covers that in evaluation, not at request time.
* The request rate limiter and the in-process caches are per worker. The deep-research daily limit and the MCP call budget are shared across workers when `REDIS_URL` is set.
* The PII filter is regex-based and not exhaustive.
* The evaluation dataset is small (65). It is built to catch regressions and compare variants, not to produce a statistically tight accuracy figure; use `--repetitions` to measure run-to-run variance.

## License

MIT, see [LICENSE](LICENSE).
