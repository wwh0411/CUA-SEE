"""Helpers for Zotero evaluators."""

from __future__ import annotations

from typing import Iterable

from ...core.schema import CanonicalState, EvalResult, Reason


def items(s: CanonicalState) -> list[dict]:
    return s.state.get("items", []) or []


def collections(s: CanonicalState) -> list[dict]:
    return s.state.get("collections", []) or []


def tags(s: CanonicalState) -> list[dict]:
    return s.state.get("tags", []) or []


def attachments(s: CanonicalState) -> list[dict]:
    return s.state.get("attachments", []) or []


def annotations(s: CanonicalState) -> list[dict]:
    return s.state.get("annotations", []) or []


def find_item(s: CanonicalState, *, title: str | None = None,
              id: int | None = None) -> dict | None:
    for it in items(s):
        if id is not None and it.get("id") == id:
            return it
        if title is not None and it.get("fields", {}).get("title") == title:
            return it
    return None


def find_collection(s: CanonicalState, name: str) -> dict | None:
    for col in collections(s):
        if col.get("name") == name:
            return col
    return None


def assert_eq(actual, expected, name: str) -> Reason:
    return Reason(actual == expected,
                  f"{name}: expected {expected!r}, got {actual!r}")


def assert_contains(haystack: str | None, needle: str, name: str) -> Reason:
    if haystack is None:
        return Reason(False, f"{name}: expected to contain {needle!r}, got None")
    return Reason(needle in haystack,
                  f"{name}: expected substring {needle!r}, got {haystack!r}")


def assert_color(actual: str | None, expected_hex: str, name: str) -> Reason:
    """Compare hex color codes, normalizing case and #-prefix."""
    if actual is None:
        return Reason(False, f"{name}: expected color {expected_hex!r}, got None")
    a = actual.lower().lstrip("#")
    e = expected_hex.lower().lstrip("#")
    return Reason(a == e, f"{name}: expected color {expected_hex!r}, got {actual!r}")


def result(*reasons: Reason | Iterable[Reason]) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
