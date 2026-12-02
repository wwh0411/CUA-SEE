"""Helpers for VSCodium evaluators."""

from __future__ import annotations

import os
from typing import Iterable

from ...core.schema import CanonicalState, EvalResult, Reason


def workspace(s: CanonicalState) -> dict:
    return s.state.get("workspace", {}) or {}


def editors(s: CanonicalState) -> dict:
    return s.state.get("editors", {}) or {}


def tabs(s: CanonicalState) -> list[dict]:
    return editors(s).get("tabs", []) or []


def active_tab(s: CanonicalState) -> dict | None:
    return editors(s).get("active")


def sidebar(s: CanonicalState) -> dict:
    return s.state.get("sidebar", {}) or {}


def terminals(s: CanonicalState) -> dict:
    return s.state.get("terminals", {}) or {}


def git(s: CanonicalState) -> dict:
    return s.state.get("git", {}) or {}


def problems(s: CanonicalState) -> dict:
    return s.state.get("problems", {}) or {}


def cursor(s: CanonicalState) -> dict:
    return editors(s).get("cursor", {}) or {}


def find_tab(s: CanonicalState, *, name: str | None = None,
             path_basename: str | None = None) -> dict | None:
    for t in tabs(s):
        if name is not None and t.get("name") == name:
            return t
        if path_basename is not None:
            p = t.get("path") or ""
            if os.path.basename(p) == path_basename:
                return t
            # `name` is the displayed filename; check that too
            if t.get("name") == path_basename:
                return t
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
