"""Least-privilege broker.

The parent process may be started under `op run --environment <id>`, which
injects every environment variable into the parent. Specialist agents do not
inherit that environment. Each one is a subprocess whose environment is a
clean baseline plus the names in its policy row.

Values stay in memory. This module never logs them and never writes them to disk.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field

from workshop.config import ALL_SECRET_NAMES, POLICY, SAFE_ENV_KEYS, project_root

_ENV_ID = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")
_SENTINEL_PREFIX = "wksec_"

# Prints a JSON object of the requested names. Invoked only by the broker, never by a request.
_OP_EXPORT = (
    "import json, os, sys\n"
    "found = {}\n"
    "for name in sys.argv[1:]:\n"
    "    value = os.environ.get(name)\n"
    "    if value:\n"
    "        found[name] = value\n"
    "json.dump(found, sys.stdout)\n"
)


class SecretError(RuntimeError):
    pass


@dataclass
class Vault:
    values: dict[str, str]
    source: str
    notes: list[str] = field(default_factory=list)

    def granted_names(self, agent: str) -> list[str]:
        return [name for name in POLICY[agent] if self.values.get(name)]


def new_sentinel() -> str:
    import secrets as _secrets

    return _SENTINEL_PREFIX + _secrets.token_urlsafe(24)


def baseline_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for key in SAFE_ENV_KEYS:
        value = os.environ.get(key)
        if value:
            env[key] = value
    root = str(project_root())
    previous = os.environ.get("PYTHONPATH", "")
    env["PYTHONPATH"] = root if not previous else root + os.pathsep + previous
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def child_env(agent: str, vault: Vault, extra: dict[str, str]) -> dict[str, str]:
    if agent not in POLICY:
        raise SecretError(f"Unknown agent {agent}")
    env = baseline_env()
    for key, value in extra.items():
        if key in ALL_SECRET_NAMES or key.startswith("OP_") or key.startswith("WORKSHOP_SECRET"):
            raise SecretError(f"Refusing to pass {key} as plain configuration")
        if not isinstance(value, str):
            raise SecretError(f"Configuration {key} must be a string")
        env[key] = value
    for name in POLICY[agent]:
        value = vault.values.get(name)
        if value:
            env[name] = value
    return env


def validate_environment_id(env_id: str) -> str:
    if not _ENV_ID.fullmatch(env_id or ""):
        raise ValueError("OP_ENVIRONMENT_ID is not a valid environment id")
    return env_id


def fetch_op_secrets(env_id: str, names: list[str]) -> dict[str, str]:
    """Load the named variables through `op run --environment`. Stdout is parsed, never logged."""
    checked = validate_environment_id(env_id)
    allowed = [name for name in names if name in ALL_SECRET_NAMES]
    if not allowed:
        return {}
    env = baseline_env()
    token = os.environ.get("OP_SERVICE_ACCOUNT_TOKEN")
    if token:
        env["OP_SERVICE_ACCOUNT_TOKEN"] = token
    try:
        completed = subprocess.run(
            ["op", "run", "--environment", checked, "--", sys.executable, "-c", _OP_EXPORT, *allowed],
            capture_output=True,
            text=True,
            timeout=25,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SecretError(f"op run could not start ({type(exc).__name__})") from None
    if completed.returncode != 0:
        raise SecretError(f"op run exited {completed.returncode}")
    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise SecretError("op run returned unreadable output") from None
    if not isinstance(payload, dict):
        raise SecretError("op run returned unreadable output")
    return {name: value for name, value in payload.items() if name in allowed and isinstance(value, str) and value}


def fetch_sdk_secrets(names: list[str]) -> dict[str, str]:
    """Optional 1Password SDK path. References come from OP_REF_<NAME>=op://..."""
    token = os.environ.get("OP_SERVICE_ACCOUNT_TOKEN")
    if not token:
        return {}
    refs: dict[str, str] = {}
    for name in names:
        if name not in ALL_SECRET_NAMES:
            continue
        ref = os.environ.get(f"OP_REF_{name}", "")
        if ref.startswith("op://") and " " not in ref:
            refs[name] = ref
    if not refs:
        return {}
    try:
        import asyncio

        try:
            from onepassword.client import Client
        except ImportError:
            from onepassword import Client  # type: ignore
    except ImportError:
        return {}

    async def _resolve() -> dict[str, str]:
        client = await Client.authenticate(
            auth=token,
            integration_name="Store Chief",
            integration_version="0.1.0",
        )
        found: dict[str, str] = {}
        for name, ref in refs.items():
            value = await client.secrets.resolve(ref)
            if isinstance(value, str) and value:
                found[name] = value
        return found

    try:
        return asyncio.run(_resolve())
    except Exception as exc:
        raise SecretError(f"1Password SDK load failed ({type(exc).__name__})") from None


def load_vault(mode: str) -> Vault:
    if mode != "live":
        granted = [name for names in POLICY.values() for name in names]
        # One sentinel per name. Agents receive only their row; the leak scan sees every sentinel.
        unique = list(dict.fromkeys(granted))
        return Vault({name: new_sentinel() for name in unique}, "demo-sentinels", ["Demo mode minted in-memory sentinels. No 1Password call was made."])

    values: dict[str, str] = {}
    notes: list[str] = []
    for name in ALL_SECRET_NAMES:
        current = os.environ.get(name)
        if current:
            values[name] = current
    missing = [name for name in dict.fromkeys(name for names in POLICY.values() for name in names) if name not in values]
    source = "process-environment"
    env_id = os.environ.get("OP_ENVIRONMENT_ID", "").strip()
    if missing and env_id:
        try:
            fetched = fetch_op_secrets(env_id, missing)
        except (SecretError, ValueError) as exc:
            notes.append(str(exc))
            fetched = {}
        if fetched:
            values.update(fetched)
            source = "1password-environment"
            notes.append("Loaded missing names with op run. Values were not logged.")
        still = [name for name in missing if name not in values]
        if still:
            try:
                sdk_values = fetch_sdk_secrets(still)
            except SecretError as exc:
                notes.append(str(exc))
                sdk_values = {}
            if sdk_values:
                values.update(sdk_values)
                source = "1password-sdk"
                notes.append("Loaded missing names with the 1Password SDK. Values were not logged.")
    if not values.get("XAI_API_KEY"):
        raise SecretError(
            "XAI_API_KEY is not available. Provision it with op run --environment, or run in demo mode."
        )
    return Vault(values, source, notes)
