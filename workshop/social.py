"""Social accounts, tracked links, and content drafts.

Live calls are described, not made, until the social environment is loaded.
Nothing in this module posts to a network. Drafts stay drafts.
Verified December 2026: YouTube Data API v3 and Analytics reports, X API v2,
TikTok Display API, Meta Graph API, Pinterest API v5, Discord guild counts.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse

from workshop.ledger import connect, ensure_sample, save_draft, summary
from workshop.stores import StoreError, get_store, load_stores

_CODE = re.compile(r"^[a-z0-9-]{4,32}$")
_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "social.json"
_CLICK_LIMIT = 30
_CLICK_WINDOW = 60.0
_CLICK_DEDUPE = 30.0
_click_lock = threading.Lock()
_click_hits: dict[str, list[float]] = {}
_click_seen: dict[tuple[str, str], float] = {}

# URL and auth scheme only. The token value is never placed in these dicts.
REQUESTS = {
    "youtube": {
        "url": "https://youtubeanalytics.googleapis.com/v2/reports",
        "also": "https://www.googleapis.com/youtube/v3/channels",
        "auth": "bearer",
        "secret": "YOUTUBE_OAUTH_TOKEN",
    },
    "x": {
        "url": "https://api.x.com/2/users/by/username/{username}",
        "also": "https://api.x.com/2/users/{id}/tweets",
        "auth": "bearer",
        "secret": "X_BEARER_TOKEN",
    },
    "tiktok": {
        "url": "https://open.tiktokapis.com/v2/user/info/",
        "also": "https://open.tiktokapis.com/v2/video/list/",
        "auth": "bearer",
        "secret": "TIKTOK_ACCESS_TOKEN",
    },
    "instagram": {
        "url": "https://graph.facebook.com/v21.0/{ig-user-id}",
        "auth": "bearer",
        "secret": "META_ACCESS_TOKEN",
    },
    "facebook": {
        "url": "https://graph.facebook.com/v21.0/{page-id}",
        "auth": "bearer",
        "secret": "META_ACCESS_TOKEN",
    },
    "pinterest": {
        "url": "https://api.pinterest.com/v5/user_account",
        "also": "https://api.pinterest.com/v5/pins",
        "auth": "bearer",
        "secret": "PINTEREST_ACCESS_TOKEN",
    },
    "discord": {
        "url": "https://discord.com/api/v10/guilds/{guild.id}?with_counts=true",
        "auth": "bot",
        "secret": "DISCORD_BOT_TOKEN",
    },
}


class SocialError(ValueError):
    pass


def _fixture() -> dict:
    return json.loads(_FIXTURE.read_text(encoding="utf-8"))


def _ensure_tables(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS social_accounts (
          workspace_id TEXT NOT NULL,
          id TEXT NOT NULL,
          name TEXT NOT NULL,
          handle TEXT NOT NULL,
          source TEXT NOT NULL,
          kind TEXT NOT NULL,
          followers INTEGER,
          growth INTEGER,
          cadence TEXT NOT NULL,
          note TEXT NOT NULL,
          PRIMARY KEY (workspace_id, id)
        );
        CREATE TABLE IF NOT EXISTS social_posts (
          workspace_id TEXT NOT NULL,
          id TEXT NOT NULL,
          channel TEXT NOT NULL,
          title TEXT NOT NULL,
          kind TEXT NOT NULL,
          views INTEGER,
          watch_minutes INTEGER,
          likes INTEGER,
          comments INTEGER,
          clicks INTEGER,
          posted_at TEXT,
          status TEXT NOT NULL,
          product TEXT NOT NULL,
          PRIMARY KEY (workspace_id, id)
        );
        CREATE TABLE IF NOT EXISTS content_calendar (
          workspace_id TEXT NOT NULL,
          id TEXT NOT NULL,
          channel TEXT NOT NULL,
          title TEXT NOT NULL,
          status TEXT NOT NULL,
          when_at TEXT NOT NULL,
          product TEXT NOT NULL,
          PRIMARY KEY (workspace_id, id)
        );
        CREATE TABLE IF NOT EXISTS tracked_links (
          code TEXT PRIMARY KEY,
          workspace_id TEXT NOT NULL,
          channel TEXT NOT NULL,
          content_id TEXT NOT NULL,
          product TEXT NOT NULL,
          target TEXT NOT NULL
        );
        """
    )


