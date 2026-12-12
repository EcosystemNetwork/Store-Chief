"""Workspace, then brand, then business units.

A brand sums one audience number, one engagement number, and one revenue
number from each unit. The source of each number stays visible. LOAR is the
demo brand. Sample Press exists only so two brands can be compared.
"""

from __future__ import annotations

from workshop.ledger import query
from workshop.social import top_content
from workshop.units import _dollars, _pnl_map, _snapshots, ensure_units, list_business_units

BRANDS = {
    "loar": {
        "id": "loar",
        "name": "LOAR",
        "workspace_id": "loar",
        "blurb": "The demo brand. Every LOAR channel and shop rolls up here.",
    },
    "sample-press": {
        "id": "sample-press",
        "name": "Sample Press",
        "workspace_id": "loar",
        "blurb": "A second sample brand for comparison. Not a connected shop.",
    },
}

_AUDIENCE_API = {
    "youtube",
    "x-loar",
    "x-bags",
    "tiktok",
    "instagram",
    "facebook",
    "pinterest",
    "discord",
}
_VIEWS_API = {"youtube", "tiktok", "instagram", "pinterest"}


def list_brands(workspace_id: str = "loar") -> list[dict]:
    return [dict(brand) for brand in BRANDS.values() if brand["workspace_id"] == workspace_id]


def _brand(brand_id: str, workspace_id: str) -> dict:
    brand = BRANDS.get(brand_id)
    if brand is None or brand["workspace_id"] != workspace_id:
        raise KeyError(brand_id)
    return dict(brand)


def _in_range(day: str, since: str | None, until: str | None) -> bool:
    if since and day < since:
        return False
    if until and day > until:
        return False
    return True


def _interactions(row: dict) -> int:
    rate = row.get("engagement")
    if rate is None:
        return 0
    base = row.get("impressions") or row.get("views") or 0
    return int(round(float(rate) * float(base)))


def _normalize(unit: dict, snaps: list[dict], pnl: dict) -> dict:
    counted = [row for row in snaps if row.get("subscribers") is not None]
    audience = int(counted[-1]["subscribers"]) if counted else 0
    growth = int(counted[-1]["subscribers"]) - int(counted[0]["subscribers"]) if len(counted) > 1 else 0
    views = sum(int(row.get("views") or 0) for row in snaps)
    engagement = sum(_interactions(row) for row in snaps)
    audience_source = "api" if unit["id"] in _AUDIENCE_API and audience else ("manual" if audience else "none")
    if unit["id"] == "sample-notes":
        audience_source = "manual"
    views_source = "api" if unit["id"] in _VIEWS_API and views else ("manual" if views else "none")
    if unit["id"] == "sample-notes" and views:
        views_source = "manual"
    engagement_source = "derived" if engagement else "none"
    revenue = round(float(pnl.get("income") or 0), 2)
    return {
        "id": unit["id"],
        "name": unit["name"],
        "kind": unit["kind"],
        "platform": unit["platform"],
        "brand_id": unit.get("brand_id") or "loar",
        "audience": audience,
        "audience_growth": growth if counted else unit.get("audience_growth"),
        "audience_source": audience_source,
        "views": views,
        "views_source": views_source,
        "engagement": engagement,
        "engagement_source": engagement_source,
        "revenue": revenue,
        "revenue_source": unit.get("source") or "manual",
        "income": revenue,
        "costs": round(float(pnl.get("costs") or 0), 2),
        "profit": round(float(pnl.get("profit") or (revenue - float(pnl.get("costs") or 0))), 2),
        "margin": pnl.get("margin"),
        "orders": int(pnl.get("orders") or 0),
        "source": unit.get("source"),
        "influenced_sales": pnl.get("influenced_sales", 0),
    }


def _pnl_for_range(path, workspace_id: str, since: str | None, until: str | None) -> dict:
    return _pnl_map(path, workspace_id, since, until)


def _units(path, workspace_id: str, brand_id: str, since: str | None, until: str | None) -> list[dict]:
    ensure_units(path, workspace_id)
    board = [unit for unit in list_business_units(path, workspace_id)["units"] if unit.get("brand_id") == brand_id]
    snaps = [
        row
        for row in _snapshots(path, workspace_id)
        if _in_range(row["day"], since, until)
    ]
    by_unit: dict[str, list] = {}
    for row in snaps:
        by_unit.setdefault(row["unit_id"], []).append(row)
    pnl = _pnl_for_range(path, workspace_id, since, until)
    normalized = []
    for unit in board:
        bucket = pnl.get(unit["id"]) or {"income": 0.0, "costs": 0.0, "profit": 0.0, "margin": None, "orders": 0, "influenced_sales": 0.0}
        if since or until:
            unit = dict(unit)
            unit["income"] = bucket.get("income", 0.0)
            unit["costs"] = bucket.get("costs", 0.0)
            unit["profit"] = bucket.get("profit", round(unit["income"] - unit["costs"], 2))
            unit["margin"] = bucket.get("margin")
        normalized.append(_normalize(unit, by_unit.get(unit["id"], []), bucket))
    return normalized


