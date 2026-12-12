"""Desk UI. Demo mode is the only mode this server will run."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from workshop.brief import clean_brief
from workshop.config import DEFAULT_BRIEF, MARGIN_FLOOR, POLICY, runs_root
from workshop.orchestrator import execute

WEB_ROOT = Path(__file__).resolve().parent / "web"
MAX_BODY = 4_096
MAX_RUNS = 8
_ASSETS = {"styles.css": "text/css; charset=utf-8", "app.js": "text/javascript; charset=utf-8"}
_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}

_lock = threading.Lock()
_runs: list[dict] = []
_hits: list[float] = []
_inflight = 0

MANDATES = {
    "chief": "Plans the work, settles price against margin, and signs the launch.",
    "demand": "Turns the brief into an audience, a price cap, and a demand score.",
    "sourcing": "Pulls products through the catalog adapter.",
    "pricing": "Quotes competitor prices. It does not set the final price.",
    "builder": "Writes the static storefront, including the cart.",
    "ops": "Writes the launch checklist and a sample order.",
    "model-gateway": "The only process allowed to call the model.",
}


class DeskBusy(RuntimeError):
    pass


def reset_desk() -> None:
    global _inflight
    with _lock:
        _runs.clear()
        _hits.clear()
        _inflight = 0


def _policy_payload() -> dict:
    return {
        "default_brief": DEFAULT_BRIEF,
        "margin_floor": MARGIN_FLOOR,
        "live_enabled": False,
        "mode": "demo",
        "agents": [
            {"agent": agent, "secrets": list(names), "mandate": MANDATES.get(agent, "")}
            for agent, names in POLICY.items()
        ],
    }


def _limited() -> bool:
    now = time.monotonic()
    with _lock:
        _hits[:] = [stamp for stamp in _hits if now - stamp < 60]
        if len(_hits) >= 8:
            return True
        _hits.append(now)
    return False


def _remember(run: dict) -> None:
    with _lock:
        _runs.append(run)
        overflow = _runs[:-MAX_RUNS] if len(_runs) > MAX_RUNS else []
        if len(_runs) > MAX_RUNS:
            del _runs[:-MAX_RUNS]
    for old in overflow:
        folder = old.get("store_dir")
        if not folder:
            continue
        parent = Path(folder).resolve().parent
        root = runs_root().resolve()
        try:
            parent.relative_to(root)
        except ValueError:
            continue
        if parent != root and parent.is_dir():
            shutil.rmtree(parent, ignore_errors=True)


def start_run(brief: str) -> dict:
    global _inflight
    text = clean_brief(brief)
    with _lock:
        if _inflight >= 2:
            raise DeskBusy("The desk is already running two briefs.")
        _inflight += 1
    run_id = uuid.uuid4().hex
    run: dict = {"id": run_id, "brief": text, "mode": "demo", "status": "running", "events": [], "error": None}

    def on_event(event: dict) -> None:
        with _lock:
            run["events"].append(event)

    def job() -> None:
        global _inflight
        try:
            result = execute(
                text,
                "demo",
                on_event=on_event,
                catalog_source=os.environ.get("CATALOG_SOURCE") or None,
                run_id=run_id,
            )
            with _lock:
                events = list(run["events"])
                run.clear()
                run.update(result)
                # Keep any event the callback already showed, then prefer the finished list.
                if result.get("events"):
                    run["events"] = result["events"]
                elif events:
                    run["events"] = events
        except Exception as exc:
            with _lock:
                run["status"] = "error"
                run["error"] = type(exc).__name__
                run["events"].append(
                    {
                        "agent": "chief",
                        "message": "The desk stopped before a report was written.",
                        "secrets": [],
                    }
                )
        finally:
            with _lock:
                _inflight -= 1

    _remember(run)
    threading.Thread(target=job, daemon=True).start()
    return run


def _client_view(run: dict) -> dict:
    view = {key: value for key, value in run.items() if key != "store_dir"}
    events = view.get("events")
    if isinstance(events, list):
        view["events"] = list(events)
    return view


def resolve_inside(root: Path, relative: str) -> Path | None:
    if not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return None
    cleaned = unquote(relative).lstrip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        return None
    base = root.resolve()
    target = (base / cleaned).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target


def warmup() -> None:
    try:
        result = execute(DEFAULT_BRIEF, "demo", catalog_source=os.environ.get("CATALOG_SOURCE") or None)
    except Exception as exc:
        print(f"Warmup did not finish ({type(exc).__name__}). Submit a brief to run the desk.", flush=True)
        return
    _remember(result)


def make_server(host: str = "127.0.0.1", port: int = 8765, warmup_demo: bool = False) -> ThreadingHTTPServer:
    if warmup_demo:
        print("Warming up the demo desk…", flush=True)
        warmup()
    return ThreadingHTTPServer((host, port), DeskHandler)


class DeskHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            self._file(WEB_ROOT / "index.html", "text/html; charset=utf-8")
            return
        if path.startswith("/assets/"):
            name = path[len("/assets/") :]
            if name not in _ASSETS:
                self._json(404, {"error": "Not found"})
                return
            self._file(WEB_ROOT / name, _ASSETS[name])
            return
        if path == "/api/policy":
            self._json(200, _policy_payload())
            return
        if path == "/api/runs/latest":
            with _lock:
                view = _client_view(_runs[-1]) if _runs else None
            if view is None:
                self._json(404, {"error": "No runs yet"})
                return
            self._json(200, view)
            return
        if path.startswith("/api/runs/"):
            run_id = path[len("/api/runs/") :]
            if len(run_id) != 32 or any(ch not in "0123456789abcdef" for ch in run_id):
                self._json(404, {"error": "Not found"})
                return
            with _lock:
                found = next((item for item in reversed(_runs) if item.get("id") == run_id), None)
                view = _client_view(found) if found else None
            if view is None:
                self._json(404, {"error": "Not found"})
                return
            self._json(200, view)
            return
        if path.startswith("/runs/"):
            self._store(path)
            return
        if path == "/snapshot.json":
            snapshot = WEB_ROOT / "snapshot.json"
            if snapshot.is_file():
                self._file(snapshot, "application/json; charset=utf-8")
                return
        self._json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path != "/api/runs":
            self._json(404, {"error": "Not found"})
            return
        if _limited():
            self._json(429, {"error": "Too many runs. Wait a minute and try again."})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._json(400, {"error": "Brief payload must be JSON."})
            return
        if length <= 0 or length > MAX_BODY:
            self._json(400, {"error": "Brief payload is empty or too large."})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(400, {"error": "Brief payload must be JSON."})
            return
        if not isinstance(payload, dict):
            self._json(400, {"error": "Brief payload must be a JSON object."})
            return
        try:
            brief = clean_brief(str(payload.get("brief") or ""))
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        try:
            run = start_run(brief)
        except DeskBusy as exc:
            self._json(429, {"error": str(exc)})
            return
        self._json(202, {"id": run["id"], "status": "running", "brief": brief, "mode": "demo"})

    def _store(self, path: str) -> None:
        parts = path.split("/")
        # /runs/<id>/store/<rest>
        if len(parts) < 5 or parts[1] != "runs" or parts[3] != "store":
            self._json(404, {"error": "Not found"})
            return
        run_id = parts[2]
        if len(run_id) != 32 or any(ch not in "0123456789abcdef" for ch in run_id):
            self._json(404, {"error": "Not found"})
            return
        relative = "/".join(parts[4:])
        root = (runs_root() / run_id / "store").resolve()
        target = resolve_inside(root, relative)
        if target is None or not target.is_file():
            self._json(404, {"error": "Not found"})
            return
        content_type = _TYPES.get(target.suffix.lower(), "application/octet-stream")
        self._file(target, content_type)

    def _file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._json(404, {"error": "Not found"})
            return
        data = path.read_bytes()
        self._bytes(200, data, content_type)

    def _json(self, status: int, payload: dict) -> None:
        self._bytes(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

    def _bytes(self, status: int, data: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8765"))
    server = make_server(host, port, warmup_demo=True)
    bound = server.server_address[1]
    print(f"Store Chief desk at http://127.0.0.1:{bound}", flush=True)
    server.serve_forever()