def ensure_social(path=None, workspace_id: str = "loar") -> None:
    ensure_sample(path)
    data = _fixture()
    with connect(path) as conn:
        _ensure_tables(conn)
        for row in data["accounts"]:
            conn.execute(
                """
                INSERT OR IGNORE INTO social_accounts
                  (workspace_id, id, name, handle, source, kind, followers, growth, cadence, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    row["id"],
                    row["name"],
                    row["handle"],
                    row["source"],
                    row["kind"],
                    row.get("followers"),
                    row.get("growth"),
                    row["cadence"],
                    row["note"],
                ),
            )
        for row in data["posts"]:
            conn.execute(
                """
                INSERT OR IGNORE INTO social_posts
                  (workspace_id, id, channel, title, kind, views, watch_minutes, likes, comments, clicks, posted_at, status, product)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    row["id"],
                    row["channel"],
                    row["title"],
                    row["kind"],
                    row.get("views"),
                    row.get("watch_minutes"),
                    row.get("likes"),
                    row.get("comments"),
                    row.get("clicks"),
                    row.get("posted_at"),
                    row["status"],
                    row["product"],
                ),
            )
        for row in data["calendar"]:
            conn.execute(
                """
                INSERT OR IGNORE INTO content_calendar
                  (workspace_id, id, channel, title, status, when_at, product)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (workspace_id, row["id"], row["channel"], row["title"], row["status"], row["when"], row["product"]),
            )
        for row in data["links"]:
            conn.execute(
                """
                INSERT OR IGNORE INTO tracked_links
                  (code, workspace_id, channel, content_id, product, target)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (row["code"], workspace_id, row["channel"], row["content_id"], row["product"], row["target"]),
            )


