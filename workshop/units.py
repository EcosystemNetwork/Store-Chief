"""Each channel and shop is its own business unit inside a workspace.

Daily snapshots live in the ledger database. Income and costs are ledger
events. Consolidated profit adds the units once: a shop sale is not also
counted as YouTube income. Influenced sales are reported beside the unit.
"""

from __future__ import annotations

import json
from pathlib import Path

from workshop.connectors import PLATFORM_SOURCE
from workshop.ledger import connect, ensure_sample, query, record
from workshop.stores import load_stores

_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "units.json"
INCOME_TYPES = ("sale", "tip", "membership", "ad_revenue", "sponsorship", "affiliate", "creator_payout")
COST_TYPES = ("ad", "ad_spend", "tool", "contractor", "fee", "refund")

# Honest availability. Values are never secrets.
METRIC_NOTES = {
    "youtube": [
        ("views", "api", "YouTube Analytics metric views."),
        ("watch_minutes", "api", "YouTube Analytics estimatedMinutesWatched."),
        ("subscribers", "api", "YouTube Analytics subscribersGained, plus the Data API subscriber count."),
        ("ctr", "reporting-api", "Thumbnail CTR is a YouTube Reporting API reach report. The Analytics query API does not return it."),
        ("estimated_revenue", "api", "YouTube Analytics estimatedRevenue. Needs the monetary scope and the YouTube Partner Program."),
        ("rpm", "derived", "estimated revenue divided by views, times 1000. Analytics cpm is ad CPM, not RPM."),
    ],
    "x-loar": [
        ("impressions", "api", "X API v2 public_metrics.impression_count on owned posts."),
        ("engagement", "derived", "Likes, replies, and reposts divided by impressions."),
        ("followers", "api", "X API v2 public_metrics.followers_count."),
        ("creator_payouts", "manual", "Creator payouts are not in API v2."),
    ],
    "x-bags": [
        ("impressions", "api", "X API v2 public_metrics.impression_count on owned posts."),
        ("engagement", "derived", "Likes, replies, and reposts divided by impressions."),
        ("followers", "api", "X API v2 public_metrics.followers_count."),
        ("creator_payouts", "manual", "Creator payouts are not in API v2."),
    ],
    "tiktok": [
        ("views", "api", "TikTok Display API video list view_count."),
        ("followers", "api", "user.info.stats follower_count. Not part of video.list."),
        ("creator_rewards", "manual", "Creator Rewards are not in the Display API or the Shop API."),
    ],
    "instagram": [
        ("views", "api", "Instagram Graph API insights for a professional account."),
        ("followers", "api", "followers_count. Personal accounts have no insights API."),
    ],
    "facebook": [
        ("followers", "api", "Graph API Page followers."),
        ("ad_spend", "manual", "Ad spend is entered by hand. Page insights do not replace the ads bill."),
    ],
    "pinterest": [
        ("impressions", "api", "Pinterest API v5 pin analytics IMPRESSIONS."),
        ("ctr", "api", "Outbound clicks divided by impressions. API v5 returns both."),
        ("followers", "api", "API v5 user_account follower_count."),
    ],
    "discord": [
        ("followers", "api", "Guild approximate_member_count."),
        ("posts", "manual", "The official guild endpoint does not return post analytics."),
    ],
}


def _fixture() -> dict:
    return json.loads(_FIXTURE.read_text(encoding="utf-8"))


def _ensure_tables(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS unit_snapshots (
          workspace_id TEXT NOT NULL,
          unit_id TEXT NOT NULL,
          day TEXT NOT NULL,
          views INTEGER,
          watch_minutes INTEGER,
          ctr REAL,
          subscribers INTEGER,
          impressions INTEGER,
          engagement REAL,
          rpm REAL,
          estimated_revenue REAL,
          PRIMARY KEY (workspace_id, unit_id, day)
        )
        """
    )


def ensure_units(path=None, workspace_id: str = "loar") -> None:
    ensure_sample(path)
    data = _fixture()
    for event in data["entries"]:
        event = dict(event)
        event["workspace_id"] = workspace_id
        record(event, path)
    with connect(path) as conn:
        _ensure_tables(conn)
        for row in data["snapshots"]:
            conn.execute(
                """
                INSERT OR IGNORE INTO unit_snapshots
                  (workspace_id, unit_id, day, views, watch_minutes, ctr, subscribers, impressions, engagement, rpm, estimated_revenue)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    row["unit_id"],
                    row["day"],
                    row.get("views"),
                    row.get("watch_minutes"),
                    row.get("ctr"),
                    row.get("subscribers"),
                    row.get("impressions"),
                    row.get("engagement"),
                    row.get("rpm"),
                    row.get("estimated_revenue"),
                ),
            )


