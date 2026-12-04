---
name: python-code
description: Write, run and test Python programs and scripts (CLI tools, sqlite apps, auth, algorithms) in the sandbox, with tests and safe defaults for passwords and SQL.
---

# Python programs that run and are tested

Use `sandbox_run_python` (one-off code) or `sandbox_run_bash` (`python -m pytest`). The sandbox has no internet and cannot
install packages: use the standard library plus what the sandbox has (numpy, pandas, matplotlib, openpyxl, python-pptx,
python-docx, pillow, fastapi, httpx, pytest, sqlalchemy, pyjwt, langgraph, langchain-core).

## Steps
1. Say in one sentence what the program must do. For more than one file, make a project folder (see `fastapi-projects` or
   `genai-agents` when the job is a web API or an LLM agent system) and create the files with `workspace_create_file`.
2. Keep the code simple and in small functions. Put the demo or test code AFTER the functions.
3. Run it. Every run is a new process, so imports and setup go at the top. Show the user the REAL output of the run, not an
   output you imagine. If it fails, read the error, fix it and run again.
4. For anything beyond a toy, add tests (`tests/test_*.py`) and run them with `python -m pytest -q -p no:cacheprovider`
   through `sandbox_run_bash`. Quote the pass/fail line in your answer.
5. A program that waits for input (`input()`) or serves forever (`uvicorn.run`) cannot be run here: test the functions or use
   FastAPI's `TestClient` instead, and tell the user the command to start it on their own machine.
6. Tell the user the file names you created. For a project with many files, offer a download:
   `python -m zipfile -c project.zip project_folder/` (the zip then appears in the files panel).
7. Say plainly what you could not test (for example real network calls or a real LLM).

## Safe defaults (do not skip these, even in a demo)
- Passwords: never store them in plain text and never use plain SHA-256/MD5. Use a random salt and a slow hash from the
  standard library, and compare with `hmac.compare_digest`:
```python
import hashlib, hmac, os

def hash_password(password: str) -> str:
    salt = os.urandom(16)
    return salt.hex() + "$" + hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32).hex()

def verify_password(password: str, stored: str) -> bool:
    salt_hex, digest_hex = stored.split("$")
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest.hex(), digest_hex)
```
- SQL: always use `?` placeholders (`cursor.execute("... WHERE name = ?", (name,))`), never f-strings with user input.
- Secrets (API keys, signing keys) come from environment variables, never written in the code.
- Do not use `eval`/`exec` on user input. Login errors must not reveal whether the username exists.
- Say in the answer that this is a learning/demo level and what a production system would add (rate limiting, HTTPS, email
  verification, password reset).
