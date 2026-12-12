"""Public LOAR stats captured 2026-12-12. Null stays missing. It is never stored as zero.

Sample fixture sales stay in the other data mode. This module does not post
anything and does not read secret values.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from workshop.ledger import connect

BUNDLED = Path(__file__).resolve().parent / "data" / "loar_units.json"
SNAPSHOT_DAY = "2026-12-12"
OWNER_IDS = {"x_gotbagsofcrypto", "youtube_ericnans", "tiktok_gotbagsofcrypto"}

_FIELDS = (
    "followers_or_subscribers",
    "following",
    "listings_or_products",
    "posts_or_videos",
    "views",
    "likes_or_engagement",
    "downloads",
    "sales_count",
    "revenue_usd",
)


def _missing(reason: str, hint: str | None) -> dict:
    detail = (hint or "").strip()
    if "login" not in detail.lower() and "key" not in detail.lower():
        detail = (detail + " Needs a key or a login.").strip()
    return {
        "available": False,
        "value": None,
        "reason": reason or "This number was not on the public page.",
        "hint": detail,
    }


def _known(value, source: str) -> dict:
    return {"available": True, "value": value, "source": source, "reason": "", "hint": ""}


def _num(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip().replace(",", "")
    if text == "":
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if number.is_integer():
        return int(number)
    return number


def _owner(row: dict) -> bool:
    kind = (row.get("type") or "").lower()
    return row.get("unit_id") in OWNER_IDS or "owner personal" in kind


def load_document(file_path: str | Path) -> dict:
    path = Path(file_path)
    text = path.read_text(encoding="utf-8")
    if "gmail.com" in text.lower():
        raise ValueError("Refusing a file that contains an email address")
    if path.suffix.lower() == ".csv":
        rows = []
        for raw in csv.DictReader(text.splitlines()):
            item = {}
            for key, value in raw.items():
                if key in _FIELDS:
                    item[key] = _num(value)
                else:
                    item[key] = value or None
            rows.append(item)
        return {"brand": "LOAR", "captured_at": SNAPSHOT_DAY, "units": rows}
    payload = json.loads(text)
    if not isinstance(payload, dict) or not isinstance(payload.get("units"), list):
        raise ValueError("Unit file needs a units list")
    return payload


def _ensure_tables(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS real_units (
          workspace_id TEXT NOT NULL,
          brand_id TEXT NOT NULL,
          unit_id TEXT NOT NULL,
          platform TEXT NOT NULL,
          kind TEXT NOT NULL,
          handle TEXT,
          url TEXT,
          status TEXT NOT NULL,
          role TEXT NOT NULL,
          followers INTEGER,
          following_count INTEGER,
          listings INTEGER,
          posts INTEGER,
          views INTEGER,
          engagement INTEGER,
          downloads INTEGER,
          sales_count INTEGER,
          revenue REAL,
          last_activity TEXT,
          needs_login TEXT,
          source TEXT NOT NULL,
          notes TEXT,
          captured_at TEXT NOT NULL,
          PRIMARY KEY (workspace_id, brand_id, unit_id)
        );
        CREATE TABLE IF NOT EXISTS real_snapshots (
          workspace_id TEXT NOT NULL,
          brand_id TEXT NOT NULL,
          unit_id TEXT NOT NULL,
          day TEXT NOT NULL,
          followers INTEGER,
          views INTEGER,
          engagement INTEGER,
          sales_count INTEGER,
          revenue REAL,
          PRIMARY KEY (workspace_id, brand_id, unit_id, day)
        );
        """
    )