def _catalog(workspace_id: str = "loar") -> list[dict]:
    featured = {row["id"]: row for row in _fixture()["units"]}
    units = []
    seen = set()
    for row in featured.values():
        units.append(
            {
                "id": row["id"],
                "name": row["name"],
                "kind": row["kind"],
                "platform": row["platform"],
                "brand_id": row.get("brand_id") or "loar",
                "group": "LOAR" if (row.get("brand_id") or "loar") == "loar" else "Sample Press",
                "workspace_id": workspace_id,
                "source": row["source"],
                "metrics_note": row["metrics"],
            }
        )
        seen.add(row["id"])
    for store in load_stores():
        if store["id"] in seen:
            continue
        units.append(
            {
                "id": store["id"],
                "name": store["platform"],
                "kind": "shop",
                "platform": store["platform"],
                "brand_id": "loar",
                "group": "LOAR",
                "workspace_id": workspace_id,
                "source": PLATFORM_SOURCE.get(store["id"], "manual"),
                "metrics_note": "Marketplace sales use the connector already labeled for this shop.",
            }
        )
    return units


def _money(row: dict) -> tuple[float, float]:
    income = float(row["amount"] or 0) if row["type"] in INCOME_TYPES else 0.0
    cost = 0.0
    if row["type"] in COST_TYPES:
        cost += float(row["amount"] or 0)
    if row["type"] != "fee":
        cost += float(row["fee"] or 0)
    cost += float(row["cogs"] or 0) + float(row["shipping_cost"] or 0) + float(row["tax_set_aside"] or 0)
    return income, cost


def _pnl_map(path, workspace_id: str, since: str | None = None, until: str | None = None) -> dict[str, dict]:
    rows = query(path, workspace_id=workspace_id, since=since, until=until, limit=500)
    blank = lambda unit_id: {
        "unit_id": unit_id,
        "sales": 0.0,
        "ad_revenue": 0.0,
        "sponsorships": 0.0,
        "memberships": 0.0,
        "tips": 0.0,
        "affiliate": 0.0,
        "creator_payouts": 0.0,
        "tools": 0.0,
        "ads": 0.0,
        "contractors": 0.0,
        "cogs": 0.0,
        "other_costs": 0.0,
        "income": 0.0,
        "costs": 0.0,
        "orders": 0,
    }
    found: dict[str, dict] = {}
    influenced: dict[str, float] = {}
    for row in rows:
        unit_id = row["store_id"]
        bucket = found.setdefault(unit_id, blank(unit_id))
        income, cost = _money(row)
        bucket["income"] = round(bucket["income"] + income, 2)
        bucket["costs"] = round(bucket["costs"] + cost, 2)
        if row["type"] == "sale":
            bucket["orders"] = bucket.get("orders", 0) + 1
            bucket["sales"] = round(bucket["sales"] + float(row["amount"] or 0), 2)
        elif row["type"] == "ad_revenue":
            bucket["ad_revenue"] = round(bucket["ad_revenue"] + income, 2)
        elif row["type"] == "sponsorship":
            bucket["sponsorships"] = round(bucket["sponsorships"] + income, 2)
        elif row["type"] == "membership":
            bucket["memberships"] = round(bucket["memberships"] + income, 2)
        elif row["type"] == "tip":
            bucket["tips"] = round(bucket["tips"] + income, 2)
        elif row["type"] == "affiliate":
            bucket["affiliate"] = round(bucket["affiliate"] + income, 2)
        elif row["type"] == "creator_payout":
            bucket["creator_payouts"] = round(bucket["creator_payouts"] + income, 2)
        if row["type"] == "tool":
            bucket["tools"] = round(bucket["tools"] + float(row["amount"] or 0), 2)
        elif row["type"] in {"ad", "ad_spend"}:
            bucket["ads"] = round(bucket["ads"] + float(row["amount"] or 0), 2)
        elif row["type"] == "contractor":
            bucket["contractors"] = round(bucket["contractors"] + float(row["amount"] or 0), 2)
        elif row["cogs"]:
            bucket["cogs"] = round(bucket["cogs"] + float(row["cogs"]), 2)
        if row["type"] == "sale" and row.get("channel") and row["channel"] != unit_id and row["amount"]:
            influenced[row["channel"]] = round(influenced.get(row["channel"], 0) + float(row["amount"]), 2)
    for unit_id, bucket in found.items():
        bucket["profit"] = round(bucket["income"] - bucket["costs"], 2)
        bucket["margin"] = round(bucket["profit"] / bucket["income"], 4) if bucket["income"] else None
        bucket["influenced_sales"] = influenced.get(unit_id, 0.0)
    return found


