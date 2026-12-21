"""Railway Infrastructure as Code stays consistent with the staging stack.

.railway/railway.ts declares the hosted staging project: managed PostgreSQL,
the web service, the alert worker, and the scheduled market collector. These
checks keep it aligned with docker-compose.staging.yml and the Dockerfiles.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from pathlib import Path

import pytest
import yaml

from markethelm.storage import database

REPO_ROOT = Path(__file__).resolve().parents[2]
RAILWAY_CONFIG = REPO_ROOT / ".railway" / "railway.ts"
COMPOSE = REPO_ROOT / "docker-compose.staging.yml"
DOCKERFILE_WEB = REPO_ROOT / "Dockerfile.web"


def _config() -> str:
    return RAILWAY_CONFIG.read_text(encoding="utf-8")


def _compose_services() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]


def _service_block(name: str) -> str:
    """Return the object literal passed to service("<name>", {...})."""
    match = re.search(
        r'service\(\s*"' + re.escape(name) + r'"\s*,\s*\{(.*?)\n  \}\)',
        _config(),
        re.DOTALL,
    )
    assert match is not None, f"railway.ts has no service named {name!r}"
    return match.group(1)


def _string_field(block: str, field: str) -> str | None:
    match = re.search(rf'\b{field}:\s*"([^"]*)"', block)
    return match.group(1) if match else None


def _start_argv(block: str) -> list[str] | None:
    match = re.search(r'\bstart:\s*shellStart\("([^"]*)"\)', block)
    if match is None:
        return None
    return shlex.split(match.group(1))


def _dockerfile_cmd() -> list[str]:
    lines = [
        line
        for line in DOCKERFILE_WEB.read_text(encoding="utf-8").splitlines()
        if line.startswith("CMD ")
    ]
    assert len(lines) == 1, "Dockerfile.web must have exactly one CMD"
    prefix_length = len("CMD ")
    return json.loads(lines[0][prefix_length:])


def test_railway_config_declares_database_and_three_services() -> None:
    config = _config()
    assert 'from "railway/iac"' in config
    assert "export default defineRailway(" in config
    assert 'postgres("Postgres")' in config
    names = set(re.findall(r'service\(\s*"([^"]+)"', config))
    assert names == {"web", "alert-worker", "market-collector"}
    # Variables are managed in the Railway dashboard, so apply never deletes secrets.
    assert re.search(r"variables:\s*\{\s*managed:\s*false\s*\}", config)
    for legacy in ("railway.json", "railway.toml"):
        assert not (REPO_ROOT / legacy).exists(), f"{legacy} is deprecated Config as Code"


def test_every_dockerfile_path_exists_and_matches_staging_compose() -> None:
    config = _config()
    paths = re.findall(r'dockerfilePath:\s*"([^"]+)"', config)
    assert paths, "railway.ts must set dockerfilePath"
    for path in paths:
        assert (REPO_ROOT / path).is_file(), f"{path} does not exist"
    assert re.search(r'builder:\s*"DOCKERFILE"', config)
    compose_dockerfiles = {
        service["build"]["dockerfile"]
        for service in _compose_services().values()
        if "build" in service
    }
    assert set(paths) == compose_dockerfiles


def test_web_service_uses_image_command_and_readiness_healthcheck() -> None:
    web = _service_block("web")
    # No start command: the image CMD runs and honours $PORT.
    assert "start:" not in web
    assert _string_field(web, "healthcheck") == "/health/ready"
    assert "markethelm.dashboard.main:app" in " ".join(_dockerfile_cmd())
    main = (REPO_ROOT / "markethelm" / "dashboard" / "main.py").read_text(encoding="utf-8")
    assert '@app.get("/health/ready")' in main
    compose_api = _compose_services()["api"]
    assert "/health/ready" in " ".join(compose_api["healthcheck"]["test"])
    # No pre-deploy migration: the app applies migrations on startup.
    assert "preDeploy" not in _config()


def test_worker_start_matches_staging_compose_command() -> None:
    worker = _service_block("alert-worker")
    assert _start_argv(worker) == _compose_services()["worker"]["command"]
    assert "healthcheck" not in worker
    assert _string_field(worker, "restartPolicyType") == "ALWAYS"


def test_collector_runs_one_shot_on_a_valid_cron_schedule() -> None:
    collector = _service_block("market-collector")
    loop_command = _compose_services()["market-collector"]["command"]
    assert loop_command[-1] == "--loop"
    # Railway cron services must exit, so drop --loop from the compose command.
    assert _start_argv(collector) == loop_command[:-1]
    schedule = _string_field(collector, "cronSchedule")
    assert schedule is not None
    fields = schedule.split()
    assert len(fields) == 5
    step = re.fullmatch(r"\*/(\d+)", fields[0])
    assert step is not None and int(step.group(1)) >= 5, "Railway cron runs at most every 5 minutes"
    assert _string_field(collector, "restartPolicyType") == "NEVER"


def test_start_commands_are_wrapped_in_a_shell() -> None:
    tick = chr(96)
    expected = (
        "const shellStart = (command: string) => "
        + tick
        + '/bin/sh -c "exec '
        + chr(36)
        + '{command}"'
        + tick
        + ";"
    )
    assert expected in _config()


def test_dockerfile_web_listens_on_port_env_with_8000_default() -> None:
    cmd = _dockerfile_cmd()
    assert cmd[:2] == ["sh", "-c"]
    assert cmd[2].startswith("exec uvicorn ")
    assert "--port " + chr(36) + "{PORT:-8000}" in cmd[2]
    assert "--proxy-headers" in cmd[2]


@pytest.mark.parametrize(("port", "expected"), [(None, "8000"), ("9123", "9123")])
def test_dockerfile_web_port_expansion(port: str | None, expected: str) -> None:
    script = _dockerfile_cmd()[2]
    env = {key: value for key, value in os.environ.items() if key != "PORT"}
    if port is not None:
        env["PORT"] = port
    probe = script.replace("exec uvicorn", "printf '%s\\n'", 1)
    result = subprocess.run(
        ["sh", "-c", probe], env=env, capture_output=True, text=True, check=True
    )
    args = result.stdout.split()
    assert args[args.index("--port") + 1] == expected


def test_database_url_accepts_postgres_and_postgresql_schemes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for scheme in ("postgres", "postgresql"):
        monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"{scheme}://u:p@localhost:5432/markethelm")
        assert database.database_backend() == "postgresql"
