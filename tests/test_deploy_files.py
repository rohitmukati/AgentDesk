"""Static checks of the deployment files: they cannot rot unnoticed (a bug where the Dockerfile forgot skills/ is exactly what this guards).

No Docker, no network. The CI `docker` job is what really builds the image; these tests make sure the files say what the docs promise.
"""
import json
import re
from pathlib import Path

import pytest

from app.core import config

ROOT = Path(__file__).resolve().parent.parent


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


# ── Dockerfile ───────────────────────────────────────────────────────────────────────────────────────────────
def test_dockerfile_copies_app_and_skills():
    text = read("Dockerfile")
    assert re.search(r"^COPY app \./app$", text, re.M)
    assert re.search(r"^COPY skills \./skills$", text, re.M)       # without it read_skill finds nothing inside the container


def test_dockerfile_listens_on_the_platform_port():
    text = read("Dockerfile")
    assert "PORT=8000" in text and "${PORT:-8000}" in text
    cmd = [line for line in text.splitlines() if line.startswith("CMD")][0]
    assert '"sh", "-c"' in cmd and "exec uvicorn app.main:app" in cmd and "--host 0.0.0.0" in cmd   # a shell, so $PORT expands
    assert '"--port", "8000"' not in text


def test_dockerfile_healthcheck_follows_the_port_and_needs_no_secrets():
    health = read("Dockerfile").split("HEALTHCHECK", 1)[1].split("\nCMD", 1)[0] if "\nCMD" in read("Dockerfile").split("HEALTHCHECK", 1)[1] else ""
    assert "PORT" in health and "/health'" in health and "/health/ready" not in health


def test_dockerfile_runs_unprivileged_and_bakes_no_secrets():
    text = read("Dockerfile")
    assert re.search(r"^USER agent$", text, re.M) and "--uid 10001" in text
    for line in text.splitlines():
        if line.startswith(("ENV", "ARG")) or line.strip().startswith(("PORT=", "PYTHON", "PIP_")):
            assert not re.search(r"(?i)(key|secret|token|password)", line), line


def test_dockerignore_keeps_what_the_image_needs():
    patterns = [line.strip().rstrip("/") for line in read(".dockerignore").splitlines() if line.strip() and not line.startswith("#")]
    for needed in ("skills", "app", "requirements.txt"):
        assert needed not in patterns, needed
    for secret in (".env", ".venv", "data"):
        assert secret in patterns, secret                          # never into the image


def test_every_skill_is_a_folder_with_a_skill_file():
    folders = [p for p in (ROOT / "skills").iterdir() if p.is_dir()]
    assert folders and all((p / "SKILL.md").is_file() for p in folders)


# ── CI ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_ci_keeps_its_jobs_and_has_a_docker_job():
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load(read(".github/workflows/ci.yml"))["jobs"]
    assert {"test", "test-latest", "docker"} <= set(jobs)
    assert any("pytest" in str(step.get("run", "")) for step in jobs["test"]["steps"])
    docker = jobs["docker"]
    assert docker["needs"] == "test"
    steps = " ".join(str(step.get("run", "")) for step in docker["steps"])
    assert "docker build" in steps and "/srv/app/skills" in steps and "/health" in steps and "PORT=" in steps


# ── Railway ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_railway_json_builds_the_dockerfile_and_checks_readiness():
    data = json.loads(read("railway.json"))
    assert data["build"]["builder"] == "DOCKERFILE" and data["build"]["dockerfilePath"] == "Dockerfile"
    assert data["deploy"]["healthcheckPath"] == "/health/ready"
    assert 'router.get("/health/ready"' in read("app/api/routes.py")                # the route it points at exists


# ── docs say what the code does ─────────────────────────────────────────────────────────────────────────────────
def _documented_variables() -> list[str]:
    names: list[str] = []
    for line in read("docs/deploy.md").splitlines():
        if line.startswith("| `"):
            names += re.findall(r"`([A-Z][A-Z0-9_]{2,})`", line.split("|")[1])
    return names


def test_documented_variables_exist_in_the_code():
    code = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "app").rglob("*.py"))
    names = _documented_variables()
    assert len(names) >= 12
    for name in names:
        assert name == "FORWARDED_ALLOW_IPS" or f'"{name}"' in code, name          # FORWARDED_ALLOW_IPS belongs to uvicorn


def test_the_documented_production_settings_pass_startup_validation(monkeypatch):
    for name in ("WEB_CONCURRENCY", "REDIS_URL", "HOST_ACCESS_ENABLED", "MCP_ALLOW_PRIVATE_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 48)
    monkeypatch.setenv("API_KEY_ENCRYPTION_KEY", "a-fernet-key-placeholder")
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("CORS_ORIGINS", "https://agent.example.com")
    monkeypatch.setenv("SANDBOX_ENABLED", "false")
    config.validate_runtime_config()                                              # must not raise
    monkeypatch.setenv("HOST_ACCESS_ENABLED", "true")
    with pytest.raises(config.ConfigError, match="HOST_ACCESS_ENABLED"):
        config.validate_runtime_config()
    monkeypatch.delenv("HOST_ACCESS_ENABLED")
    monkeypatch.setenv("JWT_SECRET_KEY", "short")
    with pytest.raises(config.ConfigError, match="JWT_SECRET_KEY"):
        config.validate_runtime_config()


def test_deploy_guide_covers_the_essentials():
    text = read("docs/deploy.md")
    for needle in ("git status", "git push -u origin main", "/health/ready", "private", "SANDBOX_ENABLED", "HOST_ACCESS_ENABLED",
                   "API_KEY_ENCRYPTION_KEY", "REDIS_URL", "ephemeral"):
        assert needle in text, needle


def test_readme_links_to_the_guides():
    text = read("README.md")
    assert "docs/deploy.md" in text and "docs/host-access.md" in text
    assert (ROOT / "docs" / "deploy.md").is_file() and (ROOT / "docs" / "host-access.md").is_file()
