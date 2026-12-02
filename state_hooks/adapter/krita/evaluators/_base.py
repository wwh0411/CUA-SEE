"""Helpers for Krita evaluators."""

from __future__ import annotations

from typing import Iterable

from ...core.schema import CanonicalState, EvalResult, Reason


def active_document(s: CanonicalState) -> dict | None:
    return s.state.get("active_document")


def layers(s: CanonicalState) -> list[dict]:
    doc = active_document(s) or {}
    return doc.get("layers") or []


def view(s: CanonicalState) -> dict | None:
    return s.state.get("view")


def find_layer(s: CanonicalState, name: str) -> dict | None:
    for l in layers(s):
        if l.get("name") == name:
            return l
    return None


def assert_eq(actual, expected, name: str) -> Reason:
    return Reason(actual == expected,
                  f"{name}: expected {expected!r}, got {actual!r}")


def result(*reasons: Reason | Iterable[Reason]) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
