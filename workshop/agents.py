"""Specialist handlers. They run inside a subprocess and can see only their own env."""

from __future__ import annotations

import os
from pathlib import Path

from workshop.brief import audience_line, demand_score, demand_summary, parse_brief
from workshop.catalog import load_catalog
from workshop.config import MARGIN_FLOOR
from workshop.llm import demo_complete, complete_live, provider_settings
from workshop.pricing import decide, select_candidates
from workshop.storefront import write_ops, write_shop


class AgentFailure(RuntimeError):
    pass


def handle_chief(request: dict) -> tuple[dict, str]:
    task = request.get("task")
    payload = request.get("payload") or {}
    if task == "plan":
        summary = (
            f"Plan for “{payload.get('brief', '')}”: read demand, source the catalog, "
            "price against a 30% margin floor, build the store, then write the launch checklist."
        )
        return {"steps": ["demand", "sourcing", "pricing", "resolve", "builder", "ops"], "summary": summary}, summary
    if task == "signoff":
        statement = str(payload.get("statement") or "")
        return {"statement": statement}, statement
    raise AgentFailure("Chief task was not recognized")


def handle_demand(request: dict) -> tuple[dict, str]:
    parsed = parse_brief(str(request.get("brief") or ""))
    score = demand_score(parsed)
    result = {
        **parsed,
        "demand_score": score,
        "audience": audience_line(parsed),
        "summary": demand_summary(parsed, score),
        "credential_present": bool(os.environ.get("MARKET_DATA_API_KEY")),
    }
    return result, result["summary"]


def handle_sourcing(request: dict) -> tuple[dict, str]:
    context = request.get("context") or {}
    source = os.environ.get("CATALOG_SOURCE", "auto")
    products, label = load_catalog(
        source,
        api_key=os.environ.get("CATALOG_API_KEY"),
        shopify_domain=os.environ.get("SHOPIFY_STORE_DOMAIN"),
        shopify_token=os.environ.get("SHOPIFY_ADMIN_TOKEN"),
    )
    candidates = select_candidates(
        products,
        list(context.get("keywords") or []),
        list(context.get("categories") or []),
        context.get("price_cap"),
    )
    result = {
        "catalog_source": label,
        "catalog_count": len(products),
        "candidates": candidates,
        "credential_present": bool(os.environ.get("CATALOG_API_KEY")),
        "shopify_credential_present": bool(os.environ.get("SHOPIFY_ADMIN_TOKEN")),
    }
    log = f"Scored {len(products)} products from {label}. {len(candidates)} candidates moved forward."
    return result, log


def handle_pricing(request: dict) -> tuple[dict, str]:
    context = request.get("context") or {}
    decisions = [decide(product, context.get("price_cap")) for product in context.get("candidates") or []]
    present = bool(os.environ.get("COMPETITOR_API_KEY"))
    conflicts = sum(1 for decision in decisions if decision["action"] != "accept")
    result = {
        "decisions": decisions,
        "credential_present": present,
        "margin_floor": MARGIN_FLOOR,
        "feed": "local price model",
    }
    log = (
        f"Priced {len(decisions)} candidates against a local competitor model. "
        f"{conflicts} need a chief decision. Competitor credential present: {str(present).lower()}."
    )
    return result, log


def handle_gateway(request: dict) -> tuple[dict, str]:
    task = str(request.get("task") or "")
    payload = request.get("payload") or {}
    mode = os.environ.get("WORKSHOP_MODE", "demo")
    if mode != "live":
        return demo_complete(task, payload), f"Drafted {task.replace('_', ' ')} from fixtures."
    base_url, model = provider_settings()
    try:
        result = complete_live(task, payload, os.environ.get("XAI_API_KEY", ""), base_url, model)
    except Exception as exc:
        # The message is a status code or type name, never the key.
        result = demo_complete(task, payload)
        result["fallback"] = True
        reason = str(exc)[:160]
        result["fallback_reason"] = reason
        return result, f"Model call failed ({reason}). Used the local draft."
    return result, f"Drafted {task.replace('_', ' ')} with {model}."


def _output_dir() -> Path:
    raw = os.environ.get("WORKSHOP_OUTPUT_DIR", "")
    path = Path(raw).resolve()
    if not raw or not path.is_dir():
        raise AgentFailure("WORKSHOP_OUTPUT_DIR is not a directory")
    return path


