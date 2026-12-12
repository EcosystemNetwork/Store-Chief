"""Chief of Staff advisor. Drafts stay drafts until the owner approves. Nothing is posted."""

from __future__ import annotations

from workshop.ledger import approve_draft, listing_health, query, save_draft, summary

WORKSPACES = {
    "loar": {
        "name": "LOAR",
        "kind": "demo",
        "blurb": "Built-in demo. AI cinematic universes and 3D files. The home store is Store Chief.",
    },
}


def brief(path=None, workspace_id: str = "loar") -> dict:
    totals = summary(path, workspace_id=workspace_id)
    health = listing_health(path, workspace_id)
    anomalies = []
    if totals["refunds"] > 0:
        anomalies.append(f"Refunds of ${totals['refunds']:.2f} came out of profit.")
    if health:
        anomalies.append(f"{len(health)} listings need a photo, tags, a price, or more stock.")
    if totals["ads"] > 0 and totals["profit"] < totals["sales"] * 0.5:
        anomalies.append("Ad spend is eating the margin. Profit is under half of sales.")
    from workshop.social import brief_lines

    from workshop.units import insight

    social = brief_lines(path, workspace_id)
    compared = insight(path, workspace_id)
    name = WORKSPACES.get(workspace_id, {}).get("name", workspace_id)
    todo = totals["todos"][:3]
    next_step = social["next_post"] or (todo[0]["title"] if todo else "Connect a channel or import a CSV.")
    return {
        "workspace_id": workspace_id,
        "headline": f"{name}: profit ${totals['profit']:.2f} on ${totals['sales']:.2f} sales",
        "summary": (
            f"Sales ${totals['sales']:.2f}, fees ${totals['fees']:.2f}, goods ${totals['cogs']:.2f}, "
            f"shipping ${totals['shipping']:.2f}, ads ${totals['ads']:.2f}, tax set aside ${totals['tax_set_aside']:.2f}, "
            f"refunds ${totals['refunds']:.2f}. Profit ${totals['profit']:.2f}. "
            f"Social: {social['drove_sales']} Next post: {next_step} "
            f"{compared['line']}"
        ),
        "drove_sales": social["drove_sales"],
        "next_post": social["next_post"],
        "units": compared,
        "anomalies": anomalies,
        "todos": [item["title"] for item in todo],
        "profit": totals["profit"],
        "sales": totals["sales"],
        "sample": totals["sample"],
    }


def answer(question: str, path=None, workspace_id: str = "loar") -> dict:
    text = (question or "").strip().lower()
    totals = summary(path, workspace_id=workspace_id)
    health = listing_health(path, workspace_id)
    if any(word in text for word in ("profit", "margin", "make")):
        body = (
            f"Profit is ${totals['profit']:.2f}. That is sales ${totals['sales']:.2f} "
            f"minus fees, goods, shipping, ads, tax set aside, and refunds."
        )
    elif "refund" in text:
        body = f"Refunds total ${totals['refunds']:.2f}."
    elif any(word in text for word in ("stock", "inventory", "listing")):
        if not health:
            body = "No listing health alerts."
        else:
            body = "; ".join(f"{item['title']}: {', '.join(item['problems'])}" for item in health)
    elif any(word in text for word in ("youtube", "social", "post", "video", "content")):
        from workshop.social import brief_lines

        social = brief_lines(path, workspace_id)
        body = f"{social['drove_sales']} Next post: {social['next_post']} Nothing is posted from this desk."
    elif any(word in text for word in ("message", "review", "inbox")):
        inbox = query(path, workspace_id=workspace_id, limit=20)
        notes = [row["title"] for row in inbox if row["type"] in {"message", "review"}]
        body = " ".join(notes) if notes else "No buyer messages or reviews in this workspace."
    else:
        body = brief(path, workspace_id)["summary"]
    return {"answer": body, "posted": False, "workspace_id": workspace_id}


def draft_for(workspace_id: str, kind: str, path=None) -> dict:
    if kind == "reply":
        inbox = query(path, workspace_id=workspace_id, kind="message", limit=5)
        subject = inbox[0]["title"] if inbox else "the latest buyer note"
        body = (
            f"Draft reply, not sent: Thanks for writing about {subject}. "
            "I'll confirm the details before anything ships."
        )
        title = "Reply draft"
    else:
        body = (
            "Draft listing, not posted. Title, price, and tags are a suggestion. "
            "Approve it here, then paste it yourself."
        )
        title = "Listing draft"
    draft = save_draft(workspace_id, kind if kind in {"reply", "listing"} else "listing", title, body, path)
    draft["posted"] = False
    return draft


def approve(draft_id: int, path=None) -> dict:
    draft = approve_draft(draft_id, path)
    if draft["posted"]:
        raise RuntimeError("A draft was marked sent")
    return draft
