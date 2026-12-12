"""Check the Cursor viewer on desk routes. The token is never logged or returned.

Locally, with no app id, the identity helper simulates a viewer so the desk
still opens. On the published app only a signed viewer header counts.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = Path(__file__).resolve().parent / "check_viewer.mjs"
_dev_open: bool | None = None


def _local_dev() -> bool:
    return not os.environ.get("CURSOR_APP_ID") and not os.environ.get("VERCEL")


def viewer_verified(headers) -> bool:
    """True when the helper accepts this request. Header values are not logged."""
    global _dev_open
    presented = {}
    for name in ("x-cursor-identity-v2", "x-cursor-identity"):
        value = headers.get(name) if headers is not None else None
        if isinstance(value, str) and value:
            presented[name] = value
    if not presented:
        cookie = _cookie_token(headers)
        if cookie:
            presented["x-cursor-identity-v2"] = cookie
    if _local_dev() and not presented and _dev_open is True:
        return True
    try:
        completed = subprocess.run(
            ["node", str(_SCRIPT)],
            input=json.dumps(presented),
            capture_output=True,
            text=True,
            timeout=8,
            cwd=str(_ROOT),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if completed.returncode != 0:
        return False
    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError:
        return False
    ok = payload.get("verified") is True
    if _local_dev() and not presented and ok:
        _dev_open = True
    return ok


def _cookie_token(headers) -> str:
    """A Cursor identity cookie, if the host sent the viewer that way."""
    raw = headers.get("Cookie") if headers is not None else ""
    if not isinstance(raw, str) or not raw:
        return ""
    for part in raw.split(";"):
        name, _, value = part.strip().partition("=")
        if not value or value.count(".") != 2 or len(value) < 40:
            continue
        if "identity" in name.lower() or "cursor" in name.lower():
            return value.strip()
    return ""


def reset_for_tests() -> None:
    global _dev_open
    _dev_open = None
