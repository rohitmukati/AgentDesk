# Deploying agentdesk (GitHub + CI + Railway)

This is the manual guide. The same job can be done by the agent itself on your own computer (see
[host-access.md](host-access.md)); that flow follows exactly these steps. Nothing here was run against a real GitHub or
Railway account by the author of this file, so treat the Railway screens and settings as "check the current Railway docs".

## What gets deployed

* `Dockerfile` builds the image (copies `app/` **and** `skills/`, runs as a non-root user, listens on `$PORT`).
* `railway.json` tells Railway to build that Dockerfile and to check `/health/ready` before it switches traffic.
* `.github/workflows/ci.yml` runs the tests (`test`), an early-warning run on the newest libraries (`test-latest`) and the
  `docker` job: build the image, check `skills/` is inside it, start it and call `/health`.
* The hosted app cannot run the code sandbox (no Docker on the host), so `SANDBOX_ENABLED=false` there. File tools, skills,
  delegate helpers, projects and `web_read` work as usual.

## 1. First push (once, from your computer)

The first push of the source needs your files, so it is done where they are. Create an EMPTY **private** repository on GitHub
(no README, no .gitignore), then in the project folder:

```
git status
git init
git add .
git commit -m "Initial commit"
git branch -M main
git remote add origin https://github.com/<you>/agentdesk.git
git push -u origin main
```

Run `git status` first and read the list: `.env`, `.venv/` and `data/` must NOT appear (the `.gitignore` covers them). If `.env`
is listed, stop and fix `.gitignore`. After this push the GitHub Actions run starts by itself.

With host access switched on (local development only) you can instead ask the agent to do these steps; it shows an Allow/Deny
card for every command and refuses to commit or push when a real `.env`, a key file or one of this app's own secret values is staged.

## 2. Railway

1. Railway -> New Project -> Deploy from GitHub repo -> pick the repository. Railway reads `railway.json` and builds the Dockerfile.
2. Add the variables below in the service's **Variables** tab (paste the values yourself; never send them through the chat).
3. Settings -> Networking -> Generate Domain. Put that `https://...` address into `PUBLIC_BASE_URL` and `CORS_ORIGINS`, redeploy.
4. Open `<domain>/health` (always 200) and `<domain>/health/ready` (200 only when the required settings below are present).

### Variables

| Variable | Value | Why |
|---|---|---|
| `APP_ENV` | `production` | turns on the startup safety checks |
| `JWT_SECRET_KEY` | 32+ random bytes (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) | startup refuses a shorter key in production |
| `API_KEY_ENCRYPTION_KEY` | a Fernet key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) | startup refuses to run without it; changing it makes saved user keys unreadable |
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | from your Supabase project | chat store; `/health/ready` is 503 without them. Run the SQL files in `docs/` once |
| `GOOGLE_API_KEY`, `TAVILY_API_KEY`, `GROQ_API_KEY` | your keys | the server's own model/search keys. In production `ALLOW_SERVER_KEY_FALLBACK` defaults to `false`, so users must save their own keys unless you set it to `true` (you then pay for their use) |
| `PUBLIC_BASE_URL` | the public `https://` address | OAuth callbacks of MCP connectors use `PUBLIC_BASE_URL/api/v1/oauth/mcp/callback` |
| `CORS_ORIGINS` | your front-end origin(s), not localhost | startup warns when it contains localhost |
| `TRUST_PROXY_HEADERS`, `FORWARDED_ALLOW_IPS` | `true`, `*` | the app sits behind Railway's proxy; without them the rate limiter sees one address for everybody. Only safe because the service is reachable only through that proxy |
| `SANDBOX_ENABLED` | `false` | no Docker on the host |
| `WORKSPACE_TOOLS_ENABLED`, `SKILLS_ENABLED`, `DELEGATE_ENABLED`, `PROJECTS_ENABLED`, `WEB_READ_ENABLED` | `true` | the features that do not need Docker |

Never set `HOST_ACCESS_ENABLED=true` here: startup refuses it in staging and production. Do not set `MCP_ALLOW_PRIVATE_HOSTS=true`
either (startup refuses it). `WEB_CONCURRENCY` stays at its default (1); more than one worker needs `REDIS_URL`.

## 3. CI/CD flow after the first deploy

Every push to `main` runs `test` and then `docker`. Railway can deploy a new commit when its checks pass (Settings -> "Wait for CI",
if your plan has it) or on every push; pick the first so a red build never reaches users. The agent can read the CI result with the
GitHub MCP Actions tools or `gh run list` / `gh run view --log-failed` and read deploy logs with the Railway MCP.

## Limits you should know

* The container disk is ephemeral: chat workspaces (`data/workspaces`) vanish on every redeploy. The chat history itself is in Supabase.
  A Railway volume can keep workspaces, but it was not tested here with the non-root user (uid 10001); check Railway's documentation
  on volume permissions first.
* The Docker healthcheck only calls `/health` (liveness); readiness is Railway's `healthcheckPath`.
* The `docker` CI job proves that the image starts and answers `/health`; it does not prove that your production variables are right.
  `/health/ready` on the real deployment does that.
* Free or trial Railway plans change over time; check the current limits before relying on one.
