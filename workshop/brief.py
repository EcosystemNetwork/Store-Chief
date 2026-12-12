"""Turn a one-line brief into a price cap, keywords, and category hints."""

from __future__ import annotations

import re

STOP = {
    "for",
    "the",
    "and",
    "under",
    "with",
    "from",
    "holiday",
    "gifts",
    "gift",
    "gifting",
    "shop",
    "store",
    "buy",
    "buying",
    "people",
    "who",
    "are",
    "all",
    "per",
    "than",
    "less",
    "below",
    "over",
    "into",
    "your",
    "our",
    "this",
    "that",
}

SYNONYMS: tuple[tuple[set[str], tuple[str, ...]], ...] = (
    (
        {"gamer", "gamers", "gaming", "game", "games"},
        ("gaming", "game", "playstation", "drive", "monitor", "ssd", "laptop", "electronics"),
    ),
    (
        {"jacket", "jackets", "coat", "coats", "winter", "outerwear"},
        ("jacket", "coat", "winter"),
    ),
    (
        {"jewel", "jewelry", "jewellery", "jewelery", "ring", "necklace"},
        ("jewel", "ring", "gold"),
    ),
    (
        {"shirt", "shirts", "tee", "tees", "clothing", "clothes"},
        ("shirt", "cotton"),
    ),
)


def clean_brief(brief: str) -> str:
    text = " ".join(str(brief or "").split())
    if not text:
        raise ValueError("Brief is empty")
    if len(text) > 240:
        raise ValueError("Brief must be 240 characters or fewer")
    return text


def _uniq(items: list[str]) -> list[str]:
    seen: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.append(item)
    return seen


def parse_brief(brief: str) -> dict:
    text = clean_brief(brief)
    words = re.findall(r"[a-z0-9]+", text.lower())
    keywords = [word for word in words if word not in STOP and not word.isdigit() and len(word) >= 3]
    wordset = set(words)
    extra: list[str] = []
    for triggers, adds in SYNONYMS:
        if wordset & triggers:
            extra.extend(adds)
    categories: list[str] = []
    if wordset & {"gamer", "gamers", "gaming", "game", "games", "electronics", "ssd", "monitor", "laptop"}:
        categories.append("electronics")
    if wordset & {"jacket", "jackets", "coat", "coats", "shirt", "shirts", "clothing", "clothes", "winter"}:
        categories.extend(["men's clothing", "women's clothing"])
    if wordset & {"jewel", "jewelry", "jewellery", "jewelery", "ring", "necklace", "gold"}:
        categories.append("jewelery")
    cap_match = re.search(r"(?:under|below|less than)\s*\$?\s*(\d{1,5})", text.lower())
    if not cap_match:
        cap_match = re.search(r"\$\s*(\d{1,5})", text.lower())
    price_cap = float(cap_match.group(1)) if cap_match else None
    return {
        "brief": text,
        "keywords": _uniq(keywords + extra),
        "categories": _uniq(categories),
        "price_cap": price_cap,
    }


def demand_score(parsed: dict) -> int:
    score = 58 + min(24, 3 * len(parsed["keywords"]))
    if parsed["price_cap"] is not None:
        score += 6
    return max(40, min(92, score))


def audience_line(parsed: dict) -> str:
    focus = ", ".join(parsed["keywords"][:3]) or "this brief"
    return f"Shoppers looking for {focus}."


def demand_summary(parsed: dict, score: int) -> str:
    cap = parsed["price_cap"]
    cap_txt = f" The price cap read from the brief is ${cap:.0f}." if cap is not None else " No numeric price cap was set."
    keys = ", ".join(parsed["keywords"][:6]) or "none"
    return (
        f"Niche reading for “{parsed['brief']}”. Search focus: {keys}. "
        f"Workshop demand score {score}/100, taken from the brief rather than an outside trend feed."
        f"{cap_txt}"
    )