def _breakdown(units: list[dict], field: str, source_field: str) -> list[dict]:
    rows = []
    for unit in units:
        rows.append(
            {
                "unit_id": unit["id"],
                "name": unit["name"],
                "platform": unit["platform"],
                "value": unit[field],
                "source": unit[source_field],
            }
        )
    rows.sort(key=lambda item: item["value"] or 0, reverse=True)
    return rows


def _series(path, workspace_id: str, unit_ids: set[str], since: str | None, until: str | None) -> list[dict]:
    rows = query(path, workspace_id=workspace_id, since=since, until=until, limit=500)
    snaps = [
        row
        for row in _snapshots(path, workspace_id)
        if row["unit_id"] in unit_ids and _in_range(row["day"], since, until)
    ]
    days = sorted({(row["timestamp"] or "")[:10] for row in rows if len((row["timestamp"] or "")[:10]) == 10} | {row["day"] for row in snaps})
    from workshop.units import _money

    series = []
    last_audience: dict[str, int] = {}
    for day in days:
        income = 0.0
        costs = 0.0
        orders = 0
        views = 0
        for row in rows:
            if (row["timestamp"] or "")[:10] != day or row["store_id"] not in unit_ids:
                continue
            gained, spent = _money(row)
            income += gained
            costs += spent
            if row["type"] == "sale":
                orders += 1
        for snap in snaps:
            if snap["day"] != day:
                continue
            views += int(snap.get("views") or 0)
            if snap.get("subscribers") is not None:
                last_audience[snap["unit_id"]] = int(snap["subscribers"])
        series.append(
            {
                "day": day,
                "income": round(income, 2),
                "profit": round(income - costs, 2),
                "views": views,
                "orders": orders,
                "audience": sum(last_audience.values()),
            }
        )
    return series


def _products(path, workspace_id: str, unit_ids: set[str], since: str | None, until: str | None) -> list[dict]:
    rows = query(path, workspace_id=workspace_id, since=since, until=until, kind="sale", limit=500)
    buckets: dict[str, dict] = {}
    for row in rows:
        if row["store_id"] not in unit_ids:
            continue
        title = row["title"] or row["store_id"]
        bucket = buckets.setdefault(title, {"name": title, "revenue": 0.0, "orders": 0, "unit_id": row["store_id"]})
        bucket["revenue"] = round(bucket["revenue"] + float(row["amount"] or 0), 2)
        bucket["orders"] += 1
    ranked = sorted(buckets.values(), key=lambda item: item["revenue"], reverse=True)
    return ranked[:5]


def _timeline(path, workspace_id: str, names: dict[str, str], unit_ids: set[str], since: str | None, until: str | None) -> list[dict]:
    rows = query(path, workspace_id=workspace_id, since=since, until=until, limit=40)
    items = []
    for row in rows:
        if row["store_id"] not in unit_ids:
            continue
        if row["type"] in {"blocker", "todo", "listing"}:
            continue
        items.append(
            {
                "day": (row["timestamp"] or "")[:10],
                "timestamp": row["timestamp"],
                "unit_id": row["store_id"],
                "unit": names.get(row["store_id"], row["store_id"]),
                "type": row["type"],
                "title": row["title"],
                "amount": row["amount"],
                "source": row["source"],
            }
        )
        if len(items) >= 12:
            break
    return items


def _range_insight(units: list[dict], brand: dict) -> dict:
    if not units:
        return {"line": brand["blurb"], "posted": False}
    ranked = sorted(units, key=lambda item: item["profit"], reverse=True)
    growing = sorted([item for item in units if item.get("audience_growth")], key=lambda item: item["audience_growth"] or 0, reverse=True)
    best = ranked[0]
    worst = ranked[-1]
    if growing:
        focus = growing[0]["name"]
        growth_line = f"{focus} has the fastest audience growth ({growing[0]['audience_growth']}). "
    else:
        focus = best["name"]
        growth_line = "No audience change in this range. "
    line = (
        f"{best['name']} is the strongest profit at {_dollars(best['profit'])}. "
        f"{worst['name']} is the weakest at {_dollars(worst['profit'])}. "
        f"{growth_line}"
        f"Spend the next hour on {focus}."
    )
    return {
        "best": {"id": best["id"], "name": best["name"], "profit": best["profit"]},
        "worst": {"id": worst["id"], "name": worst["name"], "profit": worst["profit"]},
        "line": line,
        "posted": False,
    }


