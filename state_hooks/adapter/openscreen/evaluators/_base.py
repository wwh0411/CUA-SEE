"""Helpers for Openscreen evaluators."""

from __future__ import annotations

from typing import Iterable

from ...core.schema import CanonicalState, EvalResult, Reason


def app(s: CanonicalState) -> dict:
    return s.state.get("app", {}) or {}


def window(s: CanonicalState) -> dict:
    return s.state.get("window", {}) or {}


def editor(s: CanonicalState) -> dict:
    return s.state.get("editor", {}) or {}


def recording(s: CanonicalState) -> dict:
    return s.state.get("recording", {}) or {}


def windows_of_type(s: CanonicalState, wtype: str) -> list[dict]:
    return [w for w in app(s).get("windows", []) if w.get("type") == wtype]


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
