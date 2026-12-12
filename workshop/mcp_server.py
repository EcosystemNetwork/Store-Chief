"""MCP server for Grok Bot.

Streamable HTTP lives at POST /mcp. Local clients use `python3 -m workshop mcp`,
which speaks newline-delimited JSON-RPC on stdin and stdout.

The bearer token is STORE_CHIEF_MCP_TOKEN. It must be at least 32 characters.
Generate it with `python3 -c 'import secrets;print(secrets.token_urlsafe(48))'`
and keep it only in 1Password. This module compares it and never writes it to
a log, a response, or the ledger. The token opens POST /mcp only. Read tools
answer there. Ledger writes, refunds, approvals, and anything that would post,
send, or charge stay pending until the signed-in desk confirms them.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from workshop.advisor import WORKSPACES, answer, brief
from workshop.config import ALL_SECRET_NAMES
from workshop.leakcheck import find_leaks, leak_line, redact
from workshop.ledger import connect, ensure_sample, listing_health, query, save_draft, summary
from workshop.listings import draft_listing
from workshop.stores import StoreError, get_store, load_stores, sign_in_label

PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")
DEFAULT_PROTOCOL = "2025-03-26"
SERVER_NAME = "Store Chief"
SERVER_VERSION = "0.4.0"
ENDPOINT_PATH = "/mcp"

_PLATFORM_TOKEN_NAMES = (
    "ETSY_ACCESS_TOKEN",
    "EBAY_CLIENT_SECRET",
    "GUMROAD_ACCESS_TOKEN",
    "CULTS3D_API_KEY",
    "MYMINIFACTORY_ACCESS_TOKEN",
    "STRIPE_SECRET_KEY",
    "GMAIL_ACCESS_TOKEN",
)

_lock = threading.Lock()
_calls: deque[dict] = deque(maxlen=40)
_sessions: dict[str, str] = {}
_leak_hits = 0
_leak_names: set[str] = set()
_research_hits: list[float] = []
_research_inflight = 0
_RESEARCH_LIMIT = 8
_RESEARCH_WINDOW = 60.0


class ToolError(ValueError):
    pass


def reset_for_tests() -> None:
    global _leak_hits, _research_inflight
    with _lock:
        _calls.clear()
        _sessions.clear()
        _leak_hits = 0
        _leak_names.clear()
        _research_hits.clear()
        _research_inflight = 0


def research_limited() -> bool:
    """Same pace as the desk: eight research runs a minute, two at once."""
    now = time.monotonic()
    with _lock:
        _research_hits[:] = [stamp for stamp in _research_hits if now - stamp < _RESEARCH_WINDOW]
        if len(_research_hits) >= _RESEARCH_LIMIT:
            return True
        _research_hits.append(now)
    return False


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_MIN_TOKEN = 32


def _token() -> str:
    return (os.environ.get("STORE_CHIEF_MCP_TOKEN") or "").strip()


def token_ready() -> bool:
    """True when the bearer secret is set and at least 32 characters."""
    return len(_token()) >= _MIN_TOKEN


def _watch() -> dict[str, str]:
    """Secret values in this process, used only to scan and redact."""
    found: dict[str, str] = {}
    token = _token()
    if token:
        found["STORE_CHIEF_MCP_TOKEN"] = token
    for name in ALL_SECRET_NAMES:
        if name in found:
            continue
        value = os.environ.get(name) or ""
        if len(value) >= 8:
            found[name] = value
    return found


def _note_leaks(text: str) -> None:
    global _leak_hits
    values = _watch()
    if not text or not values:
        return
    found = find_leaks([("mcp", text)], values)
    if not found:
        return
    with _lock:
        _leak_hits += len(found)
        _leak_names.update(item["name"] for item in found)


def scrub_text(text: str) -> str:
    if not text:
        return text
    _note_leaks(text)
    return redact(text, _watch())


def scrub(value: Any) -> Any:
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, dict):
        return {str(key): scrub(item) for key, item in value.items()}
    return value


def _clip(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _workspace(arguments: dict) -> str:
    workspace_id = _clip(arguments.get("workspace_id") or arguments.get("workspace") or "loar", 40)
    if workspace_id not in WORKSPACES:
        raise ToolError("Unknown workspace")
    return workspace_id


def _day(value: Any, label: str) -> str | None:
    if value is None or value == "":
        return None
    text = _clip(value, 40)
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        raise ToolError(f"{label} must be YYYY-MM-DD")
    return text


def _record_call(tool: str, status: str) -> None:
    entry = {"tool": tool, "at": _now(), "status": status}
    with _lock:
        _calls.appendleft(entry)


def recent_calls() -> list[dict]:
    with _lock:
        return list(_calls)


def _ensure_approvals(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS approvals (
          id TEXT PRIMARY KEY,
          workspace_id TEXT NOT NULL,
          action TEXT NOT NULL,
          summary TEXT NOT NULL,
          payload TEXT NOT NULL,
          status TEXT NOT NULL,
          result TEXT NOT NULL DEFAULT '',
          created TEXT NOT NULL
        )
        """
    )


def _public_approval(row) -> dict:
    return {
        "id": row["id"],
        "workspace_id": row["workspace_id"],
        "action": row["action"],
        "summary": row["summary"],
        "status": row["status"],
        "created": row["created"],
    }


def list_approvals(limit: int = 40) -> list[dict]:
    with connect() as conn:
        _ensure_approvals(conn)
        rows = conn.execute(
            "SELECT * FROM approvals ORDER BY created DESC, id DESC LIMIT ?",
            (max(1, min(int(limit), 40)),),
        ).fetchall()
    return [_public_approval(row) for row in rows]


def _platform_tokens_loaded() -> bool:
    for name in _PLATFORM_TOKEN_NAMES:
        value = os.environ.get(name) or ""
        if value and not value.startswith("wksec_"):
            return True
    return False


def _would_line(action: str, detail: str) -> str:
    if _platform_tokens_loaded():
        prefix = "Platform tokens are loaded, and this desk still does not send, post, or charge from MCP."
    else:
        prefix = "No platform token is loaded."
    return f"{prefix} Nothing was sent, posted, or charged. Would have {detail}."


def _pending(action: str, workspace_id: str, detail: str, payload: dict) -> dict:
    summary = scrub_text(_would_line(action, detail))
    approval_id = "appr_" + secrets.token_hex(8)
    stored = json.dumps(scrub(payload))
    if len(stored) > 100_000:
        raise ToolError("That request is too large to queue")
    with connect() as conn:
        _ensure_approvals(conn)
        conn.execute(
            """
            INSERT INTO approvals (id, workspace_id, action, summary, payload, status, result, created)
            VALUES (?, ?, ?, ?, ?, 'pending', '', ?)
            """,
            (approval_id, workspace_id, action, summary[:500], stored, _now()),
        )
    return {
        "approval_id": approval_id,
        "status": "pending",
        "action": action,
        "workspace_id": workspace_id,
        "confirm": False,
        "posted": False,
        "sent": False,
        "charged": False,
        "acted": False,
        "would": summary,
    }


