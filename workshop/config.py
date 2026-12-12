"""Shared constants. Secret names live here so the policy has one source of truth."""

from __future__ import annotations

import os
from pathlib import Path

__all__ = [
    "ALL_SECRET_NAMES",
    "COST_RATIO",
    "DEFAULT_BRIEF",
    "FAKESTORE_PRODUCTS_URL",
    "MARGIN_FLOOR",
    "POLICY",
    "SHOPIFY_API_VERSION",
    "project_root",
    "runs_root",
]

# Public ids, not secrets. Cults3D basic auth uses the nickname LOAR.
# MyMiniFactory's published client id for this desk is store_chief.
CULTS3D_USERNAME = "LOAR"
MYMINIFACTORY_CLIENT_ID = "store_chief"

# Names only. Values are never written next to these constants.
POLICY: dict[str, tuple[str, ...]] = {
    "chief": (),
    "demand": ("MARKET_DATA_API_KEY",),
    "sourcing": ("CATALOG_API_KEY", "SHOPIFY_ADMIN_TOKEN"),
    "pricing": ("COMPETITOR_API_KEY",),
    "builder": (),
    "ops": ("ORDER_WEBHOOK_SECRET",),
    "payments": ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET"),
    "model-gateway": ("XAI_API_KEY",),
    # 1Password Environments. Create these before the service account.
    "research": ("XAI_API_KEY",),
    "listings": (
        "ETSY_KEYSTRING",
        "ETSY_ACCESS_TOKEN",
        "EBAY_CLIENT_ID",
        "EBAY_CLIENT_SECRET",
        "GUMROAD_ACCESS_TOKEN",
        "CULTS3D_API_KEY",
        "MYMINIFACTORY_ACCESS_TOKEN",
    ),
    "tracker": (
        "KOFI_VERIFICATION_TOKEN",
        "PATREON_ACCESS_TOKEN",
        "PATREON_CLIENT_ID",
        "PATREON_CLIENT_SECRET",
        "ETSY_READONLY_ACCESS_TOKEN",
        "EBAY_READONLY_ACCESS_TOKEN",
        "GUMROAD_READONLY_ACCESS_TOKEN",
        "GMAIL_ACCESS_TOKEN",
    ),
    # Compared to the MCP bearer header. Never written to the ledger or a log.
    "mcp": ("STORE_CHIEF_MCP_TOKEN",),
    # 1Password Environment social. Create it before the service account.
    "social": (
        "YOUTUBE_API_KEY",
        "YOUTUBE_OAUTH_TOKEN",
        "X_BEARER_TOKEN",
        "TIKTOK_ACCESS_TOKEN",
        "META_ACCESS_TOKEN",
        "PINTEREST_ACCESS_TOKEN",
        "DISCORD_BOT_TOKEN",
    ),
    "content": (
        "YOUTUBE_API_KEY",
        "YOUTUBE_OAUTH_TOKEN",
        "X_BEARER_TOKEN",
        "TIKTOK_ACCESS_TOKEN",
        "META_ACCESS_TOKEN",
        "PINTEREST_ACCESS_TOKEN",
        "DISCORD_BOT_TOKEN",
    ),
}

# Observed so a leaked service-account token is caught even though no agent receives it.
ALL_SECRET_NAMES: tuple[str, ...] = tuple(
    dict.fromkeys(
        [name for names in POLICY.values() for name in names] + ["OP_SERVICE_ACCOUNT_TOKEN"]
    )
)

COST_RATIO = 0.62
MARGIN_FLOOR = 0.30

DEFAULT_BRIEF = "holiday gifts for gamers under $50"
FAKESTORE_PRODUCTS_URL = "https://fakestoreapi.com/products"
SHOPIFY_API_VERSION = "2024-10"

# Passed through to every specialist. Anything else in the parent environment stays there.
SAFE_ENV_KEYS = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "USER",
    "LOGNAME",
    "TMPDIR",
    "TMP",
    "TEMP",
    "SYSTEMROOT",
    "COMSPEC",
)


def project_root() -> Path:
    env = os.environ.get("WORKSHOP_HOME")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists() and (parent / "workshop").is_dir():
            return parent
    return Path.cwd()


def runs_root() -> Path:
    override = os.environ.get("WORKSHOP_RUNS_DIR")
    if override:
        return Path(override).resolve()
    return project_root() / "var" / "runs"