def _brand(payload: dict) -> dict | None:
    if payload.get("brand_id") != "loar":
        return None
    from workshop.stores import load_brand

    return load_brand()


def handle_builder(request: dict) -> tuple[dict, str]:
    payload = request.get("payload") or {}
    pages = write_shop(
        _output_dir(),
        run_id=str(payload.get("run_id") or ""),
        headline=str(payload.get("headline") or "The workshop edit"),
        subhead=str(payload.get("subhead") or ""),
        products=list(payload.get("products") or []),
        brand=_brand(payload),
    )
    return {"pages": pages, "index": "index.html"}, f"Wrote the static store ({pages} pages)."


def _sample_order(products: list[dict]) -> dict:
    order = {
        "id": "WO-1001",
        "status": "Waiting on assortment",
        "disclaimer": "Sample order for the launch rehearsal. Not a customer record.",
        "steps": [
            {"label": "Received", "state": "wait"},
            {"label": "Packing", "state": "wait"},
            {"label": "Ready to ship", "state": "wait"},
        ],
        "line": None,
    }
    if not products:
        return order
    first = products[0]
    order["status"] = "Packing"
    order["steps"] = [
        {"label": "Received", "state": "done"},
        {"label": "Packing", "state": "now"},
        {"label": "Ready to ship", "state": "wait"},
    ]
    order["line"] = {"title": first.get("title"), "qty": 1, "price": first.get("final_price")}
    return order


def _checklist(payload: dict, store_ready: bool) -> list[dict]:
    accepted = payload.get("accepted_count") or 0
    webhook = bool(os.environ.get("ORDER_WEBHOOK_SECRET"))
    return [
        {
            "id": "assortment",
            "label": "At least one SKU cleared the margin floor",
            "ready": accepted > 0,
            "detail": f"{accepted} on the rack",
        },
        {
            "id": "conflicts",
            "label": "Price and margin conflicts have a chief decision",
            "ready": True,
            "detail": "Accept, hold at the floor, or exclude.",
        },
        {
            "id": "store",
            "label": "Static storefront written with product pages and a cart",
            "ready": store_ready,
            "detail": "index.html, product pages, cart.html",
        },
        {
            "id": "copy",
            "label": "Customer-facing copy attached without invented specs",
            "ready": bool(payload.get("headline")),
            "detail": "Copy is grounded in the catalog text.",
        },
        {
            "id": "webhook",
            "label": "ORDER_WEBHOOK_SECRET granted to the ops agent",
            "ready": webhook,
            "detail": "The checklist records the grant, not the value.",
        },
    ]


def _store_checklist(payload: dict, base: list[dict]) -> list[dict]:
    items = list(base)
    if payload.get("store_id") or payload.get("brand_id") == "loar":
        items.append(
        {
            "id": "posted",
            "label": "Posted to the platform",
            "ready": False,
            "detail": "Draft only. The desk does not sign in or upload.",
        }
    )
    if not payload.get("store_id"):
        return items
    for index, blocker in enumerate(payload.get("blockers") or []):
        items.append(
            {
                "id": f"blocker-{index}",
                "label": str(blocker),
                "ready": False,
                "detail": "From the store record.",
            }
        )
    return items


def handle_ops(request: dict) -> tuple[dict, str]:
    payload = request.get("payload") or {}
    dest = _output_dir()
    store_ready = (dest / "index.html").is_file() and (dest / "cart.html").is_file()
    checklist = _store_checklist(payload, _checklist(payload, store_ready))
    order = _sample_order(list(payload.get("products") or []))
    write_ops(dest, run_id=str(payload.get("run_id") or ""), order=order, checklist=checklist, brand=_brand(payload))
    ready = sum(1 for item in checklist if item["ready"])
    result = {"checklist": checklist, "order": order, "credential_present": bool(os.environ.get("ORDER_WEBHOOK_SECRET"))}
    return result, f"Launch checklist {ready}/{len(checklist)} ready. Sample order {order['id']} is {order['status'].lower()}."


def handle_payments(request: dict) -> tuple[dict, str]:
    from workshop.payments import handle_payments as _payments

    return _payments(request)


HANDLERS = {
    "chief": handle_chief,
    "demand": handle_demand,
    "sourcing": handle_sourcing,
    "pricing": handle_pricing,
    "builder": handle_builder,
    "ops": handle_ops,
    "payments": handle_payments,
    "model-gateway": handle_gateway,
}