def brand_dashboard(path=None, brand_id: str = "loar", workspace_id: str = "loar", since: str | None = None, until: str | None = None, mode: str = "real", include_personal: bool = False) -> dict:
    if mode != "sample" and brand_id == "loar":
        from workshop.realdata import real_dashboard

        return real_dashboard(path, workspace_id, brand_id, include_personal, since, until)
    brand = _brand(brand_id, workspace_id)
    units = _units(path, workspace_id, brand_id, since, until)
    unit_ids = {unit["id"] for unit in units}
    names = {unit["id"]: unit["name"] for unit in units}
    revenue = round(sum(unit["revenue"] for unit in units), 2)
    costs = round(sum(unit["costs"] for unit in units), 2)
    profit = round(revenue - costs, 2)
    audience = sum(unit["audience"] for unit in units)
    growth = sum(unit["audience_growth"] or 0 for unit in units)
    views = sum(unit["views"] for unit in units)
    engagement = sum(unit["engagement"] for unit in units)
    orders = sum(unit["orders"] for unit in units)
    content = []
    for item in top_content(path, workspace_id, limit=12)["content"]:
        if item["channel"] not in unit_ids:
            continue
        posted = (item.get("posted_at") or "")[:10]
        if posted and not _in_range(posted, since, until):
            continue
        content.append(item)
        if len(content) == 5:
            break
    compared = _range_insight(units, brand)
    return {
        "workspace_id": workspace_id,
        "brand": brand,
        "since": since,
        "until": until,
        "mode": "sample",
        "sample": True,
        "totals": {
            "revenue": revenue,
            "profit": profit,
            "margin": round(profit / revenue, 4) if revenue else None,
            "audience": audience,
            "audience_growth": growth,
            "views": views,
            "engagement": engagement,
            "orders": orders,
        },
        "sources": {
            "audience": _breakdown(units, "audience", "audience_source"),
            "engagement": _breakdown(units, "engagement", "engagement_source"),
            "revenue": _breakdown(units, "revenue", "revenue_source"),
        },
        "series": _series(path, workspace_id, unit_ids, since, until),
        "units": units,
        "top_products": _products(path, workspace_id, unit_ids, since, until),
        "top_content": content,
        "timeline": _timeline(path, workspace_id, names, unit_ids, since, until),
        "insight": compared,
    }


def compare_brands(path=None, brand_ids: list[str] | None = None, workspace_id: str = "loar", since: str | None = None, until: str | None = None, mode: str = "sample", include_personal: bool = False) -> dict:
    if mode == "real":
        from workshop.realdata import real_dashboard

        board = real_dashboard(path, workspace_id, "loar", include_personal, since, until)
        totals = board["totals"]
        return {
            "mode": "real",
            "workspace_id": workspace_id,
            "brands": [
                {
                    "id": "loar",
                    "name": "LOAR",
                    "revenue": totals["revenue"],
                    "profit": totals["profit"],
                    "audience": totals["audience"],
                    "views": totals["views"],
                    "engagement": totals["engagement"],
                    "orders": totals["orders"],
                }
            ],
            "line": "LOAR is the only brand with a real snapshot. Sample Press stays in sample data.",
            "sample": False,
        }
    ids = brand_ids or [brand["id"] for brand in list_brands(workspace_id)]
    columns = []
    for brand_id in ids:
        board = brand_dashboard(path, brand_id, workspace_id, since, until, mode="sample")
        columns.append(
            {
                "id": board["brand"]["id"],
                "name": board["brand"]["name"],
                "blurb": board["brand"]["blurb"],
                "revenue": board["totals"]["revenue"],
                "profit": board["totals"]["profit"],
                "margin": board["totals"]["margin"],
                "audience": board["totals"]["audience"],
                "audience_growth": board["totals"]["audience_growth"],
                "views": board["totals"]["views"],
                "engagement": board["totals"]["engagement"],
                "orders": board["totals"]["orders"],
                "units": len(board["units"]),
            }
        )
    columns.sort(key=lambda item: item["profit"], reverse=True)
    leader = columns[0]["name"] if columns else ""
    line = f"{leader} leads on profit." if len(columns) > 1 else f"{leader} is the only brand in this workspace."
    return {"workspace_id": workspace_id, "brands": columns, "line": line, "sample": True}
