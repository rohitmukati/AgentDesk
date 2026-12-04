---
name: fastapi-projects
description: Build a multi-file FastAPI project (routes, models, sqlite database, auth, tests) in the workspace and prove it works with pytest and TestClient.
---

# FastAPI projects

The sandbox has fastapi, pydantic, httpx, sqlalchemy, pyjwt and pytest but NO internet, and a server that keeps running
cannot be started here. So you prove the API works with FastAPI's `TestClient` inside pytest, then give the user the command
to run it on their own machine.

## Steps
1. Plan the endpoints first (method, path, input, output, status codes) and list them in one short message to yourself.
2. Create the files with `workspace_create_file`, one call per file, in a project folder such as `authapi/`:
   `app/__init__.py` (empty), `app/db.py`, `app/security.py`, `app/main.py`, `tests/test_*.py`, `requirements.txt`, `README.md`.
3. Use pydantic models for request bodies (with `Field` limits), `HTTPException` for errors, `Depends` for shared logic
   such as "current user", and correct status codes (201 create, 401 not logged in, 404 missing, 409 duplicate).
4. Write tests for the happy path AND the failures (duplicate, wrong password, no token). If users own data (todos, notes, orders),
   also write an isolation test: user A creates an item; user B must get 404 when reading, changing or deleting it, and A's item
   must still be there afterwards. Tests must not touch the real
   database file: start each test run in an empty temp folder (see the example).
5. Run from the project folder with `sandbox_run_bash`: `cd authapi && python -m pytest -q -p no:cacheprovider`. Show the
   real result. If a test fails, fix the code and run again.
6. Write `requirements.txt` (fastapi, uvicorn, pyjwt) and a `README.md` with the run command:
   `pip install -r requirements.txt` then `uvicorn app.main:app --reload`, and the docs URL `/docs`.
7. Offer the whole project as one download: `python -m zipfile -c authapi.zip authapi/`.
8. Tell the user what was tested (the API through TestClient) and what was not (a real running server, real deployment).

## Rules
- Secrets (signing key) come from an environment variable (`APP_SECRET`); the random fallback below is only for tests.
- Passwords: salted scrypt + `hmac.compare_digest` (see the `python-code` skill). Never log passwords or tokens.
- Data that belongs to a user: EVERY query on it filters by the current user's id in the SQL (`WHERE id = ? AND owner_id = ?`),
  never fetch by id alone. Another user's item answers 404 (not 403, so its existence is not revealed). Never take the owner id
  from the request body; take it from the logged-in user.
- Use `?` placeholders for sqlite, or sqlalchemy; never build SQL from user input with f-strings.
- Keep one responsibility per file; do not put everything in `main.py` once the project has more than three endpoints.

## Example: a complete, tested auth API (this exact project was run and passes)
```python
# app/db.py
import sqlite3


def connect(path: str = "app.db") -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                 "username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL)")
    conn.commit()
    return conn
```

```python
# app/security.py
import hashlib
import hmac
import os
import secrets
import time

import jwt

SECRET = os.environ.get("APP_SECRET") or secrets.token_hex(32)   # set APP_SECRET in real use; the random fallback only lives for one run
TOKEN_SECONDS = 3600


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return salt.hex() + "$" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    salt_hex, digest_hex = stored.split("$")
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest.hex(), digest_hex)


def make_token(username: str) -> str:
    return jwt.encode({"sub": username, "exp": int(time.time()) + TOKEN_SECONDS}, SECRET, algorithm="HS256")


def read_token(token: str) -> str | None:
    try:
        return jwt.decode(token, SECRET, algorithms=["HS256"])["sub"]
    except jwt.PyJWTError:
        return None
```

```python
# app/main.py
import sqlite3

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from app import db, security

app = FastAPI(title="Auth demo")
conn = db.connect()


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=40)
    password: str = Field(min_length=8, max_length=200)


def current_user(authorization: str = Header(default="")) -> str:
    username = security.read_token(authorization.removeprefix("Bearer ").strip())
    if not username:
        raise HTTPException(status_code=401, detail="Invalid or missing token")
    return username


@app.post("/register", status_code=201)
def register(data: Credentials):
    try:
        conn.execute("INSERT INTO users (username, password_hash) VALUES (?, ?)",
                     (data.username, security.hash_password(data.password)))
        conn.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Username already taken")
    return {"username": data.username}


@app.post("/login")
def login(data: Credentials):
    row = conn.execute("SELECT password_hash FROM users WHERE username = ?", (data.username,)).fetchone()
    if not row or not security.verify_password(data.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Wrong username or password")   # same message for both cases
    return {"access_token": security.make_token(data.username), "token_type": "bearer"}


@app.get("/me")
def me(username: str = Depends(current_user)):
    return {"username": username}
```

```python
# tests/test_auth.py
import os
import tempfile

os.chdir(tempfile.mkdtemp())          # each test run gets its own empty database file

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_register_login_me():
    assert client.post("/register", json={"username": "rahul", "password": "secret1234"}).status_code == 201
    token = client.post("/login", json={"username": "rahul", "password": "secret1234"}).json()["access_token"]
    assert client.get("/me", headers={"Authorization": f"Bearer {token}"}).json() == {"username": "rahul"}


def test_duplicate_and_wrong_password_and_no_token():
    client.post("/register", json={"username": "priya", "password": "secret1234"})
    assert client.post("/register", json={"username": "priya", "password": "secret1234"}).status_code == 409
    assert client.post("/login", json={"username": "priya", "password": "wrong-pass"}).status_code == 401
    assert client.get("/me").status_code == 401
```

`app/__init__.py` is an empty file. Run: `python -m pytest -q -p no:cacheprovider` (expected: `2 passed`).
