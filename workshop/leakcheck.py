"""Scan text for secret values. Reports counts and names, never the values."""

from __future__ import annotations


def _usable(value: str) -> bool:
    return isinstance(value, str) and len(value) >= 8


def find_leaks(blobs: list[tuple[str, str]], values: dict[str, str]) -> list[dict]:
    """Return one record per secret name whose value appears in any blob.

    `blobs` is a list of (label, text) pairs. The label is an agent or file group.
    """
    leaks: list[dict] = []
    for name, value in values.items():
        if not _usable(value):
            continue
        agents = sorted({label for label, text in blobs if text and value in text})
        if agents:
            leaks.append({"name": name, "agents": agents})
    return leaks


def redact(text: str, values: dict[str, str]) -> str:
    if not text:
        return text
    redacted = text
    # Longer values first so a short token cannot leave a longer one half-replaced.
    ordered = sorted((value for value in values.values() if _usable(value)), key=len, reverse=True)
    for value in ordered:
        if value in redacted:
            redacted = redacted.replace(value, "[redacted]")
    return redacted


def leak_line(count: int) -> str:
    return f"secrets leaked: {count}"