def _shop_order(order_id: str) -> dict | None:
    from workshop.commerce import get_order

    if not order_id.startswith("LOAR-"):
        return None
    order = get_order(order_id)
    if order is None:
        return None
    return {
        "id": order["id"],
        "status": order["status"],
        "total": order["total"],
        "currency": order["currency"],
        "charged": bool(order.get("payment", {}).get("charged")),
        "lines": [
            {"title": line.get("title"), "variant": line.get("variant"), "qty": line.get("qty")}
            for line in order.get("lines") or []
        ],
    }


def tool_get_daily_brief(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    ensure_sample()
    report = brief(workspace_id=workspace_id)
    report["posted"] = False
    return report


def tool_get_profit_summary(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    since = _day(arguments.get("since"), "since")
    until = _day(arguments.get("until"), "until")
    ensure_sample()
    totals = summary(since=since, until=until, workspace_id=workspace_id)
    return {
        "workspace_id": workspace_id,
        "since": since,
        "until": until,
        "sales": totals["sales"],
        "fees": totals["fees"],
        "refunds": totals["refunds"],
        "cogs": totals["cogs"],
        "shipping": totals["shipping"],
        "ads": totals["ads"],
        "tax_set_aside": totals["tax_set_aside"],
        "profit": totals["profit"],
        "by_store": totals["by_store"],
        "sample": totals["sample"],
    }


def tool_list_orders(arguments: dict) -> dict:
    from workshop.commerce import list_orders

    workspace_id = _workspace(arguments)
    ensure_sample()
    limit = arguments.get("limit") or 50
    try:
        limit = max(1, min(int(limit), 100))
    except (TypeError, ValueError) as exc:
        raise ToolError("limit must be a number") from exc
    shop = []
    for order in list_orders():
        public = _shop_order(order["id"])
        if public:
            shop.append(public)
    sales = query(workspace_id=workspace_id, kind="sale", limit=limit)
    return {"workspace_id": workspace_id, "shop_orders": shop, "ledger_sales": sales}


def tool_get_order(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    order_id = _clip(arguments.get("order_id"), 80)
    if not order_id:
        raise ToolError("order_id is required")
    shop = _shop_order(order_id)
    ensure_sample()
    rows = [
        row
        for row in query(workspace_id=workspace_id, limit=200)
        if row["external_id"] == order_id or str(row["id"]) == order_id
    ]
    if shop is None and not rows:
        raise ToolError("Unknown order")
    return {"workspace_id": workspace_id, "order": shop, "ledger": rows[:5]}


def tool_list_activity(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    kind = _clip(arguments.get("type") or arguments.get("kind"), 40) or None
    store_id = _clip(arguments.get("store_id") or arguments.get("store"), 40) or None
    since = _day(arguments.get("since"), "since")
    until = _day(arguments.get("until"), "until")
    try:
        limit = max(1, min(int(arguments.get("limit") or 50), 200))
    except (TypeError, ValueError) as exc:
        raise ToolError("limit must be a number") from exc
    ensure_sample()
    events = query(
        workspace_id=workspace_id,
        store_id=store_id,
        kind=kind,
        since=since,
        until=until,
        limit=limit,
    )
    return {"workspace_id": workspace_id, "events": events}


def tool_list_listing_issues(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    ensure_sample()
    return {"workspace_id": workspace_id, "issues": listing_health(workspace_id=workspace_id)}


def tool_list_stores(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    if workspace_id != "loar":
        raise ToolError("Unknown workspace")
    stores = []
    for store in load_stores():
        stores.append(
            {
                "id": store["id"],
                "platform": store["platform"],
                "status": store["status"],
                "blockers": list(store.get("blockers") or []),
                "url": store.get("url"),
                "sign_in": sign_in_label(store),
            }
        )
    return {"workspace_id": workspace_id, "stores": stores}


def tool_list_inbox(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    ensure_sample()
    messages = query(workspace_id=workspace_id, kind="message", limit=50)
    reviews = query(workspace_id=workspace_id, kind="review", limit=50)
    return {"workspace_id": workspace_id, "messages": messages, "reviews": reviews}


def tool_get_leak_meter(_arguments: dict) -> dict:
    _workspace(_arguments)
    blobs = [
        ("mcp-calls", json.dumps(recent_calls())),
        ("mcp-approvals", json.dumps(list_approvals())),
    ]
    found = find_leaks(blobs, _watch())
    with _lock:
        names = set(_leak_names) | {item["name"] for item in found}
        count = _leak_hits + len(found)
    return {"secrets_leaked": count, "line": leak_line(count), "names": sorted(names)}


def tool_run_research(arguments: dict) -> dict:
    from workshop.orchestrator import execute

    global _research_inflight
    workspace_id = _workspace(arguments)
    text = _clip(arguments.get("brief"), 240)
    if not text:
        raise ToolError("brief is required")
    if research_limited():
        raise ToolError("Too many runs. Wait a minute and try again.")
    with _lock:
        if _research_inflight >= 2:
            raise ToolError("The desk is already running two briefs.")
        _research_inflight += 1
    try:
        try:
            result = execute(text, "demo", catalog_source="fixture")
        except Exception as exc:
            message = scrub_text(str(exc))[:300] or "Research failed"
            return {
                "workspace_id": workspace_id,
                "status": "error",
                "posted": False,
                "secrets_leaked": 0,
                "error": message,
                "note": "Demo research. Nothing was posted.",
            }
    finally:
        with _lock:
            _research_inflight -= 1
    accepted = [
        {"title": item.get("title"), "final_price": item.get("final_price")}
        for item in result.get("accepted") or []
    ]
    return {
        "workspace_id": workspace_id,
        "brief": result.get("brief"),
        "status": result.get("status"),
        "signoff": result.get("signoff"),
        "leak_line": result.get("leak_line"),
        "secrets_leaked": (result.get("leak") or {}).get("secrets_leaked"),
        "accepted": accepted,
        "posted": False,
        "note": "Demo research. Nothing was posted to a marketplace.",
    }


def tool_draft_listing(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    store_id = _clip(arguments.get("store") or arguments.get("store_id"), 40)
    product = _clip(arguments.get("product"), 160)
    if not store_id or not product:
        raise ToolError("store and product are required")
    try:
        store = get_store(store_id)
    except StoreError as exc:
        raise ToolError("Unknown store") from exc
    pack = draft_listing(store)
    title = pack.get("title") or product
    body = pack.get("description") or pack.get("warning") or ""
    if product not in body:
        body = f"Product: {product}\n\n{body}"
    draft = save_draft(workspace_id, "listing", scrub_text(title), scrub_text(body))
    draft["posted"] = False
    return {
        "workspace_id": workspace_id,
        "store_id": store_id,
        "draft": draft,
        "paste_ready": False,
        "posted": False,
        "warning": pack.get("warning"),
        "note": "Draft only. Nothing was posted.",
    }


def tool_draft_reply(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    message_id = _clip(arguments.get("message_id"), 80)
    if not message_id:
        raise ToolError("message_id is required")
    ensure_sample()
    subject = "the buyer note"
    for row in query(workspace_id=workspace_id, limit=200):
        if str(row["id"]) == message_id or row["external_id"] == message_id:
            subject = row["title"] or subject
            break
    body = (
        f"Draft reply, not sent: Thanks for writing about {subject}. "
        "I'll confirm the details before anything goes out."
    )
    draft = save_draft(workspace_id, "reply", "Reply draft", scrub_text(body))
    draft["posted"] = False
    draft["sent"] = False
    return {"workspace_id": workspace_id, "message_id": message_id, "draft": draft, "sent": False, "posted": False}


def tool_create_product_draft(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    title = _clip(arguments.get("title"), 120)
    if not title:
        raise ToolError("title is required")
    description = _clip(arguments.get("description"), 1500)
    price = arguments.get("price")
    body = description or "Draft product. It is not in the shop catalog."
    if price is not None and price != "":
        try:
            shown = round(float(price), 2)
        except (TypeError, ValueError) as exc:
            raise ToolError("price must be a number") from exc
        body = f"{body}\n\nSuggested price: ${shown:.2f}"
    draft = save_draft(workspace_id, "product", scrub_text(title), scrub_text(body))
    draft["posted"] = False
    return {
        "workspace_id": workspace_id,
        "draft": draft,
        "posted": False,
        "in_catalog": False,
        "note": "Draft only. The home shop catalog was not changed.",
    }


def tool_publish_product(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    title = _clip(arguments.get("title") or arguments.get("draft_id"), 120)
    if not title:
        raise ToolError("title or draft_id is required")
    return _pending("publish_product", workspace_id, f"publish product {title} on the home shop", {"title": title})


def tool_issue_refund(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    order_id = _clip(arguments.get("order_id"), 80)
    if not order_id:
        raise ToolError("order_id is required")
    return _pending("issue_refund", workspace_id, f"refund order {order_id}", {"order_id": order_id})


def tool_send_reply(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    message_id = _clip(arguments.get("message_id"), 80)
    if not message_id:
        raise ToolError("message_id is required")
    body = _clip(arguments.get("body"), 1500)
    return _pending(
        "send_reply",
        workspace_id,
        f"send a reply to message {message_id}",
        {"message_id": message_id, "body": body},
    )


def tool_post_listing(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    store_id = _clip(arguments.get("store") or arguments.get("store_id"), 40)
    title = _clip(arguments.get("title") or arguments.get("product"), 160)
    if not store_id or not title:
        raise ToolError("store and title are required")
    return _pending(
        "post_listing",
        workspace_id,
        f"post “{title}” on {store_id}",
        {"store": store_id, "title": title},
    )


def tool_approve_action(arguments: dict) -> dict:
    """The machine token never confirms. The signed-in desk does that."""
    approval_id = _clip(arguments.get("id") or arguments.get("approval_id"), 40)
    if not approval_id.startswith("appr_") or len(approval_id) != 21:
        raise ToolError("Unknown approval")
    with connect() as conn:
        _ensure_approvals(conn)
        row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if row is None:
        raise ToolError("Unknown approval")
    return {
        "approval_id": approval_id,
        "status": "pending",
        "action": row["action"],
        "confirm": False,
        "posted": False,
        "sent": False,
        "charged": False,
        "acted": False,
        "would": row["summary"],
        "result": "The machine token cannot approve this. Confirm it on the signed-in desk.",
    }


def confirm_approval(approval_id: str, confirm: bool) -> dict:
    """Run a pending action. Only the signed-in desk calls this."""
    if not approval_id.startswith("appr_") or len(approval_id) != 21:
        raise ToolError("Unknown approval")
    with connect() as conn:
        _ensure_approvals(conn)
        row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if row is None:
        raise ToolError("Unknown approval")
    if row["status"] == "approved" and row["result"]:
        return json.loads(row["result"])
    if confirm is not True:
        return {
            "approval_id": approval_id,
            "status": "pending",
            "action": row["action"],
            "confirm": False,
            "posted": False,
            "sent": False,
            "charged": False,
            "acted": False,
            "would": row["summary"],
            "result": "Approval was not confirmed. Nothing changed.",
        }
    payload = json.loads(row["payload"] or "{}")
    outcome = _apply_demo(row["action"], payload, row["summary"], row["workspace_id"])
    outcome["approval_id"] = approval_id
    encoded = json.dumps(outcome)
    with connect() as conn:
        _ensure_approvals(conn)
        conn.execute(
            "UPDATE approvals SET status = ?, result = ? WHERE id = ? AND status = 'pending'",
            (outcome["status"], encoded, approval_id),
        )
    return outcome


def _apply_demo(action: str, payload: dict, summary: str, workspace_id: str) -> dict:
    """Confirm never sends, posts, or charges. A local uncharged LOAR order can be marked refunded."""
    base = {
        "approval_id": payload.get("approval_id"),
        "action": action,
        "confirm": True,
        "posted": False,
        "sent": False,
        "charged": False,
        "acted": False,
        "would": summary,
        "status": "approved",
    }
    if action == "issue_refund":
        order_id = str(payload.get("order_id") or "")
        shop = _shop_order(order_id)
        if shop and shop["charged"]:
            base["status"] = "pending"
            base["result"] = "This order is marked charged. Nothing was refunded."
            return base
        if shop and not shop["charged"]:
            from workshop.commerce import CommerceError, refund

            try:
                refunded = refund(order_id)
            except CommerceError as exc:
                base["status"] = "pending"
                base["result"] = scrub_text(str(exc)) or "Refund was refused. Nothing was charged."
                return base
            base["result"] = (
                f"Demo refund recorded for {refunded['id']} on the home shop. "
                "No Stripe call. charged: false. " + summary
            )
            base["order_status"] = refunded["status"]
            return base
    if action == "add_manual_entry":
        from workshop.ledger import record

        event = dict(payload)
        event["workspace_id"] = workspace_id
        try:
            inserted = record(event)
        except ValueError:
            base["status"] = "pending"
            base["inserted"] = False
            base["result"] = "Manual entry was rejected. Nothing was written."
            return base
        base["inserted"] = bool(inserted)
        base["external_id"] = event.get("external_id")
        base["result"] = "Manual ledger entry recorded on the signed-in desk. Nothing was posted or charged."
        return base
    if action == "import_csv":
        from workshop.connectors import import_csv
        from workshop.ledger import record_many

        text = payload.get("csv")
        if not isinstance(text, str) or not text.strip():
            base["status"] = "pending"
            base["inserted"] = 0
            base["result"] = "csv is required. Nothing was written."
            return base
        events = import_csv(text)
        for event in events:
            event["source"] = "csv"
            event["workspace_id"] = workspace_id
            event["title"] = scrub_text(event.get("title") or "")
        result = record_many(events)
        base["inserted"] = result.get("inserted", 0)
        base["posted"] = False
        base["result"] = "CSV ledger rows recorded on the signed-in desk. Nothing was posted or charged."
        return base
    base["result"] = summary
    return base


def tool_add_manual_entry(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    external_id = _clip(arguments.get("external_id"), 80) or ("manual:" + secrets.token_hex(8))
    event = {
        "workspace_id": workspace_id,
        "store_id": _clip(arguments.get("store_id") or arguments.get("store"), 40),
        "type": _clip(arguments.get("type"), 40),
        "amount": arguments.get("amount"),
        "currency": _clip(arguments.get("currency") or "USD", 8),
        "fee": arguments.get("fee"),
        "timestamp": _clip(arguments.get("timestamp"), 40) or _now(),
        "external_id": external_id,
        "source": "manual",
        "title": scrub_text(_clip(arguments.get("title"), 200)),
        "status": _clip(arguments.get("status"), 40),
        "cogs": arguments.get("cogs"),
        "shipping_cost": arguments.get("shipping_cost"),
        "ad_spend": arguments.get("ad_spend"),
        "tax_set_aside": arguments.get("tax_set_aside"),
    }
    if not event["store_id"]:
        raise ToolError("store_id is required")
    if not event["type"]:
        raise ToolError("type is required")
    pending = _pending(
        "add_manual_entry",
        workspace_id,
        f"record a manual ledger entry on {event['store_id']}",
        event,
    )
    pending["inserted"] = False
    pending["external_id"] = external_id
    return pending


def tool_import_csv(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    text = arguments.get("csv")
    if not isinstance(text, str) or not text.strip():
        raise ToolError("csv is required")
    if len(text) > 100_000:
        raise ToolError("csv is too large")
    pending = _pending("import_csv", workspace_id, "import ledger rows from CSV", {"csv": text})
    pending["inserted"] = 0
    pending["posted"] = False
    return pending


def tool_get_brand_dashboard(arguments: dict) -> dict:
    from workshop.brands import brand_dashboard

    workspace_id = _workspace(arguments)
    brand_id = _clip(arguments.get("brand_id") or "loar", 40)
    since = _day(arguments.get("since"), "since")
    until = _day(arguments.get("until"), "until")
    mode = "sample" if arguments.get("mode") == "sample" else "real"
    include_personal = arguments.get("include_personal") is True
    try:
        return brand_dashboard(
            brand_id=brand_id,
            workspace_id=workspace_id,
            since=since,
            until=until,
            mode=mode,
            include_personal=include_personal,
        )
    except KeyError as exc:
        raise ToolError("Unknown brand") from exc


def tool_compare_brands(arguments: dict) -> dict:
    from workshop.brands import compare_brands

    workspace_id = _workspace(arguments)
    raw = arguments.get("brand_ids") or arguments.get("brands") or ["loar", "sample-press"]
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.split(",") if part.strip()]
    if not isinstance(raw, list) or not raw:
        raise ToolError("brand_ids is required")
    ids = [_clip(item, 40) for item in raw[:8]]
    since = _day(arguments.get("since"), "since")
    until = _day(arguments.get("until"), "until")
    try:
        return compare_brands(brand_ids=ids, workspace_id=workspace_id, since=since, until=until)
    except KeyError as exc:
        raise ToolError("Unknown brand") from exc


def tool_list_business_units(arguments: dict) -> dict:
    from workshop.units import list_business_units, rollup

    workspace_id = _workspace(arguments)
    board = list_business_units(workspace_id=workspace_id)
    board["rollup"] = rollup(workspace_id=workspace_id)
    return board


def tool_get_unit_analytics(arguments: dict) -> dict:
    from workshop.units import unit_analytics

    workspace_id = _workspace(arguments)
    unit_id = _clip(arguments.get("unit_id"), 40)
    if not unit_id:
        raise ToolError("unit_id is required")
    try:
        return unit_analytics(unit_id=unit_id, workspace_id=workspace_id)
    except KeyError as exc:
        raise ToolError("Unknown business unit") from exc


def tool_get_unit_pnl(arguments: dict) -> dict:
    from workshop.units import unit_pnl

    workspace_id = _workspace(arguments)
    unit_id = _clip(arguments.get("unit_id"), 40)
    if not unit_id:
        raise ToolError("unit_id is required")
    try:
        return unit_pnl(unit_id=unit_id, workspace_id=workspace_id)
    except KeyError as exc:
        raise ToolError("Unknown business unit") from exc


def tool_get_social_summary(arguments: dict) -> dict:
    from workshop.social import board, brief_lines

    workspace_id = _workspace(arguments)
    report = board(workspace_id=workspace_id)
    report.update(brief_lines(workspace_id=workspace_id))
    report["posted"] = False
    return report


def tool_list_top_content(arguments: dict) -> dict:
    from workshop.social import top_content

    workspace_id = _workspace(arguments)
    try:
        limit = max(1, min(int(arguments.get("limit") or 8), 20))
    except (TypeError, ValueError) as exc:
        raise ToolError("limit must be a number") from exc
    return top_content(workspace_id=workspace_id, limit=limit)


def tool_build_tracked_link(arguments: dict) -> dict:
    from workshop.social import SocialError, build_tracked_link

    workspace_id = _workspace(arguments)
    try:
        return build_tracked_link(
            _clip(arguments.get("channel"), 40),
            _clip(arguments.get("product"), 40),
            _clip(arguments.get("content_id"), 80),
            _clip(arguments.get("destination") or "shop", 40),
            workspace_id=workspace_id,
        )
    except SocialError as exc:
        raise ToolError(str(exc)) from exc


def tool_draft_post(arguments: dict) -> dict:
    from workshop.social import SocialError, draft_post

    workspace_id = _workspace(arguments)
    try:
        return draft_post(
            _clip(arguments.get("channel") or "youtube", 40),
            _clip(arguments.get("product") or "mini", 80),
            workspace_id=workspace_id,
        )
    except SocialError as exc:
        raise ToolError(str(exc)) from exc


def tool_draft_video_metadata(arguments: dict) -> dict:
    from workshop.social import SocialError, draft_video_metadata

    workspace_id = _workspace(arguments)
    try:
        return draft_video_metadata(_clip(arguments.get("product") or "mini", 80), workspace_id=workspace_id)
    except SocialError as exc:
        raise ToolError(str(exc)) from exc


def tool_get_content_calendar(arguments: dict) -> dict:
    from workshop.social import content_calendar

    return content_calendar(workspace_id=_workspace(arguments))


def tool_post_content(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    channel = _clip(arguments.get("channel"), 40)
    title = _clip(arguments.get("title"), 160)
    if not channel or not title:
        raise ToolError("channel and title are required")
    return _pending("post_content", workspace_id, f"post “{title}” on {channel}", {"channel": channel, "title": title})


def tool_ask_chief(arguments: dict) -> dict:
    workspace_id = _workspace(arguments)
    question = _clip(arguments.get("question"), 300)
    if not question:
        raise ToolError("question is required")
    ensure_sample()
    report = answer(question, workspace_id=workspace_id)
    report["posted"] = False
    return report


_WS = {
    "type": "string",
    "description": "Workspace id. Defaults to loar, the built-in LOAR demo.",
}


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    props = dict(properties)
    props.setdefault("workspace_id", _WS)
    return {"type": "object", "properties": props, "required": required or []}


TOOLS: list[dict] = [
    {
        "name": "get_daily_brief",
        "description": "Today's LOAR brief from the ledger: profit, sales, anomalies, and the next step. Nothing is posted.",
        "inputSchema": _schema({}),
        "handler": tool_get_daily_brief,
    },
    {
        "name": "get_profit_summary",
        "description": "True profit for a date range, with a per-store breakdown. Profit is sales minus fees, refunds, cost of goods, shipping, ads, and tax set aside.",
        "inputSchema": _schema(
            {
                "since": {"type": "string", "description": "Inclusive start date, YYYY-MM-DD."},
                "until": {"type": "string", "description": "Inclusive end date, YYYY-MM-DD."},
            }
        ),
        "handler": tool_get_profit_summary,
    },
    {
        "name": "list_orders",
        "description": "Home-shop orders plus ledger sales for the workspace. Download links are omitted.",
        "inputSchema": _schema({"limit": {"type": "integer", "description": "Maximum ledger sales to return. Default 50."}}),
        "handler": tool_list_orders,
    },
    {
        "name": "get_order",
        "description": "One order by id, from the home shop or the ledger.",
        "inputSchema": _schema(
            {"order_id": {"type": "string", "description": "Home-shop id such as LOAR-1001, or a ledger external id."}},
            ["order_id"],
        ),
        "handler": tool_get_order,
    },
    {
        "name": "list_activity",
        "description": "Ledger activity. Filter by store, type, and date.",
        "inputSchema": _schema(
            {
                "store_id": {"type": "string", "description": "Store id, such as etsy or store-chief."},
                "type": {"type": "string", "description": "Event type: sale, refund, fee, message, review, ad, and the rest of the ledger types."},
                "since": {"type": "string", "description": "Inclusive start date, YYYY-MM-DD."},
                "until": {"type": "string", "description": "Inclusive end date, YYYY-MM-DD."},
                "limit": {"type": "integer"},
            }
        ),
        "handler": tool_list_activity,
    },
    {
        "name": "list_listing_issues",
        "description": "Listings that are low on stock or missing a photo, tags, or a price.",
        "inputSchema": _schema({}),
        "handler": tool_list_listing_issues,
    },
    {
        "name": "list_stores",
        "description": "LOAR stores with status and blockers. No credentials.",
        "inputSchema": _schema({}),
        "handler": tool_list_stores,
    },
    {
        "name": "list_inbox",
        "description": "Buyer messages and reviews from the ledger.",
        "inputSchema": _schema({}),
        "handler": tool_list_inbox,
    },
    {
        "name": "get_leak_meter",
        "description": "How many secret values, including STORE_CHIEF_MCP_TOKEN, showed up in MCP output. The line is 'secrets leaked: N'. Values are not returned.",
        "inputSchema": _schema({}),
        "handler": tool_get_leak_meter,
    },
    {
        "name": "run_research",
        "description": "Run the research desk in demo mode for a one-line brief. The result is research only. Nothing is posted.",
        "inputSchema": _schema(
            {"brief": {"type": "string", "description": "One-line merchandising brief, at most 240 characters."}},
            ["brief"],
        ),
        "handler": tool_run_research,
    },
    {
        "name": "draft_listing",
        "description": "Draft a marketplace listing for a LOAR store and a product. The draft stays a draft. Nothing is posted.",
        "inputSchema": _schema(
            {
                "store": {"type": "string", "description": "Store id, such as cults3d."},
                "product": {"type": "string", "description": "Product name to mention in the draft."},
            },
            ["store", "product"],
        ),
        "handler": tool_draft_listing,
    },
    {
        "name": "draft_reply",
        "description": "Draft a reply to a buyer message. The reply is not sent.",
        "inputSchema": _schema(
            {"message_id": {"type": "string", "description": "Ledger id or external id of the message."}},
            ["message_id"],
        ),
        "handler": tool_draft_reply,
    },
    {
        "name": "create_product_draft",
        "description": "Save a product draft. It is not added to the home shop catalog and it is not published.",
        "inputSchema": _schema(
            {
                "title": {"type": "string"},
                "description": {"type": "string"},
                "price": {"type": "number", "description": "Suggested price. Not charged."},
            },
            ["title"],
        ),
        "handler": tool_create_product_draft,
    },
    {
        "name": "publish_product",
        "description": "Ask to publish a product. Does not publish. Returns a pending approval id. approve_action with confirm true still does not publish in demo mode.",
        "inputSchema": _schema(
            {
                "title": {"type": "string", "description": "Product title."},
                "draft_id": {"type": "string", "description": "Draft id, if you have one instead of a title."},
            }
        ),
        "handler": tool_publish_product,
    },
    {
        "name": "issue_refund",
        "description": "Ask to refund an order. Does not refund. Returns a pending approval id. Nothing is charged.",
        "inputSchema": _schema(
            {"order_id": {"type": "string", "description": "Order id, such as LOAR-1001."}},
            ["order_id"],
        ),
        "handler": tool_issue_refund,
    },
    {
        "name": "send_reply",
        "description": "Ask to send a buyer reply. Does not send. Returns a pending approval id.",
        "inputSchema": _schema(
            {
                "message_id": {"type": "string"},
                "body": {"type": "string", "description": "Reply text that would be sent after approval."},
            },
            ["message_id"],
        ),
        "handler": tool_send_reply,
    },
    {
        "name": "post_listing",
        "description": "Ask to post a listing on a marketplace. Does not post. Returns a pending approval id.",
        "inputSchema": _schema(
            {
                "store": {"type": "string", "description": "Store id, such as cults3d."},
                "title": {"type": "string", "description": "Listing title that would be posted after approval."},
            },
            ["store", "title"],
        ),
        "handler": tool_post_listing,
    },
    {
        "name": "approve_action",
        "description": "Does not approve. The machine token cannot confirm a refund, a post, a send, a charge, or a ledger write. The signed-in desk confirms it.",
        "inputSchema": _schema(
            {
                "id": {"type": "string", "description": "Approval id returned by a gated tool."},
                "confirm": {"type": "boolean", "description": "Must be true. Any other value leaves the action pending."},
            },
            ["id", "confirm"],
        ),
        "handler": tool_approve_action,
    },
    {
        "name": "add_manual_entry",
        "description": "Queue one manual ledger row for the signed-in desk. The token does not write the ledger. Nothing is posted or charged.",
        "inputSchema": _schema(
            {
                "store_id": {"type": "string"},
                "type": {"type": "string", "description": "sale, refund, fee, payout, ad, message, review, or another ledger type."},
                "amount": {"type": "number"},
                "timestamp": {"type": "string", "description": "ISO-8601 time. Defaults to now."},
                "external_id": {"type": "string", "description": "Id used to skip duplicates. Generated when omitted."},
                "title": {"type": "string"},
                "currency": {"type": "string"},
                "fee": {"type": "number"},
                "cogs": {"type": "number"},
                "shipping_cost": {"type": "number"},
                "ad_spend": {"type": "number"},
                "tax_set_aside": {"type": "number"},
            },
            ["store_id", "type"],
        ),
        "handler": tool_add_manual_entry,
    },
    {
        "name": "import_csv",
        "description": "Queue ledger rows from CSV text for the signed-in desk. The token does not write the ledger. Header row: store_id, type, amount, currency, fee, timestamp, external_id, title, status. Nothing is posted.",
        "inputSchema": _schema(
            {"csv": {"type": "string", "description": "CSV text, including the header row."}},
            ["csv"],
        ),
        "handler": tool_import_csv,
    },
    {
        "name": "ask_chief",
        "description": "Ask the chief a question. The answer comes from the LOAR ledger. Nothing is sent or posted.",
        "inputSchema": _schema(
            {"question": {"type": "string", "description": "Question about profit, refunds, stock, or the inbox."}},
            ["question"],
        ),
        "handler": tool_ask_chief,
    },
    {
        "name": "get_brand_dashboard",
        "description": "The brand screen: revenue, profit, margin, audience, views, engagement, orders, top products, top content, and the activity timeline. Metrics are normalized so units can be summed. Pass since and until as YYYY-MM-DD.",
        "inputSchema": _schema(
            {
                "brand_id": {"type": "string", "description": "Brand id. Defaults to loar."},
                "since": {"type": "string", "description": "Inclusive start date, YYYY-MM-DD."},
                "until": {"type": "string", "description": "Inclusive end date, YYYY-MM-DD."},
            }
        ),
        "handler": tool_get_brand_dashboard,
    },
    {
        "name": "compare_brands",
        "description": "Compare brands in the workspace on revenue, profit, audience, views, engagement, and orders. LOAR is the demo brand. Sample Press is a second sample brand, not a shop.",
        "inputSchema": _schema(
            {
                "brand_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Brand ids. Defaults to loar and sample-press.",
                },
                "since": {"type": "string"},
                "until": {"type": "string"},
            }
        ),
        "handler": tool_compare_brands,
    },
    {
        "name": "list_business_units",
        "description": "Every shop and channel in the workspace as its own business unit, plus the LOAR roll-up of income, cost, profit, and margin. A shop sale is not counted twice.",
        "inputSchema": _schema({}),
        "handler": tool_list_business_units,
    },
    {
        "name": "get_unit_analytics",
        "description": "Daily analytics for one business unit. Each metric says whether it comes from an API, the YouTube Reporting API, a derived formula, or a manual entry.",
        "inputSchema": _schema(
            {"unit_id": {"type": "string", "description": "Unit id, such as youtube, x-loar, or store-chief."}},
            ["unit_id"],
        ),
        "handler": tool_get_unit_analytics,
    },
    {
        "name": "get_unit_pnl",
        "description": "Profit and loss for one business unit: sales, ad revenue, sponsorships, memberships, tips, affiliate, creator payouts, and costs for tools, ads, contractors, and goods.",
        "inputSchema": _schema(
            {"unit_id": {"type": "string", "description": "Unit id, such as youtube or instagram."}},
            ["unit_id"],
        ),
        "handler": tool_get_unit_pnl,
    },
    {
        "name": "get_social_summary",
        "description": "Followers, growth, cadence, and which post drove sales for the workspace. Sample data until the social environment is connected. Nothing is posted.",
        "inputSchema": _schema({}),
        "handler": tool_get_social_summary,
    },
    {
        "name": "list_top_content",
        "description": "Top posts and videos by revenue, then views. Includes watch time when the row is a YouTube video.",
        "inputSchema": _schema({"limit": {"type": "integer", "description": "How many rows. Default 8."}}),
        "handler": tool_list_top_content,
    },
    {
        "name": "build_tracked_link",
        "description": "Build a UTM link and a short code for a product on the LOAR shop or a known marketplace URL. Does not post the link.",
        "inputSchema": _schema(
            {
                "channel": {"type": "string", "description": "Channel id, such as youtube or x-loar."},
                "product": {"type": "string", "description": "Product id, such as mini."},
                "content_id": {"type": "string", "description": "Optional post or video id."},
                "destination": {"type": "string", "description": "shop, or a store id such as cults3d. Defaults to shop."},
            },
            ["channel", "product"],
        ),
        "handler": tool_build_tracked_link,
    },
    {
        "name": "draft_post",
        "description": "Draft a social post for a channel and a product. The draft is not posted.",
        "inputSchema": _schema(
            {
                "channel": {"type": "string", "description": "Channel id, such as youtube or x-loar."},
                "product": {"type": "string", "description": "Product to feature."},
            },
            ["channel", "product"],
        ),
        "handler": tool_draft_post,
    },
    {
        "name": "draft_video_metadata",
        "description": "Draft a YouTube title, description, and Shorts script, plus the weekly content plan. Nothing is uploaded.",
        "inputSchema": _schema(
            {"product": {"type": "string", "description": "Product to feature. Defaults to mini."}},
        ),
        "handler": tool_draft_video_metadata,
    },
    {
        "name": "get_content_calendar",
        "description": "Planned and posted content across channels, with the product each item features. Posting still requires approval.",
        "inputSchema": _schema({}),
        "handler": tool_get_content_calendar,
    },
    {
        "name": "post_content",
        "description": "Ask to publish a post or video. Does not post. Returns a pending approval id. approve_action with confirm true still does not post in demo mode.",
        "inputSchema": _schema(
            {
                "channel": {"type": "string"},
                "title": {"type": "string"},
            },
            ["channel", "title"],
        ),
        "handler": tool_post_content,
    },
]

_HANDLERS = {tool["name"]: tool["handler"] for tool in TOOLS}


def _tool_catalog() -> list[dict]:
    return [
        {"name": tool["name"], "description": tool["description"], "inputSchema": tool["inputSchema"]}
        for tool in TOOLS
    ]


def call_tool(name: str, arguments: dict | None) -> dict:
    handler = _HANDLERS.get(name)
    if handler is None:
        raise ToolError("Unknown tool")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolError("arguments must be an object")
    try:
        result = handler(arguments)
        _record_call(name, "ok")
    except ToolError:
        _record_call(name, "error")
        raise
    except Exception as exc:
        _record_call(name, "error")
        raise ToolError("Tool failed") from exc
    return scrub(result)


def desk_snapshot() -> dict:
    meter = tool_get_leak_meter({"workspace_id": "loar"})
    return {
        "endpoint_path": ENDPOINT_PATH,
        "auth_header": "Authorization: Bearer <STORE_CHIEF_MCP_TOKEN>",
        "stdio": "python3 -m workshop mcp",
        "token_configured": token_ready(),
        "workspace": "loar",
        "leak_line": meter["line"],
        "tools": [{"name": tool["name"], "description": tool["description"]} for tool in TOOLS],
        "calls": recent_calls(),
        "approvals": list_approvals(),
    }


def render_desk_page() -> str:
    snapshot = desk_snapshot()
    payload = json.dumps(snapshot).replace("<", "\\u003c")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Grok Bot MCP · Store Chief</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect fill='%231c1712' width='32' height='32' rx='6'/%3E%3Cpath d='M8 22V10h4.2c2.7 0 4.3 1.4 4.3 3.6 0 2.3-1.6 3.7-4.3 3.7H11.2V22H8zm3.2-7.2h.8c1.2 0 1.8-.6 1.8-1.6s-.6-1.5-1.8-1.5h-.8v3.1zM18 22l3.2-12H25l3.2 12h-3.3l-.5-2.1h-3.6L20.3 22H18zm3.4-4.6h2.5L22.6 13l-1.2 4.4z' fill='%23f3eadc'/%3E%3C/svg%3E">
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600&family=Fraunces:opsz,wght@9..144,560&display=swap">
  <link rel="stylesheet" href="/assets/styles.css">
</head>
<body>
  <header class="top">
    <div>
      <p class="eyebrow">Grok Bot connector</p>
      <h1>Store Chief MCP</h1>
      <p class="aside-note"><a href="/">Back to the desk</a></p>
    </div>
    <div class="meter" aria-live="polite">
      <span>Leak check</span>
      <strong id="leak-count">—</strong>
      <em id="leak-line">secrets leaked: —</em>
    </div>
  </header>
  <div class="layout" style="grid-template-columns: 1fr;">
    <main>
      <section>
        <div class="section-label">Endpoint</div>
        <article class="panel">
          <p>Streamable HTTP. The path is <code id="path">{ENDPOINT_PATH}</code>.</p>
          <p>URL <code id="url"></code></p>
          <p>Header <code>Authorization: Bearer &lt;STORE_CHIEF_MCP_TOKEN&gt;</code> on <code>POST /mcp</code> only. The token does not open this page.</p>
          <p id="token-state"></p>
          <p>Generate it with <code>python3 -c 'import secrets;print(secrets.token_urlsafe(48))'</code> and keep it only in 1Password. It must be at least 32 characters.</p>
          <p>Local stdio: <code>python3 -m workshop mcp</code>. It refuses to start until that token is set.</p>
          <p>Read tools answer over the token. Ledger writes, refunds, and anything that would post, send, or charge stay pending until you confirm them here.</p>
        </article>
      </section>
      <section>
        <div class="section-label">Tools</div>
        <div class="table-wrap"><table id="tools" class="mcp"></table></div>
      </section>
      <section>
        <div class="section-label">Recent calls</div>
        <div class="table-wrap"><table id="calls" class="mcp"></table></div>
      </section>
      <section>
        <div class="section-label">Pending approvals</div>
        <div class="table-wrap"><table id="approvals" class="mcp"></table></div>
      </section>
    </main>
  </div>
  <script>
    const initial = {payload};
    function cell(text, wrap) {{
      const td = document.createElement("td");
      if (wrap) td.className = "wrap";
      td.textContent = text == null ? "" : String(text);
      return td;
    }}
    function head(labels) {{
      const tr = document.createElement("tr");
      labels.forEach((label) => {{
        const th = document.createElement("th");
        th.textContent = label;
        tr.append(th);
      }});
      return tr;
    }}
    function render(data) {{
      const origin = location.origin;
      document.getElementById("url").textContent = origin + data.endpoint_path;
      const line = data.leak_line || "secrets leaked: 0";
      document.getElementById("leak-line").textContent = line;
      const count = line.split(":").pop().trim();
      document.getElementById("leak-count").textContent = count;
      document.getElementById("token-state").textContent = data.token_configured
        ? "Bearer token is configured for POST /mcp only. The value is not shown."
        : "STORE_CHIEF_MCP_TOKEN is missing or shorter than 32 characters. /mcp stays closed. The value is not shown here.";
      const tools = document.getElementById("tools");
      tools.replaceChildren(head(["Tool", "What it does"]));
      (data.tools || []).forEach((tool) => {{
        const tr = document.createElement("tr");
        tr.append(cell(tool.name), cell(tool.description, true));
        tools.append(tr);
      }});
      const calls = document.getElementById("calls");
      calls.replaceChildren(head(["When", "Tool", "Status"]));
      const callRows = data.calls || [];
      if (!callRows.length) {{
        const tr = document.createElement("tr");
        tr.append(cell("No calls yet"));
        calls.append(tr);
      }}
      callRows.forEach((row) => {{
        const tr = document.createElement("tr");
        tr.append(cell(row.at), cell(row.tool), cell(row.status));
        calls.append(tr);
      }});
      const approvals = document.getElementById("approvals");
      approvals.replaceChildren(head(["When", "Action", "Status", "Id", "What would happen", "Confirm"]));
      const approvalRows = data.approvals || [];
      if (!approvalRows.length) {{
        const tr = document.createElement("tr");
        tr.append(cell("No approvals yet"));
        approvals.append(tr);
      }}
      approvalRows.forEach((row) => {{
        const tr = document.createElement("tr");
        const confirm = document.createElement("td");
        if (row.status === "pending" && row.id) {{
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = "Confirm";
          button.addEventListener("click", async () => {{
            button.disabled = true;
            const response = await fetch("/api/mcp/approvals/" + encodeURIComponent(row.id) + "/confirm", {{
              method: "POST",
              headers: {{"Content-Type": "application/json"}},
              body: JSON.stringify({{confirm: true}}),
            }});
            if (response.ok) refresh();
            else button.disabled = false;
          }});
          confirm.append(button);
        }}
        tr.append(cell(row.created), cell(row.action), cell(row.status), cell(row.id), cell(row.summary, true), confirm);
        approvals.append(tr);
      }});
    }}
    render(initial);
    async function refresh() {{
      const response = await fetch("/api/mcp/desk");
      if (response.ok) render(await response.json());
    }}
    setInterval(refresh, 3000);
  </script>
</body>
</html>
"""


def _rpc_result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _rpc_error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": scrub_text(message)}}


def dispatch(message: Any) -> Any:
    if isinstance(message, list):
        if not message or len(message) > 20:
            return _rpc_error(None, -32600, "Invalid Request")
        replies = []
        for item in message:
            reply = dispatch(item)
            if reply is not None:
                replies.append(reply)
        return replies or None
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _rpc_error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid Request")
    method = message.get("method")
    if not isinstance(method, str):
        return _rpc_error(message.get("id"), -32600, "Invalid Request")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _rpc_error(message.get("id"), -32602, "Invalid params")
    if "id" not in message:
        return None
    msg_id = message.get("id")
    if method == "initialize":
        requested = str(params.get("protocolVersion") or DEFAULT_PROTOCOL)
        version = requested if requested in PROTOCOL_VERSIONS else DEFAULT_PROTOCOL
        return _rpc_result(
            msg_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": (
                    "Store Chief for the LOAR workspace. Read tools answer from the ledger. "
                    "draft_listing, draft_reply, and create_product_draft stay drafts. "
                    "publish_product, issue_refund, send_reply, post_listing, post_content, "
                    "add_manual_entry, and import_csv return a pending approval. "
                    "The machine token cannot approve them. The signed-in desk confirms."
                ),
            },
        )
    if method == "ping":
        return _rpc_result(msg_id, {})
    if method == "tools/list":
        return _rpc_result(msg_id, {"tools": _tool_catalog()})
    if method == "resources/list":
        return _rpc_result(msg_id, {"resources": []})
    if method == "prompts/list":
        return _rpc_result(msg_id, {"prompts": []})
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str):
            return _rpc_error(msg_id, -32602, "Invalid params")
        try:
            result = call_tool(name, params.get("arguments") or {})
        except ToolError as exc:
            text = scrub_text(str(exc)) or "Tool failed"
            return _rpc_result(msg_id, {"content": [{"type": "text", "text": text}], "isError": True})
        text = json.dumps(result)
        return _rpc_result(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
    return _rpc_error(msg_id, -32601, "Method not found")


def _bearer(header: str) -> str:
    if not header:
        return ""
    scheme, _, rest = header.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return rest.strip()


def authorized(headers) -> bool:
    """True only for a configured token of at least 32 characters.

    Both sides are hashed first so compare_digest always sees equal lengths.
    A missing or short token never matches, including a copy of itself.
    """
    expected = _token()
    presented = _bearer(headers.get("Authorization") if headers else "")
    if len(expected) < _MIN_TOKEN:
        return False
    return hmac.compare_digest(
        hashlib.sha256(presented.encode()).digest(),
        hashlib.sha256(expected.encode()).digest(),
    )


def _session_ok(headers) -> bool:
    sent = (headers.get("Mcp-Session-Id") if headers else "") or ""
    if not sent:
        return True
    with _lock:
        return sent in _sessions


def _new_session(version: str) -> str:
    session_id = secrets.token_urlsafe(18)
    with _lock:
        _sessions[session_id] = version
        if len(_sessions) > 100:
            for key in list(_sessions)[:20]:
                _sessions.pop(key, None)
    return session_id


def handle_http(method: str, raw: bytes, headers) -> tuple[int, list[tuple[str, str]], bytes]:
    """Return status, extra headers, and body. The token is never copied into the body."""
    extra: list[tuple[str, str]] = [
        ("Access-Control-Expose-Headers", "Mcp-Session-Id, MCP-Protocol-Version"),
    ]
    if method == "OPTIONS":
        return 204, extra, b""
    if not authorized(headers):
        body = json.dumps(_rpc_error(None, -32001, "Unauthorized")).encode()
        extra.append(("WWW-Authenticate", 'Bearer realm="store-chief"'))
        return 401, extra, body
    version = (headers.get("MCP-Protocol-Version") if headers else "") or ""
    if version and version not in PROTOCOL_VERSIONS:
        body = json.dumps(_rpc_error(None, -32600, "Unsupported protocol version")).encode()
        return 400, extra, body
    if method != "POST":
        extra.append(("Allow", "POST"))
        return 405, extra, b""
    if not _session_ok(headers):
        body = json.dumps(_rpc_error(None, -32001, "Session not found")).encode()
        return 404, extra, body
    accept = (headers.get("Accept") if headers else "") or ""
    if accept and "application/json" not in accept and "text/event-stream" not in accept and "*/*" not in accept:
        return 406, extra, b""
    try:
        message = json.loads(raw.decode("utf-8") if raw else "")
    except (UnicodeDecodeError, json.JSONDecodeError):
        body = json.dumps(_rpc_error(None, -32700, "Parse error")).encode()
        return 400, extra, body
    reply = dispatch(message)
    if reply is None:
        return 202, extra, b""
    if isinstance(message, dict) and message.get("method") == "initialize" and isinstance(reply, dict):
        negotiated = (reply.get("result") or {}).get("protocolVersion") or DEFAULT_PROTOCOL
        extra.append(("Mcp-Session-Id", _new_session(negotiated)))
        extra.append(("MCP-Protocol-Version", negotiated))
    elif version:
        extra.append(("MCP-Protocol-Version", version))
    encoded = json.dumps(reply, separators=(",", ":")).encode()
    use_sse = "text/event-stream" in accept
    if use_sse:
        sse = b"event: message\ndata: " + encoded + b"\n\n"
        extra.append(("Content-Type", "text/event-stream"))
        extra.append(("Cache-Control", "no-cache, no-store"))
        extra.append(("X-Accel-Buffering", "no"))
        return 200, extra, sse
    extra.append(("Content-Type", "application/json"))
    return 200, extra, encoded


def serve_stdio() -> None:
    """Newline-delimited JSON-RPC, plus LSP-style Content-Length frames."""
    if not token_ready():
        sys.stderr.write(
            "STORE_CHIEF_MCP_TOKEN is missing or shorter than 32 characters. "
            "Generate one with python3 -c 'import secrets;print(secrets.token_urlsafe(48))' "
            "and keep it only in 1Password.\n"
        )
        raise SystemExit(1)
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        line = stdin.readline()
        if not line:
            return
        try:
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":", 1)[1].strip())
                if length < 0 or length > 262144:
                    reply = _rpc_error(None, -32700, "Parse error")
                    _write_line(stdout, reply)
                    continue
                while True:
                    extra = stdin.readline()
                    if extra in (b"\r\n", b"\n", b""):
                        break
                raw = stdin.read(length)
                message = json.loads(raw.decode("utf-8"))
                reply = dispatch(message)
                if reply is not None:
                    _write_frame(stdout, reply)
                continue
            stripped = line.strip()
            if not stripped:
                continue
            message = json.loads(stripped.decode("utf-8"))
            reply = dispatch(message)
            if reply is not None:
                _write_line(stdout, reply)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            _write_line(stdout, _rpc_error(None, -32700, "Parse error"))


def _write_line(stdout, reply: dict) -> None:
    stdout.write(json.dumps(reply, separators=(",", ":")).encode() + b"\n")
    stdout.flush()


def _write_frame(stdout, reply: dict) -> None:
    raw = json.dumps(reply, separators=(",", ":")).encode()
    stdout.write(f"Content-Length: {len(raw)}\r\n\r\n".encode() + raw)
    stdout.flush()
