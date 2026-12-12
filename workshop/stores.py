"""LOAR store records. Names of secrets only. No passwords, no email addresses."""

from __future__ import annotations

import json
import re
from pathlib import Path

_DATA = Path(__file__).resolve().parent / "data"
_BRAND_DIR = Path(__file__).resolve().parent / "brands" / "loar"
_SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_STORE_ID = re.compile(r"^[a-z0-9-]{1,40}$")
_FORBIDDEN = ("password", "gmail.com", "secret_value", "api_key=", "begin private")


class StoreError(KeyError):
    pass


def brand_dir() -> Path:
    return _BRAND_DIR


def load_brand() -> dict:
    return json.loads((_DATA / "loar_brand.json").read_text(encoding="utf-8"))


def load_catalog() -> list[dict]:
    return json.loads((_DATA / "loar_catalog.json").read_text(encoding="utf-8"))


def _check_safe(payload: object) -> None:
    blob = json.dumps(payload).lower()
    for needle in _FORBIDDEN:
        if needle in blob:
            raise StoreError("Store data contains a credential-like value")


def load_stores() -> list[dict]:
    stores = json.loads((_DATA / "loar_stores.json").read_text(encoding="utf-8"))
    _check_safe(stores)
    seen: set[str] = set()
    for store in stores:
        if not _STORE_ID.fullmatch(store.get("id") or ""):
            raise StoreError("A store id is not a slug")
        if store["id"] in seen:
            raise StoreError(f"Duplicate store {store['id']}")
        seen.add(store["id"])
        url = store.get("url")
        if url is not None and not str(url).startswith("https://"):
            raise StoreError(f"{store['id']} has a non-https url")
        for name in store.get("secret_names") or []:
            if not _SECRET_NAME.fullmatch(name):
                raise StoreError(f"{store['id']} has a secret name that is not an env var")
    return stores


def get_store(store_id: str) -> dict:
    if not _STORE_ID.fullmatch(store_id or ""):
        raise StoreError(store_id or "")
    for store in load_stores():
        if store["id"] == store_id:
            return store
    raise StoreError(store_id)


def sign_in_label(store: dict) -> str:
    kind = store.get("sign_in")
    if kind == "google":
        return "Google sign-in. No password is stored."
    if kind == "vault":
        names = ", ".join(store.get("secret_names") or []) or "a 1Password item"
        return f"Login is referenced as {names}. The value is not in this desk."
    if kind == "email":
        return "Email sign-in only. No account was created, and no password is stored."
    if kind == "existing":
        return "Existing account. No password is stored here."
    return "No sign-in is stored."
