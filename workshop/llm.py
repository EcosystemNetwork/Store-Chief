"""Model providers. Demo fixtures are the default. Grok is an OpenAI-compatible call."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from workshop.pricing import money

DEFAULT_BASE_URL = "https://api.x.ai/v1"
DEFAULT_MODEL = "grok-4.7"


class ModelError(RuntimeError):
    pass


def parse_json_object(text: str) -> dict:
    body = (text or "").strip()
    if body.startswith("```"):
        body = re.sub(r"^```(?:json)?\s*", "", body)
        body = re.sub(r"\s*```$", "", body)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        start = body.find("{")
        end = body.rfind("}")
        if start < 0 or end <= start:
            raise ModelError("Model output was not JSON") from None
        try:
            data = json.loads(body[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ModelError("Model output was not JSON") from exc
    if not isinstance(data, dict):
        raise ModelError("Model output was not a JSON object")
    return data


def _clip(value: object, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def local_demand_note(payload: dict) -> dict:
    return {
        "audience": _clip(payload.get("audience"), 180),
        "summary": _clip(payload.get("summary"), 500),
        "demand_score": int(payload.get("demand_score") or 0),
    }


def local_store_copy(payload: dict) -> dict:
    products = payload.get("products") or []
    blurbs = {}
    for product in products:
        description = " ".join(str(product.get("description") or "").split())
        if len(description) > 170:
            trimmed = description[:167].rsplit(" ", 1)[0].rstrip(",.;")
            description = trimmed + "."
        blurbs[str(product["id"])] = description or str(product.get("title") or "")
    headline = _clip(payload.get("brief"), 70)
    if headline:
        headline = headline[:1].upper() + headline[1:]
    return {
        "headline": headline or "The workshop edit",
        "subhead": _clip(payload.get("note"), 240),
        "blurbs": blurbs,
    }


def demo_complete(task: str, payload: dict) -> dict:
    if task == "demand":
        return local_demand_note(payload)
    if task == "store_copy":
        return local_store_copy(payload)
    raise ModelError(f"Unknown model task {task}")


def _demand_prompt(payload: dict) -> tuple[str, str]:
    cap = payload.get("price_cap")
    cap_txt = money(cap) if isinstance(cap, (int, float)) else "none"
    system = (
        "You write a short merchandising note for a catalog buyer. "
        "Return a JSON object with keys audience (string), summary (string), and demand_score (integer 0-100). "
        "Do not invent sales figures, rankings, or certificates. Do not mention API keys."
    )
    user = (
        f"Brief: {payload.get('brief')}\n"
        f"Price cap already parsed: {cap_txt}\n"
        f"Keywords already parsed: {', '.join(payload.get('keywords') or [])}\n"
        "Refine the audience and summary wording only. The price cap is fixed."
    )
    return system, user


def _copy_prompt(payload: dict) -> tuple[str, str]:
    system = (
        "You write storefront copy from supplied catalog text. "
        "Return a JSON object with keys headline (string, max 70 chars), subhead (string, max 200 chars), "
        "and blurbs (object mapping product id to one sentence, max 170 chars). "
        "Use only facts present in the product descriptions. Do not invent specs, discounts, or awards."
    )
    public = []
    for product in payload.get("products") or []:
        public.append(
            {
                "id": product.get("id"),
                "title": product.get("title"),
                "category": product.get("category"),
                "price": product.get("final_price"),
                "description": product.get("description"),
            }
        )
    user = (
        f"Brief: {payload.get('brief')}\n"
        f"Assortment note: {payload.get('note')}\n"
        f"Products: {json.dumps(public)}\n"
        "The subhead must stay consistent with the assortment note."
    )
    return system, user


def validate_demand(data: dict, fallback: dict) -> dict:
    score = data.get("demand_score", fallback["demand_score"])
    try:
        score_int = int(score)
    except (TypeError, ValueError):
        score_int = int(fallback["demand_score"])
    score_int = max(0, min(100, score_int))
    audience = _clip(data.get("audience"), 180) or fallback["audience"]
    summary = _clip(data.get("summary"), 500) or fallback["summary"]
    return {"audience": audience, "summary": summary, "demand_score": score_int}


def validate_copy(data: dict, fallback: dict, product_ids: list[str]) -> dict:
    headline = _clip(data.get("headline"), 70) or fallback["headline"]
    subhead = _clip(data.get("subhead"), 240) or fallback["subhead"]
    raw_blurbs = data.get("blurbs") if isinstance(data.get("blurbs"), dict) else {}
    blurbs = dict(fallback["blurbs"])
    for product_id in product_ids:
        text = _clip(raw_blurbs.get(product_id) or raw_blurbs.get(str(product_id)), 170)
        if text:
            blurbs[str(product_id)] = text
    return {"headline": headline, "subhead": subhead, "blurbs": blurbs}


def complete_live(task: str, payload: dict, api_key: str, base_url: str, model: str) -> dict:
    if task == "demand":
        system, user = _demand_prompt(payload)
        fallback = local_demand_note(payload)
    elif task == "store_copy":
        system, user = _copy_prompt(payload)
        fallback = local_store_copy(payload)
    else:
        raise ModelError(f"Unknown model task {task}")
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps(
        {
            "model": model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "store-chief/0.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise ModelError(f"Model request failed ({exc.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ModelError(f"Model request failed ({type(exc).__name__})") from None
    try:
        parsed = json.loads(raw)
        content = parsed["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise ModelError("Model response was unreadable") from exc
    data = parse_json_object(content)
    if task == "demand":
        return validate_demand(data, fallback)
    ids = [str(product["id"]) for product in payload.get("products") or []]
    return validate_copy(data, fallback, ids)


def provider_settings() -> tuple[str, str]:
    return os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL), os.environ.get("LLM_MODEL", DEFAULT_MODEL)
