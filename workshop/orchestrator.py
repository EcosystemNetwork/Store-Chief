"""The chief of staff. Plans the work, delegates, and keeps the margin floor."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

from workshop.brief import clean_brief
from workshop.config import MARGIN_FLOOR, POLICY, project_root, runs_root
from workshop.leakcheck import find_leaks, leak_line, redact
from workshop.llm import DEFAULT_BASE_URL, DEFAULT_MODEL
from workshop.listings import draft_listing, research_summary
from workshop.pricing import assortment_note
from workshop.secrets import SecretError, Vault, child_env, load_vault
from workshop.stores import StoreError, get_store, load_brand, load_catalog as load_loar_catalog


class DeskError(RuntimeError):
    pass


def _public_product(product: dict, decision: dict, blurb: str) -> dict:
    return {
        "id": str(product["id"]),
        "title": product["title"],
        "category": product["category"],
        "description": product.get("description") or "",
        "image": product.get("image") or "",
        "rating": product.get("rating") or 0,
        "rating_count": product.get("rating_count") or 0,
        "price": decision["list_price"],
        "list_price": decision["list_price"],
        "final_price": decision["final_price"],
        "action": decision["action"],
        "reason": decision["reason"],
        "blurb": blurb,
    }


def _invoke(agent: str, body: dict, vault: Vault, extra: dict[str, str], timeout: int = 40) -> tuple[str, str, dict]:
    env = child_env(agent, vault, extra)
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "workshop.worker"],
            input=json.dumps(body),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            cwd=str(project_root()),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise DeskError(f"{agent} timed out") from exc
    except OSError as exc:
        raise DeskError(f"{agent} could not start ({type(exc).__name__})") from exc
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    try:
        parsed = json.loads(stdout) if stdout.strip() else {}
    except json.JSONDecodeError:
        parsed = {"ok": False, "error": "Agent output was not JSON", "secrets_seen": []}
    if not isinstance(parsed, dict):
        parsed = {"ok": False, "error": "Agent output was not an object", "secrets_seen": []}
    return stdout, stderr, parsed


def _matrix(vault: Vault, seen_by: dict[str, list[str]]) -> list[dict]:
    rows = []
    for agent, names in POLICY.items():
        rows.append(
            {
                "agent": agent,
                "granted": list(names),
                "provisioned": vault.granted_names(agent),
                "seen": seen_by.get(agent, []),
            }
        )
    return rows


def _covered(vault: Vault) -> dict[str, str]:
    """Values to scan and redact.

    The live MCP token stays in the parent process for the bearer check. It is
    not copied into another agent's environment. The demo sentinel is kept too,
    under a second key, so a leaked sentinel still counts.
    """
    values = dict(vault.values)
    token = (os.environ.get("STORE_CHIEF_MCP_TOKEN") or "").strip()
    if not token:
        return values
    sentinel = values.get("STORE_CHIEF_MCP_TOKEN")
    values["STORE_CHIEF_MCP_TOKEN"] = token
    if sentinel and sentinel != token:
        values["STORE_CHIEF_MCP_SENTINEL"] = sentinel
    return values


def _scan(tagged: list[tuple[str, str]], store_dir: Path, values: dict[str, str]) -> list[dict]:
    blobs = list(tagged)
    if store_dir.exists():
        for path in store_dir.rglob("*"):
            if path.is_file() and path.stat().st_size < 1_000_000:
                blobs.append(("storefront", path.read_text(encoding="utf-8", errors="replace")))
    return find_leaks(blobs, values)


def _redact_tree(store_dir: Path, values: dict[str, str]) -> None:
    if not store_dir.exists():
        return
    for path in store_dir.rglob("*"):
        if not path.is_file() or path.stat().st_size >= 1_000_000:
            continue
        original = path.read_text(encoding="utf-8", errors="replace")
        cleaned = redact(original, values)
        if cleaned != original:
            path.write_text(cleaned, encoding="utf-8")


def execute(
    brief: str,
    mode: str = "demo",
    *,
    catalog_source: str | None = None,
    on_event=None,
    runs_dir: Path | None = None,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    run_id: str | None = None,
    store_id: str | None = None,
) -> dict:
    text = clean_brief(brief)
    chosen_mode = "live" if mode == "live" else "demo"
    store = None
    if store_id:
        try:
            store = get_store(store_id)
        except StoreError as exc:
            raise ValueError(f"Unknown store {store_id}") from exc
    source = catalog_source or os.environ.get("CATALOG_SOURCE", "auto")
    if store or "loar" in text.lower():
        source = "loar"
    if source not in {"auto", "fixture", "fakestore", "shopify", "loar"}:
        source = "auto"
    vault = load_vault(chosen_mode)
    covered = _covered(vault)
    if not run_id or not re.fullmatch(r"[a-f0-9]{32}", run_id):
        run_id = uuid.uuid4().hex
    root = (runs_dir or runs_root()).resolve()
    run_dir = root / run_id
    store_dir = run_dir / "store"
    store_dir.mkdir(parents=True, exist_ok=True)

    events: list[dict] = []
    tagged: list[tuple[str, str]] = []
    seen_by: dict[str, list[str]] = {agent: [] for agent in POLICY}
    base_extra = {"WORKSHOP_MODE": chosen_mode, "CATALOG_SOURCE": source}

    def emit(agent: str, message: str) -> None:
        event = {"agent": agent, "message": redact(message, covered), "secrets": list(POLICY.get(agent, ()))}
        events.append(event)
        if on_event:
            on_event(dict(event))

    def spawn(agent: str, body: dict, extra: dict[str, str] | None = None, timeout: int = 40) -> dict:
        merged = dict(base_extra)
        if extra:
            merged.update(extra)
        stdout, stderr, parsed = _invoke(agent, body, vault, merged, timeout=timeout)
        tagged.append((agent, stdout))
        tagged.append((agent, stderr))
        seen = [name for name in parsed.get("secrets_seen") or [] if isinstance(name, str)]
        unexpected = sorted(set(seen) - set(POLICY[agent]))
        seen_by[agent] = sorted(set(seen_by[agent]) | set(seen))
        if unexpected:
            raise DeskError("An agent observed a secret outside its policy: " + ", ".join(unexpected))
        if not parsed.get("ok"):
            raise DeskError(redact(str(parsed.get("error") or f"{agent} failed"), covered))
        log = str(parsed.get("log") or "")
        if log:
            emit(agent, log)
        return parsed.get("result") or {}

    demand: dict = {}
    catalog: dict = {}
    conflicts: list[dict] = []
    accepted: list[dict] = []
    note = ""
    listing = None
    headline = text[:1].upper() + text[1:]
    subhead = ""
    checklist: list[dict] = []
    signoff = ""
    order_id = ""
    error = None
    model_note = None

    try:
        spawn("chief", {"agent": "chief", "task": "plan", "brief": text, "payload": {"brief": text}})

        demand = spawn("demand", {"agent": "demand", "brief": text})
        gateway_extra = {
            "LLM_BASE_URL": llm_base_url or os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL),
            "LLM_MODEL": llm_model or os.environ.get("LLM_MODEL", DEFAULT_MODEL),
        }
        model_demand = spawn(
            "model-gateway",
            {
                "agent": "model-gateway",
                "task": "demand",
                "payload": {
                    "brief": text,
                    "price_cap": demand.get("price_cap"),
                    "keywords": demand.get("keywords"),
                    "audience": demand.get("audience"),
                    "summary": demand.get("summary"),
                    "demand_score": demand.get("demand_score"),
                },
            },
            extra=gateway_extra,
            timeout=45,
        )
        if chosen_mode == "live" and model_demand.get("summary") and not model_demand.get("fallback"):
            model_note = model_demand["summary"]
            demand["audience"] = model_demand.get("audience") or demand.get("audience")
            demand["model_note"] = model_note
        if source == "loar":
            brand = load_brand()
            demand["audience"] = brand["audience"]
            if store:
                demand["summary"] = research_summary(store, brand)
            else:
                demand["summary"] = f"{brand['niche']} Customers are {brand['audience']} {brand['sell_block']}"

        sourcing_extra = {}
        domain = os.environ.get("SHOPIFY_STORE_DOMAIN", "").strip()
        if domain:
            sourcing_extra["SHOPIFY_STORE_DOMAIN"] = domain
        sourced = spawn(
            "sourcing",
            {
                "agent": "sourcing",
                "context": {
                    "keywords": demand.get("keywords") or [],
                    "categories": demand.get("categories") or [],
                    "price_cap": demand.get("price_cap"),
                },
            },
            extra=sourcing_extra,
            timeout=30,
        )
        catalog = {
            "source": sourced.get("catalog_source"),
            "count": sourced.get("catalog_count"),
            "credential_present": sourced.get("credential_present"),
        }
        candidates = sourced.get("candidates") or []
        if store:
            wanted = str(store.get("sku_id") or "")
            if wanted:
                narrowed = [item for item in candidates if str(item["id"]) == wanted]
                if not narrowed:
                    narrowed = [item for item in load_loar_catalog() if str(item["id"]) == wanted]
                candidates = narrowed
            else:
                candidates = []
        priced = spawn(
            "pricing",
            {"agent": "pricing", "context": {"candidates": candidates, "price_cap": demand.get("price_cap")}},
        )
        by_id = {str(item["id"]): item for item in priced.get("decisions") or []}
        for candidate in candidates:
            decision = by_id.get(str(candidate["id"]))
            if not decision:
                continue
            if decision["action"] != "accept":
                conflicts.append(decision)
            if decision["action"] in {"accept", "hold_floor"} and decision.get("final_price") is not None:
                accepted.append(_public_product(candidate, decision, ""))
        accepted.sort(key=lambda product: float(product.get("rating") or 0), reverse=True)
        note = assortment_note(
            accepted,
            list(demand.get("keywords") or []),
            list(demand.get("categories") or []),
            demand.get("price_cap"),
        )
        held = sum(1 for item in conflicts if item["action"] == "hold_floor")
        excluded = sum(1 for item in conflicts if item["action"] == "exclude")
        if source == "loar":
            listing = draft_listing(store) if store else None
            if listing:
                note = listing["warning"]
            elif source == "loar":
                note = load_brand()["sell_block"]
            emit("chief", f"Draft desk for LOAR. {len(accepted)} draft files on the preview. Nothing was posted. {note}")
        else:
            emit(
                "chief",
                f"Resolved pricing against a {int(MARGIN_FLOOR * 100)}% margin floor. "
                f"{len(accepted)} products on the rack, {held} held at the floor, {excluded} turned away. {note}",
            )

        copy = spawn(
            "model-gateway",
            {
                "agent": "model-gateway",
                "task": "store_copy",
                "payload": {
                    "brief": text,
                    "note": note,
                    "products": [
                        {
                            "id": product["id"],
                            "title": product["title"],
                            "category": product["category"],
                            "description": product["description"],
                            "final_price": product["final_price"],
                        }
                        for product in accepted
                    ],
                },
            },
            extra=gateway_extra,
            timeout=45,
        )
        headline = str(copy.get("headline") or headline)
        # The assortment note is the subhead so the store cannot contradict the research.
        subhead = note
        if store and listing and listing.get("title"):
            headline = listing["title"]
            subhead = listing["warning"]
        elif store and listing:
            headline = f"Do not publish on {store['platform']}"
            subhead = listing["warning"]
        elif source == "loar":
            brand = load_brand()
            headline = brand["tagline"]
            subhead = f"{brand['niche']} {brand['sell_block']}"
        blurbs = copy.get("blurbs") or {}
        for product in accepted:
            product["blurb"] = str(blurbs.get(product["id"]) or product.get("description") or product["title"])
        brand_id = "loar" if source == "loar" else ""
        shop_payload = {
            "run_id": run_id,
            "headline": headline,
            "subhead": subhead,
            "products": accepted,
            "brand_id": brand_id,
        }
        spawn("builder", {"agent": "builder", "payload": shop_payload}, extra={"WORKSHOP_OUTPUT_DIR": str(store_dir)})
        ops = spawn(
            "ops",
            {
                "agent": "ops",
                "payload": {
                    "run_id": run_id,
                    "headline": headline,
                    "accepted_count": len(accepted),
                    "products": [
                        {"title": product["title"], "final_price": product["final_price"]} for product in accepted[:1]
                    ],
                    "brand_id": brand_id,
                    "store_id": store["id"] if store else "",
                    "blockers": list(store.get("blockers") or []) if store else [],
                },
            },
            extra={"WORKSHOP_OUTPUT_DIR": str(store_dir)},
        )
        checklist = ops.get("checklist") or []
        order_id = (ops.get("order") or {}).get("id") or ""
    except (DeskError, SecretError, ValueError, OSError) as exc:
        error = redact(str(exc), covered)[:300]
        emit("chief", error or "The desk stopped.")

    leaks = _scan(tagged, store_dir, covered)
    count = len(leaks)
    line = leak_line(count)
    if error is None:
        signoff_text = (
            f"Launch desk for “{text}”. {len(accepted)} products on the rack, "
            f"{sum(1 for item in conflicts if item['action'] == 'hold_floor')} prices held at the margin floor, "
            f"{sum(1 for item in conflicts if item['action'] == 'exclude')} SKUs turned away. {note} {line}."
        )
        before = len(tagged)
        try:
            signed = spawn("chief", {"agent": "chief", "task": "signoff", "payload": {"statement": signoff_text}})
            signoff = str(signed.get("statement") or signoff_text)
        except (DeskError, SecretError, ValueError, OSError) as exc:
            signoff = signoff_text
            error = redact(str(exc), covered)[:300]
        extra_leaks = find_leaks(tagged[before:], covered)
        known = {item["name"] for item in leaks}
        for item in extra_leaks:
            if item["name"] not in known:
                leaks.append(item)
                known.add(item["name"])
        count = len(leaks)
        final_line = leak_line(count)
        if final_line != line:
            signoff = signoff.replace(line, final_line)
            line = final_line
    _redact_tree(store_dir, covered)
    emit("leak-check", line)

    public_accepted = []
    for product in accepted:
        public_accepted.append({key: value for key, value in product.items() if key != "description"})

    report = {
        "id": run_id,
        "brief": text,
        "mode": chosen_mode,
        "status": "error" if error else "done",
        "error": error,
        "secret_source": vault.source,
        "secret_notes": vault.notes,
        "margin_floor": MARGIN_FLOOR,
        "events": events,
        "matrix": _matrix(vault, seen_by),
        "demand": {
            "audience": demand.get("audience"),
            "summary": demand.get("summary"),
            "model_note": model_note,
            "demand_score": demand.get("demand_score"),
            "keywords": demand.get("keywords") or [],
            "categories": demand.get("categories") or [],
            "price_cap": demand.get("price_cap"),
            "credential_present": demand.get("credential_present", False),
        },
        "catalog": catalog,
        "conflicts": conflicts,
        "accepted": public_accepted,
        "note": note,
        "copy": {"headline": headline, "subhead": subhead},
        "checklist": checklist,
        "signoff": signoff,
        "sample_order_id": order_id,
        "loar_store": None
        if not store
        else {
            "id": store["id"],
            "platform": store["platform"],
            "status": store["status"],
            "blockers": list(store.get("blockers") or []),
        },
        "listing": listing,
        "leak": {"secrets_leaked": count, "line": line, "findings": leaks},
        "leak_line": line,
        "store_path": f"/runs/{run_id}/store/index.html",
        "store_dir": str(store_dir),
    }
    serial = redact(json.dumps(report, indent=2), covered)
    (run_dir / "report.json").write_text(serial, encoding="utf-8")
    return json.loads(serial)