def _accounts(path, workspace_id: str) -> list[dict]:
    with connect(path) as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            "SELECT * FROM social_accounts WHERE workspace_id = ? ORDER BY kind, name, handle",
            (workspace_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def _posts(path, workspace_id: str) -> list[dict]:
    with connect(path) as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            "SELECT * FROM social_posts WHERE workspace_id = ? ORDER BY views DESC",
            (workspace_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def board(path=None, workspace_id: str = "loar") -> dict:
    ensure_social(path, workspace_id)
    posts = _posts(path, workspace_id)
    by_channel: dict[str, dict] = {}
    for post in posts:
        bucket = by_channel.setdefault(post["channel"], {"views": 0, "likes": 0, "comments": 0, "top": post["title"]})
        bucket["views"] += int(post["views"] or 0)
        bucket["likes"] += int(post["likes"] or 0)
        bucket["comments"] += int(post["comments"] or 0)
    accounts = []
    for account in _accounts(path, workspace_id):
        stats = by_channel.get(account["id"], {"views": 0, "likes": 0, "comments": 0, "top": ""})
        views = stats["views"] or 0
        engagement = round((stats["likes"] + stats["comments"]) / views, 4) if views else 0
        accounts.append(
            {
                "id": account["id"],
                "name": account["name"],
                "handle": account["handle"],
                "source": account["source"],
                "kind": account["kind"],
                "followers": account["followers"],
                "growth": account["growth"],
                "cadence": account["cadence"],
                "top_post": stats["top"],
                "engagement": engagement,
                "sample": True,
                "note": account["note"],
            }
        )
    return {"workspace_id": workspace_id, "sample": True, "posted": False, "accounts": accounts}


def top_content(path=None, workspace_id: str = "loar", limit: int = 8) -> dict:
    ensure_social(path, workspace_id)
    totals = {row["content_id"]: row for row in summary(path, workspace_id=workspace_id)["by_content"]}
    ranked = []
    for post in _posts(path, workspace_id):
        money = totals.get(post["id"], {})
        ranked.append(
            {
                "id": post["id"],
                "channel": post["channel"],
                "title": post["title"],
                "kind": post["kind"],
                "views": post["views"],
                "watch_minutes": post["watch_minutes"],
                "likes": post["likes"],
                "comments": post["comments"],
                "clicks": money.get("clicks", post["clicks"] or 0),
                "sales": money.get("sales", 0),
                "product": post["product"],
                "status": post["status"],
                "posted_at": post.get("posted_at") or "",
                "posted": post["status"] == "posted",
            }
        )
    ranked.sort(key=lambda item: (item["sales"], item["views"] or 0), reverse=True)
    return {"workspace_id": workspace_id, "sample": True, "content": ranked[: max(1, min(int(limit), 20))]}


def content_calendar(path=None, workspace_id: str = "loar") -> dict:
    ensure_social(path, workspace_id)
    with connect(path) as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            "SELECT * FROM content_calendar WHERE workspace_id = ? ORDER BY when_at, id",
            (workspace_id,),
        ).fetchall()
    items = [
        {
            "id": row["id"],
            "channel": row["channel"],
            "title": row["title"],
            "status": row["status"],
            "when": row["when_at"],
            "product": row["product"],
            "posted": row["status"] == "posted",
        }
        for row in rows
    ]
    upcoming = [item for item in items if item["status"] == "planned"]
    return {"workspace_id": workspace_id, "sample": True, "items": items, "next": upcoming[:3], "posted": False}


def brief_lines(path=None, workspace_id: str = "loar") -> dict:
    ranking = top_content(path, workspace_id, limit=1)["content"]
    upcoming = content_calendar(path, workspace_id)["next"]
    if ranking and ranking[0]["sales"]:
        lead = ranking[0]
        drove = f"{lead['channel']} “{lead['title']}” drove ${lead['sales']:.2f}."
    else:
        drove = "No tracked post has driven a sale yet."
    nxt = upcoming[0]["title"] if upcoming else "Plan a short for the next product."
    return {"drove_sales": drove, "next_post": nxt, "posted": False}


def social_request(channel_id: str, env: dict) -> dict | None:
    """The call a live sync would make. The token value is not copied into the result."""
    spec = REQUESTS.get(channel_id)
    if spec is None:
        return None
    if not env.get(spec["secret"]):
        return None
    result = {"url": spec["url"], "auth": spec["auth"], "secret": spec["secret"]}
    if spec.get("also"):
        result["also"] = spec["also"]
    return result


def _shop_target(channel: str, product: str, content_id: str) -> str:
    query = urlencode(
        {
            "utm_source": channel,
            "utm_medium": "social",
            "utm_campaign": product[:40],
            "utm_content": content_id[:80],
        }
    )
    return "/shop?" + query


def _allowed_target(target: str) -> bool:
    if target.startswith("/shop") and not target.startswith("//"):
        return True
    parsed = urlparse(target)
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    stores = load_stores()
    hosts = set()
    for store in stores:
        url = store.get("url")
        if url:
            hosts.add(urlparse(url).netloc.lower())
    return parsed.netloc.lower() in hosts


def build_tracked_link(channel: str, product: str, content_id: str = "", destination: str = "shop", path=None, workspace_id: str = "loar") -> dict:
    ensure_social(path, workspace_id)
    channel = (channel or "").strip().lower()[:40]
    product = (product or "").strip()[:40]
    content_id = (content_id or "").strip()[:80]
    if not channel or not product:
        raise SocialError("channel and product are required")
    if not re.fullmatch(r"[a-z0-9-]{2,40}", channel):
        raise SocialError("Unknown channel")
    if destination in {"", "shop", "store-chief"}:
        target = _shop_target(channel, product, content_id or product)
    else:
        try:
            store = get_store(destination)
        except StoreError as exc:
            raise SocialError("Unknown destination") from exc
        url = store.get("url") or ""
        if not str(url).startswith("https://"):
            raise SocialError("That channel has no public URL to tag")
        query = urlencode({"utm_source": channel, "utm_medium": "social", "utm_campaign": product[:40], "utm_content": (content_id or product)[:80]})
        joiner = "&" if "?" in url else "?"
        target = f"{url}{joiner}{query}"
    if not _allowed_target(target):
        raise SocialError("That destination cannot take a tracked link")
    slug = re.sub(r"[^a-z0-9]+", "-", f"{channel}-{product}".lower()).strip("-")[:28]
    code = slug if len(slug) >= 4 else f"loar-{slug}"
    if not content_id:
        content_id = code
    with connect(path) as conn:
        _ensure_tables(conn)
        existing = conn.execute("SELECT code FROM tracked_links WHERE code = ?", (code,)).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO tracked_links (code, workspace_id, channel, content_id, product, target)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (code, workspace_id, channel, content_id, product, target),
            )
        else:
            conn.execute(
                "UPDATE tracked_links SET channel = ?, content_id = ?, product = ?, target = ? WHERE code = ?",
                (channel, content_id, product, target, code),
            )
    signature = click_signature(code)
    tracked = f"/r/{code}" + (f"?t={signature}" if signature else "")
    return {
        "code": code,
        "path": tracked,
        "target": target,
        "channel": channel,
        "content_id": content_id,
        "product": product,
        "posted": False,
    }


def lookup_link(code: str, path=None) -> dict | None:
    if not _CODE.fullmatch(code or ""):
        return None
    ensure_social(path)
    with connect(path) as conn:
        _ensure_tables(conn)
        row = conn.execute("SELECT * FROM tracked_links WHERE code = ?", (code,)).fetchone()
    if row is None:
        return None
    target = row["target"]
    if not _allowed_target(target):
        return None
    return {"code": row["code"], "target": target, "channel": row["channel"], "content_id": row["content_id"], "workspace_id": row["workspace_id"]}


def reset_clicks() -> None:
    with _click_lock:
        _click_hits.clear()
        _click_seen.clear()


