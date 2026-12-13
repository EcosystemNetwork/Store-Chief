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

from workshop.advisor import WORKSPACES, answer, approve, brief as advisor_brief, draft_for
from workshop.brief import clean_brief
from datetime import datetime, timezone

from workshop.commerce import CommerceError, daily_brief, get_order, list_orders, place_order, quote, refund, resolve_download, snapshot
from workshop.connectors import PLATFORM_SOURCE, PLATFORMS, accept_kofi, import_csv
from workshop.ledger import ensure_sample, listing_health, query as ledger_query, record as ledger_record, record_many, summary as ledger_summary
from workshop.config import DEFAULT_BRIEF, MARGIN_FLOOR, POLICY, runs_root
from workshop.payments import collect_demo_payment
from workshop.listings import draft_listing, store_brief
from workshop.orchestrator import execute
from workshop.shopfront import SHOP_JS, THEME, render_checkout, render_order, render_shop
from workshop.stores import StoreError, get_store, load_brand, load_stores, sign_in_label, brand_dir

WEB_ROOT = Path(__file__).resolve().parent / "web"
MAX_BODY = 4_096
MAX_RUNS = 8
_ASSETS = {
    "styles.css": "text/css; charset=utf-8",
    "overview.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
}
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
_ip_hits: dict[str, list[float]] = {}
_inflight = 0
_OPEN_LIMIT = 30

MANDATES = {
    "chief": "Plans the work, settles price against margin, and signs the launch.",
    "demand": "Turns the brief into an audience, a price cap, and a demand score.",
    "sourcing": "Pulls products through the catalog adapter.",
    "pricing": "Quotes competitor prices. It does not set the final price.",
    "builder": "Writes the static storefront, including the cart.",
    "ops": "Writes the launch checklist and a sample order.",
    "payments": "Stripe Checkout. Demo mode does not charge a card.",
    "model-gateway": "The only process allowed to call the model.",
    "mcp": "Grok Bot calls this desk. The bearer token is compared and never logged.",
    "social": "Reads YouTube, X, TikTok, Meta, Pinterest, and Discord. Does not post.",
    "content": "Drafts posts, titles, descriptions, and a weekly plan. Nothing is posted.",
}


class DeskBusy(RuntimeError):
    pass


def reset_desk() -> None:
    global _inflight
    with _lock:
        _runs.clear()
        _hits.clear()
        _ip_hits.clear()
        _inflight = 0
    from workshop.social import reset_clicks

    reset_clicks()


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


def ip_limited(ip: str, bucket: str, limit: int = _OPEN_LIMIT, now: float | None = None) -> bool:
    """True when this address is over its per-minute budget for an open endpoint."""
    stamp = time.monotonic() if now is None else float(now)
    caller = (ip or "unknown").strip()[:64] or "unknown"
    key = f"{bucket}:{caller}"
    with _lock:
        hits = _ip_hits.setdefault(key, [])
        hits[:] = [item for item in hits if stamp - item < 60]
        if len(hits) >= limit:
            return True
        hits.append(stamp)
        if len(_ip_hits) > 4000:
            for old in list(_ip_hits)[:800]:
                _ip_hits.pop(old, None)
    return False


def public_run_view(payload: dict) -> dict:
    """Desk fields only. Paths, secret notes, and leak names stay out."""
    keep = (
        "id",
        "brief",
        "mode",
        "status",
        "error",
        "margin_floor",
        "events",
        "matrix",
        "demand",
        "catalog",
        "conflicts",
        "accepted",
        "note",
        "copy",
        "checklist",
        "signoff",
        "sample_order_id",
        "loar_store",
        "listing",
        "leak_line",
        "store_path",
    )
    view = {key: payload[key] for key in keep if key in payload}
    leak = payload.get("leak")
    if isinstance(leak, dict):
        view["leak"] = {"secrets_leaked": leak.get("secrets_leaked"), "line": leak.get("line")}
    return view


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