def import_units(file_path: str | Path, ledger_path=None, workspace_id: str = "loar", brand_id: str = "loar") -> dict:
    document = load_document(file_path)
    units = document["units"]
    day = SNAPSHOT_DAY
    with connect(ledger_path) as conn:
        _ensure_tables(conn)
        conn.execute(
            "DELETE FROM real_units WHERE workspace_id = ? AND brand_id = ?",
            (workspace_id, brand_id),
        )
        conn.execute(
            "DELETE FROM real_snapshots WHERE workspace_id = ? AND brand_id = ? AND day = ?",
            (workspace_id, brand_id, day),
        )
        for row in units:
            unit_id = str(row.get("unit_id") or "").strip()
            if not unit_id:
                continue
            followers = _num(row.get("followers_or_subscribers"))
            views = _num(row.get("views"))
            engagement = _num(row.get("likes_or_engagement"))
            sales = _num(row.get("sales_count"))
            revenue = _num(row.get("revenue_usd"))
            conn.execute(
                """
                INSERT INTO real_units (
                  workspace_id, brand_id, unit_id, platform, kind, handle, url, status, role,
                  followers, following_count, listings, posts, views, engagement, downloads,
                  sales_count, revenue, last_activity, needs_login, source, notes, captured_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    brand_id,
                    unit_id,
                    row.get("platform") or unit_id,
                    row.get("type") or "unit",
                    row.get("handle"),
                    row.get("url"),
                    row.get("status") or "unknown",
                    "owner" if _owner(row) else "brand",
                    followers,
                    _num(row.get("following")),
                    _num(row.get("listings_or_products")),
                    _num(row.get("posts_or_videos")),
                    views,
                    engagement,
                    _num(row.get("downloads")),
                    sales,
                    revenue,
                    row.get("last_activity"),
                    row.get("needs_login_or_api_for"),
                    row.get("source") or "import",
                    (row.get("notes") or "")[:2000],
                    str(row.get("captured_at") or day)[:40],
                ),
            )
            conn.execute(
                """
                INSERT INTO real_snapshots (
                  workspace_id, brand_id, unit_id, day, followers, views, engagement, sales_count, revenue
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (workspace_id, brand_id, unit_id, day, followers, views, engagement, sales, revenue),
            )
    return {"imported": len(units), "day": day, "brand_id": brand_id, "workspace_id": workspace_id}


def ensure_real(ledger_path=None, workspace_id: str = "loar", brand_id: str = "loar") -> None:
    with connect(ledger_path) as conn:
        _ensure_tables(conn)
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM real_units WHERE workspace_id = ? AND brand_id = ?",
            (workspace_id, brand_id),
        ).fetchone()["n"]
    if count:
        return
    import_units(BUNDLED, ledger_path, workspace_id, brand_id)


def _rows(ledger_path, workspace_id: str, brand_id: str) -> list[dict]:
    ensure_real(ledger_path, workspace_id, brand_id)
    with connect(ledger_path) as conn:
        _ensure_tables(conn)
        found = conn.execute(
            "SELECT * FROM real_units WHERE workspace_id = ? AND brand_id = ? ORDER BY role, platform, unit_id",
            (workspace_id, brand_id),
        ).fetchall()
    return [dict(row) for row in found]


def _field(row: dict, key: str) -> dict:
    value = row.get(key)
    hint = row.get("needs_login")
    if value is None:
        return _missing(f"{key.replace('_', ' ')} was not published.", hint)
    return _known(value, row.get("source") or "public")


def _sum_known(items: list[dict]) -> dict:
    known = [item["value"] for item in items if item["available"]]
    missing = [item for item in items if not item["available"]]
    if not known:
        hint = missing[0]["hint"] if missing else "Needs a key or a login."
        return _missing("No unit published this number.", hint)
    return {
        "available": True,
        "value": round(sum(known), 2) if any(isinstance(value, float) for value in known) else sum(known),
        "partial": bool(missing),
        "missing": len(missing),
        "reason": f"{len(missing)} units did not publish this number." if missing else "",
        "hint": "",
    }


