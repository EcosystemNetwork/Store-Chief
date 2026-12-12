"""Subprocess entry point. Stdout is one JSON object. Secret values are never printed."""

from __future__ import annotations

import json
import os
import sys

from workshop.agents import HANDLERS
from workshop.config import ALL_SECRET_NAMES


def main() -> int:
    raw = sys.stdin.read(1_000_000)
    seen = sorted(name for name in ALL_SECRET_NAMES if os.environ.get(name))
    try:
        request = json.loads(raw or "{}")
        agent = str(request.get("agent") or "")
        handler = HANDLERS.get(agent)
        if handler is None:
            raise RuntimeError("Unknown agent")
        result, log = handler(request)
        payload = {"ok": True, "secrets_seen": seen, "log": str(log)[:500], "result": result}
    except Exception as exc:
        payload = {
            "ok": False,
            "secrets_seen": seen,
            "log": "",
            "error": f"{type(exc).__name__}: {exc}"[:300],
        }
    json.dump(payload, sys.stdout)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