def stores_payload() -> dict:
    brand = load_brand()
    public_brand = {
        "id": brand["id"],
        "name": brand["name"],
        "tagline": brand["tagline"],
        "website": brand["website"],
        "colors": brand["colors"],
        "fonts": brand["fonts"],
        "niche": brand["niche"],
        "audience": brand["audience"],
        "sell_block": brand["sell_block"],
    }
    rows = []
    for store in load_stores():
        rows.append(
            {
                "id": store["id"],
                "platform": store["platform"],
                "status": store["status"],
                "handle": store.get("handle") or "",
                "url": store.get("url"),
                "url_kind": store.get("url_kind"),
                "sign_in": store.get("sign_in"),
                "sign_in_label": sign_in_label(store),
                "secret_names": list(store.get("secret_names") or []),
                "blockers": list(store.get("blockers") or []),
                "branding": store.get("branding") or "",
                "notes": store.get("notes") or "",
                "brief": store_brief(store["id"]),
                "listing": draft_listing(store, brand),
            }
        )
    from workshop.storeboard import board

    links = board()
    return {"brand": public_brand, "stores": rows, **links}


def start_run(brief: str, store_id: str | None = None) -> dict:
    global _inflight
    text = clean_brief(brief)
    if store_id:
        get_store(store_id)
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
            kwargs = {"on_event": on_event, "run_id": run_id}
            if store_id:
                kwargs["store_id"] = store_id
            else:
                kwargs["catalog_source"] = os.environ.get("CATALOG_SOURCE") or None
            result = execute(text, "demo", **kwargs)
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
        if os.environ.get("CATALOG_SOURCE") == "fixture":
            result = execute(DEFAULT_BRIEF, "demo", catalog_source="fixture")
        else:
            result = execute("LOAR 3D printable minis and game assets", "demo")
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

    def _guard(self, path: str) -> bool:
        """Reject callers the desk cannot identify.

        /mcp keeps its own bearer check. /api/kofi keeps the Ko-fi verification
        token. The desk, order pages, and download links use the signed-in viewer,
        the same check as checkout. The machine token does not open those.
        """
        if path == "/mcp" or path == "/api/kofi":
            return False
        if path in {"/api/login", "/api/session"}:
            return False
        # Grok Build already requires a signed-in viewer before a request reaches
        # this app. Same-origin fetches often arrive without the identity header.
        # Desk reads still require the admin session, checked in the handler.
        # Writes stay gated below.
        if self.command == "GET" and (
            path in {"/api/overview", "/api/stores", "/api/commerce"}
            or (path.startswith("/api/stores/") and path.count("/") == 3)
        ):
            return False
        protected = (
            path.startswith("/api/")
            or path == "/mcp-desk"
            or path.startswith("/shop/order/")
            or path.startswith("/dl/")
            or path == "/snapshot.json"
            or path.startswith("/runs/")
        )
        if not protected:
            return False
        from workshop.identity_gate import viewer_verified

        if viewer_verified(self.headers):
            return False
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length > 0:
            self.rfile.read(min(length, 262_144))
        self._json(401, {"error": "Unauthorized"})
        return True

    def _desk_read(self, path: str) -> bool:
        return path in {"/api/overview", "/api/stores", "/api/commerce"} or (
            path.startswith("/api/stores/") and path.count("/") == 3
        )

    def _reject_unsigned_admin(self) -> bool:
        from workshop.admin_auth import session_ok

        if session_ok(self.headers.get("Cookie")):
            return False
        self._json(401, {"error": "Sign in required"})
        return True

    def _session(self) -> None:
        if self._reject_unsigned_admin():
            return
        self._json(200, {"ok": True})

    def _login(self) -> None:
        from workshop.admin_auth import cookie_name, credentials_match, issue_session

        if ip_limited(self._client_ip(), "login", limit=8):
            self._drain_body()
            self._json(429, {"error": "Too many attempts. Wait a minute."})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > 2048:
            if length > 0:
                self.rfile.read(min(length, 262_144))
            self._json(401, {"error": "That email or password is wrong."})
            return
        raw = self.rfile.read(length)
        email: object = ""
        password: object = ""
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict):
            email = payload.get("email") if isinstance(payload.get("email"), str) else ""
            password = payload.get("password") if isinstance(payload.get("password"), str) else ""
        if not credentials_match(email, password):
            self._json(401, {"error": "That email or password is wrong."})
            return
        token = issue_session()
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        secure = "; Secure" if proto == "https" else ""
        cookie = (
            f"{cookie_name()}={token}; HttpOnly; Path=/; SameSite=Lax; Max-Age=43200{secure}"
        )
        self._bytes(
            200,
            b'{"ok":true}',
            "application/json; charset=utf-8",
            [("Set-Cookie", cookie)],
        )

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if self._guard(path):
            return
        if path == "/api/session":
            self._session()
            return
        if self._desk_read(path) and self._reject_unsigned_admin():
            return
        if path == "/mcp":
            self._mcp("GET", b"")
            return
        if path == "/mcp-desk":
            from workshop.mcp_server import render_desk_page

            self._bytes(200, render_desk_page().encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/mcp/desk":
            from workshop.mcp_server import desk_snapshot

            self._json(200, desk_snapshot())
            return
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
        if path == "/api/stores":
            self._json(200, stores_payload())
            return
        if path == "/api/overview":
            from workshop.storeboard import overview

            self._json(200, overview())
            return
        if path.startswith("/api/stores/"):
            store_id = path[len("/api/stores/") :]
            try:
                get_store(store_id)
            except StoreError:
                self._json(404, {"error": "Unknown store"})
                return
            payload = stores_payload()
            row = next(item for item in payload["stores"] if item["id"] == store_id)
            self._json(200, row)
            return
        if path == "/shop":
            self._bytes(200, render_shop().encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/shop/checkout":
            self._bytes(200, render_checkout().encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/shop/theme.css":
            self._bytes(200, THEME.encode("utf-8"), "text/css; charset=utf-8")
            return
        if path == "/shop/shop.js":
            self._bytes(200, SHOP_JS.encode("utf-8"), "text/javascript; charset=utf-8")
            return
        if path.startswith("/shop/order/"):
            order_id = path[len("/shop/order/") :]
            if get_order(order_id) is None and order_id != "":
                self._bytes(404, render_order(order_id).encode("utf-8"), "text/html; charset=utf-8")
                return
            self._bytes(200, render_order(order_id).encode("utf-8"), "text/html; charset=utf-8")
            return
        if path.startswith("/dl/"):
            found = resolve_download(path[len("/dl/") :])
            if found is None:
                self._json(404, {"error": "Download is not available"})
                return
            file_path, _title = found
            data = file_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f'attachment; filename="{file_path.name}"')
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/commerce":
            self._json(200, snapshot())
            return
        if path == "/api/orders":
            self._json(200, {"orders": [_order_public(order) for order in list_orders()]})
            return
        if path == "/api/workspaces":
            self._json(200, {"workspaces": [{"id": key, **value} for key, value in WORKSPACES.items()]})
            return
        if path == "/api/platforms":
            self._json(200, {"platforms": list(PLATFORMS)})
            return
        if path == "/api/advisor":
            self._advisor()
            return
        if path == "/api/ledger" or path.startswith("/api/ledger"):
            self._ledger(path)
            return
        if path == "/api/brief":
            blockers = []
            for store in load_stores():
                if store.get("blockers"):
                    blockers.append(f"{store['platform']}: {store['blockers'][0]}")
            payload = daily_brief(blockers)
            from workshop.social import brief_lines
            from workshop.units import insight

            payload.update(brief_lines())
            payload["units"] = insight()
            self._json(200, payload)
            return
        if path == "/api/brands" or path == "/api/brands/compare" or path.startswith("/api/brands/"):
            self._brand(path)
            return
        if path == "/api/units":
            from workshop.units import dashboard

            self._json(200, dashboard())
            return
        if path.startswith("/api/units/"):
            from workshop.units import unit_analytics

            unit_id = path[len("/api/units/") :]
            if not unit_id or "/" in unit_id or len(unit_id) > 40:
                self._json(404, {"error": "Unknown business unit"})
                return
            since = None
            until = None
            for part in urlparse(self.path).query.split("&"):
                if "=" not in part:
                    continue
                key, value = part.split("=", 1)
                if unquote(key) == "since":
                    since = unquote(value) or None
                elif unquote(key) == "until":
                    until = unquote(value) or None
            try:
                self._json(200, unit_analytics(unit_id=unit_id, since=since, until=until))
            except KeyError:
                self._json(404, {"error": "Unknown business unit"})
            return
        if path == "/api/social":
            from workshop.social import board, content_calendar, top_content

            self._json(
                200,
                {
                    "board": board(),
                    "top": top_content(),
                    "calendar": content_calendar(),
                    "channels": [
                        {"id": item["id"], "name": item["name"], "source": item["source"]}
                        for item in PLATFORMS
                        if item["id"] in {"youtube", "x", "tiktok", "instagram", "facebook", "pinterest", "discord", "patreon", "kofi"}
                    ],
                },
            )
            return
        if path.startswith("/r/"):
            from workshop.identity_gate import viewer_verified
            from workshop.social import click_authorized, track_click

            code = path[len("/r/") :]
            token = ""
            for part in urlparse(self.path).query.split("&"):
                if part.startswith("t="):
                    token = unquote(part[2:])
            count = viewer_verified(self.headers) or click_authorized(code, token)
            result = track_click(code, self._client_ip(), count=count)
            if result["status"] == "limited":
                self._json(429, {"error": "Too many requests."})
                return
            link = result.get("link")
            if result["status"] == "missing" or not link or result["status"] not in {"counted", "duplicate", "ignored"}:
                self._json(404, {"error": "Unknown link"})
                return
            self.send_response(302)
            self.send_header("Location", link["target"])
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path.startswith("/brand/"):
            name = path[len("/brand/") :]
            if name not in {"avatar.png", "banner.png", "logo.png"}:
                self._json(404, {"error": "Not found"})
                return
            self._file(brand_dir() / name, "image/png")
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
            self._snapshot_file()
            return
        self._json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if self._guard(path):
            return
        if path == "/api/login":
            self._login()
            return
        if path == "/mcp":
            self._mcp_post()
            return
        if path == "/api/stores":
            self._add_store()
            return
        if path.startswith("/api/stores/") and path.endswith("/remove"):
            store_id = path[len("/api/stores/") : -len("/remove")]
            self._remove_store(store_id)
            return
        if path == "/api/social/link":
            self._social_link()
            return
        if path == "/api/social/draft":
            self._social_draft()
            return
        if path == "/api/checkout":
            self._checkout()
            return
        if path == "/api/ledger/manual":
            self._ledger_manual()
            return
        if path == "/api/ledger/csv":
            self._ledger_csv()
            return
        if path == "/api/advisor/ask":
            self._advisor_ask()
            return
        if path == "/api/advisor/draft":
            self._advisor_draft()
            return
        if path.startswith("/api/advisor/drafts/") and path.endswith("/approve"):
            draft_id = path[len("/api/advisor/drafts/") : -len("/approve")]
            self._advisor_approve(draft_id)
            return
        if path == "/api/kofi":
            self._kofi()
            return
        if path.startswith("/api/orders/") and path.endswith("/refund"):
            order_id = path[len("/api/orders/") : -len("/refund")]
            self._refund(order_id)
            return
        if path.startswith("/api/mcp/approvals/") and path.endswith("/confirm"):
            approval_id = path[len("/api/mcp/approvals/") : -len("/confirm")]
            self._mcp_confirm(approval_id)
            return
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
        store_id = payload.get("store_id") or None
        if store_id is not None and not isinstance(store_id, str):
            self._json(400, {"error": "Unknown store"})
            return
        try:
            run = start_run(brief, store_id)
        except DeskBusy as exc:
            self._json(429, {"error": str(exc)})
            return
        except (StoreError, ValueError):
            self._json(400, {"error": "Unknown store"})
            return
        self._json(202, {"id": run["id"], "status": "running", "brief": brief, "mode": "demo"})

    def _read_json(self, limit: int) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._json(400, {"error": "JSON body required"})
            return None
        if length <= 0 or length > limit:
            self._json(400, {"error": "JSON body required"})
            return None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(400, {"error": "JSON body required"})
            return None
        if not isinstance(payload, dict):
            self._json(400, {"error": "JSON body required"})
            return None
        return payload

    def _checkout(self) -> None:
        if _limited():
            self._json(429, {"error": "Too many checkouts. Wait a minute and try again."})
            return
        payload = self._read_json(12_000)
        if payload is None:
            return
        lines = payload.get("lines")
        if not isinstance(lines, list) or len(lines) > 12:
            self._json(400, {"error": "The cart is empty"})
            return
        try:
            priced = quote(lines, str(payload.get("discount") or ""))
            payment = collect_demo_payment(priced["total"], priced["currency"])
            order = place_order(
                lines,
                {"name": payload.get("name"), "email": payload.get("email")},
                str(payload.get("discount") or ""),
                payment,
            )
        except CommerceError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._record_native(order, str(payload.get("link") or ""))
        self._json(200, {"order": _order_public(order), "charged": False})

    def _brand(self, path: str) -> None:
        from workshop.brands import compare_brands, brand_dashboard, list_brands

        params = {}
        for part in urlparse(self.path).query.split("&"):
            if "=" not in part or not part:
                continue
            key, value = part.split("=", 1)
            params[unquote(key)] = unquote(value)
        since = params.get("since") or None
        until = params.get("until") or None
        mode = "sample" if params.get("mode") == "sample" else "real"
        include_personal = params.get("include_personal") == "1"
        if since and (len(since) != 10 or since[4] != "-" or since[7] != "-"):
            self._json(400, {"error": "since must be YYYY-MM-DD"})
            return
        if until and (len(until) != 10 or until[4] != "-" or until[7] != "-"):
            self._json(400, {"error": "until must be YYYY-MM-DD"})
            return
        if path == "/api/brands":
            self._json(200, {"workspace_id": "loar", "brands": list_brands()})
            return
        if path == "/api/brands/compare":
            raw = params.get("ids") or ("loar,sample-press" if mode == "sample" else "loar")
            ids = [item for item in raw.split(",") if item][:8]
            try:
                self._json(200, compare_brands(brand_ids=ids, since=since, until=until, mode=mode, include_personal=include_personal))
            except KeyError:
                self._json(404, {"error": "Unknown brand"})
            return
        brand_id = path[len("/api/brands/") :]
        if not brand_id or "/" in brand_id or len(brand_id) > 40:
            self._json(404, {"error": "Unknown brand"})
            return
        try:
            self._json(200, brand_dashboard(brand_id=brand_id, since=since, until=until, mode=mode, include_personal=include_personal))
        except KeyError:
            self._json(404, {"error": "Unknown brand"})

    def _add_store(self) -> None:
        from workshop.storeboard import StoreInputError, add_store

        payload = self._read_json(2000)
        if payload is None:
            return
        try:
            self._json(200, add_store(payload))
        except StoreInputError as exc:
            self._json(400, {"error": str(exc)})

    def _remove_store(self, store_id: str) -> None:
        from workshop.storeboard import StoreInputError, remove_store

        payload = self._read_json(2000)
        if payload is None:
            return
        try:
            self._json(200, remove_store(store_id, payload.get("confirm") is True))
        except StoreInputError as exc:
            self._json(400, {"error": str(exc)})

    def _social_link(self) -> None:
        from workshop.social import SocialError, build_tracked_link

        payload = self._read_json(2000)
        if payload is None:
            return
        try:
            link = build_tracked_link(
                str(payload.get("channel") or ""),
                str(payload.get("product") or ""),
                str(payload.get("content_id") or ""),
                str(payload.get("destination") or "shop"),
            )
        except SocialError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, link)

    def _social_draft(self) -> None:
        from workshop.social import SocialError, draft_post, draft_video_metadata

        payload = self._read_json(2000)
        if payload is None:
            return
        kind = str(payload.get("kind") or "post")
        try:
            if kind == "video":
                draft = draft_video_metadata(str(payload.get("product") or "mini"))
            else:
                draft = draft_post(str(payload.get("channel") or "youtube"), str(payload.get("product") or "mini"))
        except SocialError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, draft)

    def _record_native(self, order: dict, link_code: str = "") -> None:
        stamp = datetime.fromtimestamp(order["created"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        title = order["lines"][0]["title"] if order.get("lines") else order["id"]
        extra = {}
        if link_code:
            from workshop.social import lookup_link

            found = lookup_link(link_code)
            if found:
                extra = {"channel": found["channel"], "content_id": found["content_id"]}
        try:
            ledger_record(
                {
                    "store_id": "store-chief",
                    "type": "sale",
                    "amount": order["total"],
                    "currency": "USD",
                    "fee": 0,
                    "timestamp": stamp,
                    "external_id": order["id"],
                    "source": "native",
                    "title": title,
                    "status": order["status"],
                    **extra,
                }
            )
        except (OSError, ValueError):
            return

    def _ledger(self, path: str) -> None:
        ensure_sample()
        params = {}
        for part in urlparse(self.path).query.split("&"):
            if "=" not in part:
                continue
            key, value = part.split("=", 1)
            params[unquote(key)] = unquote(value)
        store_id = params.get("store") or None
        kind = params.get("type") or None
        since = params.get("since") or None
        until = params.get("until") or None
        workspace_id = params.get("workspace") or "loar"
        if workspace_id not in WORKSPACES:
            self._json(400, {"error": "Unknown workspace"})
            return
        names = {store["id"]: store["platform"] for store in load_stores()}
        names["store-chief"] = "Store Chief"
        if "summary" in path:
            data = ledger_summary(store_id=store_id, since=since, until=until, workspace_id=workspace_id)
            for row in data["by_store"]:
                row["platform"] = names.get(row["store_id"], row["store_id"])
            data["sources"] = PLATFORM_SOURCE
            data["health"] = listing_health(workspace_id=workspace_id)
            self._json(200, data)
            return
        events = ledger_query(store_id=store_id, kind=kind, since=since, until=until, workspace_id=workspace_id)
        for event in events:
            event["platform"] = names.get(event["store_id"], event["store_id"])
        self._json(200, {"events": events, "sources": PLATFORM_SOURCE})

    def _ledger_manual(self) -> None:
        payload = self._read_json(4000)
        if payload is None:
            return
        payload["source"] = "manual"
        try:
            inserted = ledger_record(payload)
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, {"inserted": inserted})

    def _ledger_csv(self) -> None:
        payload = self._read_json(100_000)
        if payload is None:
            return
        events = import_csv(str(payload.get("csv") or ""))
        for event in events:
            event["source"] = "csv"
        self._json(200, record_many(events))

    def _advisor(self) -> None:
        workspace_id = "loar"
        for part in urlparse(self.path).query.split("&"):
            if part.startswith("workspace="):
                workspace_id = unquote(part.split("=", 1)[1])
        if workspace_id not in WORKSPACES:
            self._json(400, {"error": "Unknown workspace"})
            return
        ensure_sample()
        self._json(200, advisor_brief(workspace_id=workspace_id))

    def _advisor_ask(self) -> None:
        payload = self._read_json(4000)
        if payload is None:
            return
        workspace_id = str(payload.get("workspace") or "loar")
        if workspace_id not in WORKSPACES:
            self._json(400, {"error": "Unknown workspace"})
            return
        question = str(payload.get("question") or "")[:300]
        ensure_sample()
        self._json(200, answer(question, workspace_id=workspace_id))

    def _advisor_draft(self) -> None:
        payload = self._read_json(4000)
        if payload is None:
            return
        workspace_id = str(payload.get("workspace") or "loar")
        if workspace_id not in WORKSPACES:
            self._json(400, {"error": "Unknown workspace"})
            return
        kind = str(payload.get("kind") or "reply")
        ensure_sample()
        self._json(200, draft_for(workspace_id, kind))

    def _advisor_approve(self, draft_id: str) -> None:
        if not draft_id.isdigit():
            self._json(400, {"error": "Unknown draft"})
            return
        try:
            draft = approve(int(draft_id))
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, draft)

    def _kofi(self) -> None:
        if ip_limited(self._client_ip(), "kofi"):
            self._drain_body()
            self._json(429, {"error": "Too many requests."})
            return
        payload = self._read_json(8000)
        if payload is None:
            return
        raw = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        event = accept_kofi(json.dumps(raw), os.environ.get("KOFI_VERIFICATION_TOKEN", ""))
        if event is None:
            self._json(401, {"error": "Ko-fi webhook was rejected"})
            return
        try:
            ledger_record(event)
        except ValueError:
            self._json(400, {"error": "Ko-fi webhook was rejected"})
            return
        self._json(200, {"ok": True, "type": event["type"]})

    def _mcp_confirm(self, approval_id: str) -> None:
        from workshop.mcp_server import ToolError, confirm_approval

        payload = self._read_json(2000)
        if payload is None:
            return
        try:
            result = confirm_approval(approval_id, payload.get("confirm") is True)
        except ToolError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, result)

    def _refund(self, order_id: str) -> None:
        if _limited():
            self._json(429, {"error": "Too many requests."})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length > 0:
            self.rfile.read(min(length, 2000))
        try:
            order = refund(order_id)
        except CommerceError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, {"order": _order_public(order), "charged": False})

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

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path
        if path != "/mcp":
            self._json(404, {"error": "Not found"})
            return
        self._mcp("DELETE", b"")

    def do_OPTIONS(self) -> None:
        path = urlparse(self.path).path
        if path != "/mcp":
            self._json(404, {"error": "Not found"})
            return
        self._mcp("OPTIONS", b"")

    def _mcp_post(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        if length < 0 or length > 262_144:
            self._mcp_send(
                400,
                [],
                b'{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}',
            )
            return
        raw = self.rfile.read(length) if length else b""
        self._mcp("POST", raw)

    def _mcp(self, method: str, raw: bytes) -> None:
        from workshop.mcp_server import handle_http

        if ip_limited(self._client_ip(), "mcp"):
            self._mcp_send(429, [], b'{"error":"Too many requests."}')
            return
        status, extra, body = handle_http(method, raw, self.headers)
        self._mcp_send(status, extra, body)

    def _client_ip(self) -> str:
        forwarded = self.headers.get("X-Forwarded-For") or ""
        first = forwarded.split(",")[0].strip()
        if first and len(first) <= 64 and all(ch.isalnum() or ch in ".:[]" for ch in first):
            return first
        if self.client_address:
            return str(self.client_address[0])
        return "unknown"

    def _drain_body(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length > 0:
            self.rfile.read(min(length, 262_144))

    def _snapshot_file(self) -> None:
        snapshot = WEB_ROOT / "snapshot.json"
        if not snapshot.is_file():
            self._json(404, {"error": "Not found"})
            return
        try:
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            self._json(404, {"error": "Not found"})
            return
        if not isinstance(payload, dict):
            self._json(404, {"error": "Not found"})
            return
        self._json(200, public_run_view(payload))

    def _mcp_send(self, status: int, extra: list, body: bytes) -> None:
        self.send_response(status)
        names = {key.lower() for key, _value in extra}
        for key, value in extra:
            self.send_header(key, value)
        if body and "content-type" not in names:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if "cache-control" not in names:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._json(404, {"error": "Not found"})
            return
        data = path.read_bytes()
        self._bytes(200, data, content_type)

    def _json(self, status: int, payload: dict) -> None:
        self._bytes(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

    def _bytes(self, status: int, data: bytes, content_type: str, extra: list | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for key, value in extra or []:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)


def _seed_desk() -> None:
    from workshop.deskdb import ensure_seeded

    ensure_seeded()


_seed_desk()


def _order_public(order: dict) -> dict:
    """Drop the buyer email. The desk does not hand it back out."""
    item = json.loads(json.dumps(order))
    customer = item.get("customer")
    if isinstance(customer, dict):
        customer.pop("email", None)
    return item


def main() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8765"))
    server = make_server(host, port, warmup_demo=True)
    bound = server.server_address[1]
    print(f"Store Chief desk at http://127.0.0.1:{bound}", flush=True)
    server.serve_forever()
