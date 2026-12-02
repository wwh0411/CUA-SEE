"""Helpers for JupyterLab evaluators."""

from __future__ import annotations

import os
from typing import Iterable

from ...core.schema import CanonicalState, EvalResult, Reason


def server(s: CanonicalState) -> dict:
    return s.state.get("server", {}) or {}


def contents(s: CanonicalState) -> dict:
    return s.state.get("contents", {}) or {}


def sessions(s: CanonicalState) -> list[dict]:
    return s.state.get("sessions", []) or []


def kernels(s: CanonicalState) -> list[dict]:
    return s.state.get("kernels", []) or []


def terminals(s: CanonicalState) -> list[dict]:
    return s.state.get("terminals", []) or []


def workspaces(s: CanonicalState) -> dict:
    return s.state.get("workspaces", {}) or {}


def find_session(s: CanonicalState, *, path: str | None = None,
                 path_basename: str | None = None) -> dict | None:
    for sess in sessions(s):
        sp = sess.get("path")
        if path is not None and sp == path:
            return sess
        if path_basename is not None and sp is not None and \
           os.path.basename(sp) == path_basename:
            return sess
    return None


def find_content(s: CanonicalState, *, name: str | None = None,
                 path: str | None = None) -> dict | None:
    for f in contents(s).get("entries", []):
        if name is not None and f.get("name") == name:
            return f
        if path is not None and f.get("path") == path:
            return f
    return None


def assert_eq(actual, expected, name: str) -> Reason:
    return Reason(actual == expected,
                  f"{name}: expected {expected!r}, got {actual!r}")


def assert_truthy(value, name: str) -> Reason:
    return Reason(bool(value), f"{name}: expected truthy, got {value!r}")


def result(*reasons: Reason | Iterable[Reason]) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
