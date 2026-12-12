"""Stripe stays with the payments agent. Demo checkout does not call Stripe."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from workshop.commerce import CommerceError
from workshop.secrets import child_env, load_vault
from workshop.config import project_root


def verify_stripe_signature(payload: bytes, header: str, secret: str, tolerance: int = 300, now: float | None = None) -> bool:
    """Stripe's v1 signature. Returns false for anything malformed. Never logs the secret."""
    if not payload or not header or not secret:
        return False
    parts = {}
    for piece in header.split(","):
        if "=" not in piece:
            continue
        key, value = piece.split("=", 1)
        parts.setdefault(key.strip(), []).append(value.strip())
    timestamps = parts.get("t") or []
    signatures = parts.get("v1") or []
    if not timestamps or not signatures:
        return False
    try:
        stamp = int(timestamps[0])
    except ValueError:
        return False
    current = time.time() if now is None else now
    if abs(current - stamp) > tolerance:
        return False
    signed = f"{stamp}.".encode("utf-8") + payload
    expected = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, candidate) for candidate in signatures)


def create_checkout_session(secret: str, amount_cents: int, currency: str, success_url: str, cancel_url: str, order_id: str) -> dict:
    """Open a Stripe Checkout session. The caller must already be the payments agent."""
    if not secret or amount_cents < 50:
        raise CommerceError("Stripe checkout was not started")
    body = urllib.parse.urlencode(
        {
            "mode": "payment",
            "success_url": success_url,
            "cancel_url": cancel_url,
            "client_reference_id": order_id,
            "line_items[0][quantity]": "1",
            "line_items[0][price_data][currency]": currency,
            "line_items[0][price_data][unit_amount]": str(int(amount_cents)),
            "line_items[0][price_data][product_data][name]": "LOAR draft",
        }
    ).encode("utf-8")
    base = os.environ.get("STRIPE_API_BASE", "https://api.stripe.com").rstrip("/")
    request = urllib.request.Request(
        base + "/v1/checkout/sessions",
        data=body,
        headers={
            "Authorization": f"Bearer {secret}",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "store-chief/0.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise CommerceError(f"Stripe checkout failed ({exc.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise CommerceError(f"Stripe checkout failed ({type(exc).__name__})") from None
    session_id = payload.get("id")
    url = payload.get("url")
    if not session_id or not url:
        raise CommerceError("Stripe checkout failed")
    return {"id": session_id, "url": url}


def handle_payments(request: dict) -> tuple[dict, str]:
    task = request.get("task")
    payload = request.get("payload") or {}
    mode = os.environ.get("WORKSHOP_MODE", "demo")
    if task == "charge":
        if mode != "live":
            return {"accepted": True, "charged": False, "provider": "demo"}, "Demo checkout. No card was charged."
        secret = os.environ.get("STRIPE_SECRET_KEY", "")
        amount = payload.get("amount")
        try:
            cents = int(round(float(amount) * 100))
        except (TypeError, ValueError) as exc:
            raise CommerceError("Amount is not valid") from exc
        session = create_checkout_session(
            secret,
            cents,
            str(payload.get("currency") or "usd"),
            str(payload.get("success_url") or "https://loar.fun"),
            str(payload.get("cancel_url") or "https://loar.fun"),
            str(payload.get("order_id") or ""),
        )
        return {"accepted": True, "charged": False, "provider": "stripe", "session_id": session["id"]}, "Opened a Stripe test checkout. The card was not charged by this desk."
    if task == "verify_webhook":
        import base64

        try:
            raw = base64.b64decode(payload.get("body_b64") or "", validate=True)
        except (ValueError, TypeError):
            return {"valid": False}, "Webhook signature was rejected."
        secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
        valid = verify_stripe_signature(raw, str(payload.get("signature") or ""), secret)
        return {"valid": valid}, "Webhook checked."
    raise CommerceError("Unknown payments task")


def collect_demo_payment(amount: float, currency: str = "usd") -> dict:
    """Ask the payments process to accept a demo checkout. It does not contact Stripe."""
    vault = load_vault("demo")
    env = child_env("payments", vault, {"WORKSHOP_MODE": "demo"})
    body = json.dumps(
        {"agent": "payments", "task": "charge", "payload": {"amount": amount, "currency": currency}}
    )
    completed = subprocess.run(
        [sys.executable, "-m", "workshop.worker"],
        input=body,
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(project_root()),
        check=False,
    )
    try:
        parsed = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise CommerceError("Payments agent did not answer") from exc
    if not parsed.get("ok"):
        raise CommerceError("Payments agent did not accept the checkout")
    result = parsed.get("result") or {}
    if result.get("charged") or result.get("provider") != "demo" or not result.get("accepted"):
        raise CommerceError("Demo checkout cannot record a real charge")
    blob = completed.stdout + (completed.stderr or "")
    for value in vault.values.values():
        if value and value in blob:
            raise CommerceError("Payments output was rejected")
    return {"accepted": True, "charged": False, "provider": "demo"}
