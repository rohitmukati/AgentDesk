# Host access (the agent works on your own machine)

Local development only. Off by default. Lets the MAIN agent look at a project folder on your computer, write files and run
a few allow-listed programs (git, gh, railway, python, pip, pytest, node, npm, docker), so one prompt such as "make a CI/CD
pipeline, push it to GitHub and deploy it on Railway" can be done end to end. You only click Allow/Deny, log in, and paste
secrets in the hosting dashboard.

## Turn it on
```
WORKSPACE_TOOLS_ENABLED=true
HOST_ACCESS_ENABLED=true
HOST_ACCESS_ROOT=C:\myprojects
```
Restart the server. Optional: `SKILLS_ENABLED=true` so the agent can load `skills/ci-cd-host`.
Not offered when: the switch is off, the root is missing / not a folder / a drive root, `APP_ENV` is `staging` or `production`
(startup validation fails with a clear message if the switch is on there), or workspace tools are off.
Helpers created by `delegate` never get these tools (they are not part of `worker_tools()`).

## Tools
| Tool | What | Asks you? |
| --- | --- | --- |
| `host_list_files(path, max_depth)` | list a folder (secret-looking names hidden) | no |
| `host_read_file(path)` | read a text file, capped | no |
| `host_write_file(path, content)` | create/overwrite a text file | yes, shows path + preview |
| `host_run_command(command, cwd)` | run ONE program | yes, shows the exact command + folder |

## Safety layers
* Paths: `realpath` must stay inside the root. Refused: `..`, absolute paths outside, UNC/device paths, drive switches,
  `:` (alternate data streams), links/junctions leaving the root, 8.3 short names, trailing dots/spaces, reserved names.
* Never readable: `.env*`, `*.pem`, `*.key`, `id_rsa*`, `.git/config`, names with credentials/secrets/tokens, `.ssh`, `.aws`, ...
  Never writable: anything in `.git/` and the same secret files.
* Commands: no shell (argv list, `shell=False`), program resolved with `shutil.which`, allow-list only
  (extend with `HOST_EXTRA_PROGRAMS`; shells, `rm/del/rd/format`, `curl`, `ssh` can never be added). Refused characters:
  `| & ; > < ` $( %` and line breaks. Denied: force push, `git config --global`, git options before the sub-command
  (`-c`, `-C`), `gh auth token`, `gh secret`, `gh api`, `railway variables/run/shell`, inline code (`python -c`, `node -e`),
  `npm publish/exec/config`, docker `--privileged`, bind mounts, the docker socket, arguments naming secret files.
* Git guard: `git add -f/--force` (also abbreviated, like `--forc`) is refused; so are abbreviated force-push flags. Before `git commit` and
  `git push` the tool lists the tracked files (read-only) and refuses when a real `.env*` file (not `.env.example`), a key or a
  credentials file is tracked. A commit is also refused when the staged changes contain the exact value of one of this app's own secret
  variables. The remedy (`git rm --cached`) is left to the user's own terminal.
* The child process gets a scrubbed environment (no app secrets), a timeout, an output cap, and the whole process tree is
  killed on timeout or when you press Stop.
* Output is redacted (`ghp_`, `github_pat_`, `AIza`, `gsk_`, `sk-`, private key blocks, passwords in URLs, this app's own secret
  values) and passed through `sanitize_external_text` before the model, the logs or the saved chat see it.
* Approval: every write and command. The approval is bound to a SHA-256 of the exact arguments and expires (120 s, no answer =
  Deny). A changed command needs a new card. "Always allow" is not supported: the old button in the card is treated as
  "Allow once" and nothing is remembered.
* Audit: `data/host_audit.jsonl` (git-ignored): time, command or path, folder, exit code. No output, no secrets.

## Honest limits
* The git guard knows file names and this app's own secret values. A secret with an unknown shape pasted into a source file is not
  caught; and `python script.py` or `pytest` can read `.env` from disk (the card shows the command, and the script was shown when it was written).
* An allow-listed program can still do a lot (`python script.py`, `npm run x`, `git commit` hooks run code). The safety comes from
  you reading the card, not from the allow-list alone. Allow only commands you expect.
* The path checks are not atomic: a file could be swapped for a link between the check and the write by another local process.
* Windows junction/short-name/ADS behaviour is implemented but could only be unit-tested with text rules, not on a real Windows disk.
* Approvals live in memory in one server process (fine for local `uvicorn`); restarting the server drops pending cards.
* Redaction is pattern based. A secret with an unusual shape that is not in this app's environment can still pass.
* `git push` uses YOUR git login. Anything you are allowed to push, the agent can push once you click Allow.
* `.env.example` is blocked too (the rule is `.env*`).