def real_dashboard(ledger_path=None, workspace_id: str = "loar", brand_id: str = "loar", include_personal: bool = False, since: str | None = None, until: str | None = None) -> dict:
    rows = _rows(ledger_path, workspace_id, brand_id)
    in_range = not since and not until or _in_snapshot(since, until)
    units = []
    for row in rows:
        personal = row["role"] == "owner"
        units.append(
            {
                "id": row["unit_id"],
                "name": row["platform"] if not row.get("handle") or row["handle"] == row["platform"] else f"{row['platform']} {row['handle']}",
                "platform": row["platform"],
                "handle": row.get("handle"),
                "url": row.get("url"),
                "kind": row["kind"],
                "status": row["status"],
                "role": row["role"],
                "personal": personal,
                "included": (not personal) or include_personal,
                "audience": _field(row, "followers") if in_range else _missing("No snapshot in this range.", row.get("needs_login")),
                "views": _field(row, "views") if in_range else _missing("No snapshot in this range.", row.get("needs_login")),
                "engagement": _field(row, "engagement") if in_range else _missing("No snapshot in this range.", row.get("needs_login")),
                "revenue": _field(row, "revenue") if in_range else _missing("No snapshot in this range.", row.get("needs_login")),
                "orders": _field(row, "sales_count") if in_range else _missing("No snapshot in this range.", row.get("needs_login")),
                "listings": _field(row, "listings"),
                "posts": _field(row, "posts"),
                "last_activity": row.get("last_activity"),
                "needs_login": row.get("needs_login"),
                "source": row.get("source"),
                "notes": row.get("notes") or "",
                "brand_id": brand_id,
            }
        )
    counted = [unit for unit in units if unit["included"]]
    audience = _sum_known([unit["audience"] for unit in counted])
    views = _sum_known([unit["views"] for unit in counted])
    engagement = _sum_known([unit["engagement"] for unit in counted])
    revenue = _sum_known([unit["revenue"] for unit in counted])
    orders = _sum_known([unit["orders"] for unit in counted])
    # A lone explicit zero must not hide every other shop whose sales were not published.
    if orders["available"] and orders.get("partial"):
        orders = _missing(
            "Only some shops publish a sold count. The rest need a seller login.",
            "Needs a key or a login for marketplace sales.",
        )
    if not revenue["available"]:
        profit = _missing("Revenue was not published, so profit is not available.", "Needs a key or a login.")
        margin = _missing("Margin needs revenue.", "Needs a key or a login.")
    else:
        profit = _known(revenue["value"], "public")
        margin = _missing("Costs were not in the public snapshot.", "Needs a key or a login.")
    listed = [unit for unit in counted if unit["listings"]["available"]]
    top_products = [
        {"name": unit["name"], "listings": unit["listings"]["value"], "status": unit["status"]}
        for unit in sorted(listed, key=lambda item: item["listings"]["value"], reverse=True)[:5]
    ]
    ranked_content = [unit for unit in counted if unit["posts"]["available"] or unit["views"]["available"]]
    top_content = [
        {
            "title": unit["name"],
            "posts": unit["posts"]["value"] if unit["posts"]["available"] else None,
            "views": unit["views"]["value"] if unit["views"]["available"] else None,
            "engagement": unit["engagement"]["value"] if unit["engagement"]["available"] else None,
            "personal": unit["personal"],
        }
        for unit in sorted(
            ranked_content,
            key=lambda item: (item["views"]["value"] or 0) if item["views"]["available"] else -1,
            reverse=True,
        )[:5]
    ]
    timeline = [
        {
            "day": SNAPSHOT_DAY,
            "unit": unit["name"],
            "type": "snapshot",
            "title": unit["last_activity"] or unit["status"],
            "personal": unit["personal"],
        }
        for unit in units
        if unit["last_activity"]
    ]
    own = [
        unit["name"]
        for unit in sorted(
            [unit for unit in counted if not unit["personal"] and unit["audience"]["available"]],
            key=lambda unit: unit["audience"]["value"],
            reverse=True,
        )[:3]
    ]
    line = (
        f"Public snapshot {SNAPSHOT_DAY}. "
        f"Audience uses the accounts that publish a count ({', '.join(own) or 'none'}). "
        "Missing numbers stay unavailable. Owner accounts stay on the list and can be left out of the total."
    )
    return {
        "mode": "real",
        "workspace_id": workspace_id,
        "brand": {"id": brand_id, "name": "LOAR", "blurb": "Real public stats from 2026-12-12."},
        "include_personal": include_personal,
        "since": since,
        "until": until,
        "sample": False,
        "totals": {
            "revenue": revenue,
            "profit": profit,
            "margin": margin,
            "audience": audience,
            "audience_growth": _missing("One snapshot cannot show growth yet.", "Import another day."),
            "views": views,
            "engagement": engagement,
            "orders": orders,
        },
        "sources": {
            "audience": [_source_row(unit, "audience") for unit in units],
            "engagement": [_source_row(unit, "engagement") for unit in units],
            "revenue": [_source_row(unit, "revenue") for unit in units],
        },
        "series": [
            {
                "day": SNAPSHOT_DAY,
                "audience": audience["value"] if audience["available"] and in_range else None,
                "views": views["value"] if views["available"] and in_range else None,
                "income": None,
                "profit": None,
            }
        ]
        if in_range
        else [],
        "units": units,
        "top_products": top_products,
        "top_content": top_content,
        "timeline": timeline[:12],
        "insight": {"line": line, "posted": False},
    }


def _source_row(unit: dict, field: str) -> dict:
    metric = unit[field]
    return {
        "unit_id": unit["id"],
        "name": unit["name"],
        "platform": unit["platform"],
        "personal": unit["personal"],
        "included": unit["included"],
        "value": metric["value"] if metric["available"] else None,
        "available": metric["available"],
        "source": metric.get("source") or "not available",
        "reason": metric.get("reason") or "",
        "hint": metric.get("hint") or unit.get("needs_login") or "",
    }


def _in_snapshot(since: str | None, until: str | None) -> bool:
    if since and SNAPSHOT_DAY < since:
        return False
    if until and SNAPSHOT_DAY > until:
        return False
    return True