def click_signature(code: str) -> str:
    """Short HMAC for a tracked link. Empty until STORE_CHIEF_MCP_TOKEN is at least 32 characters."""
    key = (os.environ.get("STORE_CHIEF_MCP_TOKEN") or "").strip()
    if len(key) < 32 or not _CODE.fullmatch(code or ""):
        return ""
    digest = hmac.new(key.encode(), f"click:{code}".encode(), hashlib.sha256).hexdigest()
    return digest[:32]


def click_authorized(code: str, token: str) -> bool:
    expected = click_signature(code)
    presented = (token or "").strip()
    if not expected or len(presented) != len(expected):
        return False
    return hmac.compare_digest(presented, expected)


def track_click(code: str, ip: str, path=None, now: float | None = None, count: bool = True) -> dict:
    """Count a real tracked link. Unknown codes write nothing. Repeats from the same address are skipped for 30 seconds, and 30 hits a minute return limited."""
    stamp_now = time.monotonic() if now is None else float(now)
    caller = (ip or "unknown").strip()[:64] or "unknown"
    with _click_lock:
        hits = _click_hits.setdefault(caller, [])
        hits[:] = [item for item in hits if stamp_now - item < _CLICK_WINDOW]
        if len(hits) >= _CLICK_LIMIT:
            return {"status": "limited", "link": None, "counted": False}
        hits.append(stamp_now)
        if len(_click_hits) > 4000:
            for old in list(_click_hits)[:800]:
                _click_hits.pop(old, None)
    link = lookup_link(code, path)
    if link is None:
        return {"status": "missing", "link": None, "counted": False}
    if not count:
        return {"status": "ignored", "link": link, "counted": False}
    key = (caller, link["code"])
    with _click_lock:
        previous = _click_seen.get(key)
        if previous is not None and stamp_now - previous < _CLICK_DEDUPE:
            return {"status": "duplicate", "link": link, "counted": False}
        _click_seen[key] = stamp_now
        if len(_click_seen) > 4000:
            for old in list(_click_seen)[:800]:
                _click_seen.pop(old, None)
    _write_click(link, path)
    return {"status": "counted", "link": link, "counted": True}


def _write_click(link: dict, path) -> None:
    from workshop.ledger import record

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    record(
        {
            "workspace_id": link["workspace_id"],
            "store_id": "store-chief",
            "type": "click",
            "amount": 1,
            "timestamp": stamp,
            "external_id": f"click:{link['code']}:{stamp}",
            "source": "native",
            "title": f"Click on {link['code']}",
            "status": "ok",
            "channel": link["channel"],
            "content_id": link["content_id"],
        },
        path,
    )


def record_click(code: str, path=None, ip: str = "local", now: float | None = None) -> dict | None:
    result = track_click(code, ip, path=path, now=now)
    if result["status"] in {"counted", "duplicate"}:
        return result["link"]
    return None


def draft_post(channel: str, product: str, path=None, workspace_id: str = "loar") -> dict:
    ensure_social(path, workspace_id)
    channel = (channel or "youtube").strip()[:40]
    product = (product or "mini").strip()[:80]
    link = build_tracked_link(channel if re.fullmatch(r"[a-z0-9-]{2,40}", channel) else "youtube", product, path=path, workspace_id=workspace_id)
    body = (
        f"Draft post for {channel}, not posted. Featuring {product}. "
        f"Tracked link {link['path']} stays on this desk until you paste it yourself."
    )
    draft = save_draft(workspace_id, "post", f"{channel} post", body, path)
    draft["posted"] = False
    draft["link"] = link
    return draft


def draft_video_metadata(product: str, path=None, workspace_id: str = "loar") -> dict:
    ensure_social(path, workspace_id)
    product = (product or "mini").strip()[:80]
    link = build_tracked_link("youtube", product, path=path, workspace_id=workspace_id)
    title = f"{product} — cinematic turntable"
    description = (
        f"Draft description, not posted. A slow turn around the {product}. "
        f"The shop link is {link['path']}. Paste it into YouTube yourself."
    )
    shorts = (
        f"Draft Shorts script, not posted. Open on the {product}. "
        "Cut to the printer. End on the shop link. Do not upload it from this desk."
    )
    plan = content_calendar(path, workspace_id)["next"]
    plan_body = "\n".join(
        f"{item['when']}: {item['channel']} — {item['title']} featuring {item['product']}. Draft, not posted."
        for item in plan
    ) or "No planned posts."
    draft = save_draft(workspace_id, "video", title, description + "\n\n" + shorts, path)
    weekly = save_draft(workspace_id, "plan", "Weekly content plan", plan_body, path)
    draft["posted"] = False
    weekly["posted"] = False
    return {
        "title": title,
        "description": description,
        "shorts_script": shorts,
        "weekly_plan": plan,
        "draft": draft,
        "plan_draft": weekly,
        "link": link,
        "posted": False,
    }