def _snapshots(path, workspace_id: str, unit_id: str | None = None) -> list[dict]:
    ensure_units(path, workspace_id)
    with connect(path) as conn:
        _ensure_tables(conn)
        if unit_id:
            rows = conn.execute(
                "SELECT * FROM unit_snapshots WHERE workspace_id = ? AND unit_id = ? ORDER BY day",
                (workspace_id, unit_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM unit_snapshots WHERE workspace_id = ? ORDER BY day, unit_id",
                (workspace_id,),
            ).fetchall()
    return [dict(row) for row in rows]


def _audience(path, workspace_id: str) -> dict[str, int]:
    first: dict[str, int] = {}
    last: dict[str, int] = {}
    for row in _snapshots(path, workspace_id):
        if row["subscribers"] is None:
            continue
        if row["unit_id"] not in first:
            first[row["unit_id"]] = row["subscribers"]
        last[row["unit_id"]] = row["subscribers"]
    return {unit_id: last[unit_id] - first[unit_id] for unit_id in last}


def _finish(unit: dict, pnl: dict, growth: int | None) -> dict:
    income = pnl["income"]
    costs = pnl["costs"]
    profit = round(income - costs, 2)
    return {
        **unit,
        "income": income,
        "costs": costs,
        "profit": profit,
        "margin": round(profit / income, 4) if income else None,
        "audience_growth": growth,
        "influenced_sales": pnl.get("influenced_sales", 0.0),
        "sample": True,
    }


def list_business_units(path=None, workspace_id: str = "loar") -> dict:
    ensure_units(path, workspace_id)
    pnl = _pnl_map(path, workspace_id)
    growth = _audience(path, workspace_id)
    units = []
    for unit in _catalog(workspace_id):
        bucket = pnl.get(unit["id"]) or {
            "income": 0.0,
            "costs": 0.0,
            "influenced_sales": 0.0,
        }
        units.append(_finish(unit, bucket, growth.get(unit["id"])))
    units.sort(key=lambda item: item["profit"], reverse=True)
    return {"workspace_id": workspace_id, "group": "LOAR", "units": units}


def rollup(path=None, workspace_id: str = "loar") -> dict:
    units = list_business_units(path, workspace_id)["units"]
    income = round(sum(item["income"] for item in units), 2)
    costs = round(sum(item["costs"] for item in units), 2)
    profit = round(income - costs, 2)
    growth = sum(item["audience_growth"] or 0 for item in units)
    return {
        "group": "LOAR",
        "workspace_id": workspace_id,
        "units": len(units),
        "income": income,
        "costs": costs,
        "profit": profit,
        "margin": round(profit / income, 4) if income else None,
        "audience_growth": growth,
        "sample": True,
    }


def _series(path, workspace_id: str) -> list[dict]:
    rows = query(path, workspace_id=workspace_id, limit=500)
    days: dict[str, dict] = {}
    for row in rows:
        day = (row["timestamp"] or "")[:10]
        if len(day) != 10:
            continue
        bucket = days.setdefault(day, {"day": day, "income": 0.0, "costs": 0.0})
        income, cost = _money(row)
        bucket["income"] = round(bucket["income"] + income, 2)
        bucket["costs"] = round(bucket["costs"] + cost, 2)
    series = []
    for day in sorted(days):
        item = days[day]
        item["profit"] = round(item["income"] - item["costs"], 2)
        series.append(item)
    return series[-14:]


def _dollars(value: float) -> str:
    if value < 0:
        return f"-${abs(value):.2f}"
    return f"${value:.2f}"


def insight(path=None, workspace_id: str = "loar") -> dict:
    units = list_business_units(path, workspace_id)["units"]
    ranked = sorted(units, key=lambda item: item["profit"], reverse=True)
    growing = sorted(
        [item for item in units if item["audience_growth"]],
        key=lambda item: item["audience_growth"],
        reverse=True,
    )
    best = ranked[0]
    worst = ranked[-1]
    grow = growing[0] if growing else best
    line = (
        f"{best['name']} is the strongest profit at {_dollars(best['profit'])}. "
        f"{worst['name']} is the weakest at {_dollars(worst['profit'])}. "
        f"{grow['name']} has the fastest audience growth ({grow['audience_growth']}). "
        f"Spend the next hour on {grow['name']}."
    )
    return {
        "best": {"id": best["id"], "name": best["name"], "profit": best["profit"]},
        "worst": {"id": worst["id"], "name": worst["name"], "profit": worst["profit"]},
        "growing": {"id": grow["id"], "name": grow["name"], "audience_growth": grow["audience_growth"]},
        "line": line,
        "posted": False,
    }


def dashboard(path=None, workspace_id: str = "loar") -> dict:
    from workshop.social import top_content

    board = list_business_units(path, workspace_id)
    return {
        "group": "LOAR",
        "workspace_id": workspace_id,
        "rollup": rollup(path, workspace_id),
        "units": board["units"],
        "series": _series(path, workspace_id),
        "insight": insight(path, workspace_id),
        "top_content": top_content(path, workspace_id, limit=4)["content"],
        "sample": True,
    }


def _metrics(unit_id: str, latest: dict | None, pnl: dict) -> list[dict]:
    notes = METRIC_NOTES.get(unit_id, [])
    if not notes:
        return [
            {
                "name": "sales",
                "value": pnl.get("sales", 0),
                "source": PLATFORM_SOURCE.get(unit_id, "native" if unit_id == "store-chief" else "manual"),
                "note": "Sales already collected for this shop. No second analytics product is queried.",
            }
        ]
    latest = latest or {}
    key_map = {
        "views": latest.get("views"),
        "watch_minutes": latest.get("watch_minutes"),
        "subscribers": latest.get("subscribers"),
        "followers": latest.get("subscribers"),
        "ctr": latest.get("ctr"),
        "impressions": latest.get("impressions"),
        "engagement": latest.get("engagement"),
        "rpm": latest.get("rpm"),
        "estimated_revenue": latest.get("estimated_revenue"),
        "creator_payouts": pnl.get("creator_payouts"),
        "creator_rewards": pnl.get("creator_payouts"),
        "ad_spend": pnl.get("ads"),
        "posts": None,
    }
    metrics = []
    for name, source, note in notes:
        metrics.append({"name": name, "value": key_map.get(name), "source": source, "note": note})
    return metrics


def get_unit(path, unit_id: str, workspace_id: str = "loar") -> dict | None:
    board = list_business_units(path, workspace_id)
    for unit in board["units"]:
        if unit["id"] == unit_id:
            return unit
    return None


def unit_analytics(path=None, unit_id: str = "", workspace_id: str = "loar", since: str | None = None, until: str | None = None) -> dict:
    unit = get_unit(path, unit_id, workspace_id)
    if unit is None:
        raise KeyError(unit_id)
    snaps = [
        row
        for row in _snapshots(path, workspace_id, unit_id)
        if (not since or row["day"] >= since) and (not until or row["day"] <= until)
    ]
    latest = snaps[-1] if snaps else None
    pnl = unit_pnl(path, unit_id, workspace_id, since, until)
    return {
        "unit": unit,
        "latest": latest,
        "series": snaps,
        "metrics": _metrics(unit_id, latest, pnl),
        "pnl": pnl,
        "sample": True,
    }


def unit_pnl(path=None, unit_id: str = "", workspace_id: str = "loar", since: str | None = None, until: str | None = None) -> dict:
    unit = get_unit(path, unit_id, workspace_id)
    if unit is None:
        raise KeyError(unit_id)
    bucket = _pnl_map(path, workspace_id, since, until).get(unit_id) or {
        "sales": 0.0,
        "ad_revenue": 0.0,
        "sponsorships": 0.0,
        "memberships": 0.0,
        "tips": 0.0,
        "affiliate": 0.0,
        "creator_payouts": 0.0,
        "tools": 0.0,
        "ads": 0.0,
        "contractors": 0.0,
        "cogs": 0.0,
        "income": 0.0,
        "costs": 0.0,
        "profit": 0.0,
        "margin": None,
        "influenced_sales": 0.0,
    }
    bucket["profit"] = round(bucket["income"] - bucket["costs"], 2)
    bucket["margin"] = round(bucket["profit"] / bucket["income"], 4) if bucket["income"] else None
    bucket["influenced_sales"] = bucket.get("influenced_sales", 0.0)
    return {"name": unit["name"], "group": "LOAR", **bucket, "sample": True}
