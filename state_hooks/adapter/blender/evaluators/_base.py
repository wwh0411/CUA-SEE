"""Helpers for Blender evaluators."""

from __future__ import annotations

import math
from typing import Iterable

from ...core.schema import CanonicalState, EvalResult, Reason


def app(s: CanonicalState) -> dict:
    return s.state.get("app", {}) or {}


def scene(s: CanonicalState) -> dict:
    return s.state.get("scene", {}) or {}


def objects(s: CanonicalState) -> list[dict]:
    return s.state.get("objects", []) or []


def selection(s: CanonicalState) -> dict:
    return s.state.get("selection", {}) or {}


def materials(s: CanonicalState) -> list[dict]:
    return s.state.get("materials", []) or []


def find_object(s: CanonicalState, name: str) -> dict | None:
    for o in objects(s):
        if o.get("name") == name:
            return o
    return None


def find_modifier(obj: dict | None, *, type: str | None = None,
                  name: str | None = None) -> dict | None:
    if obj is None:
        return None
    for m in obj.get("modifiers", []) or []:
        if type is not None and m.get("type") != type:
            continue
        if name is not None and m.get("name") != name:
            continue
        return m
    return None


def assert_eq(actual, expected, name: str) -> Reason:
    return Reason(actual == expected,
                  f"{name}: expected {expected!r}, got {actual!r}")


def assert_close(actual: float | None, expected: float, name: str,
                 tol: float = 1e-3) -> Reason:
    if actual is None:
        return Reason(False, f"{name}: expected ~{expected}, got None")
    return Reason(abs(actual - expected) <= tol,
                  f"{name}: expected {expected}±{tol}, got {actual}")


def assert_vec_close(actual: list | None, expected: list, name: str,
                     tol: float = 1e-3) -> Reason:
    if actual is None or len(actual) != len(expected):
        return Reason(False, f"{name}: expected vec {expected}, got {actual}")
    ok = all(math.isfinite(a) and abs(a - e) <= tol for a, e in zip(actual, expected))
    return Reason(ok, f"{name}: expected {expected}±{tol}, got {actual}")


def result(*reasons: Reason | Iterable[Reason]) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
