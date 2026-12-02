"""Helpers for OBS Studio evaluators."""

from __future__ import annotations

from typing import Iterable

from ...core.schema import CanonicalState, EvalResult, Reason


def scenes(s: CanonicalState) -> dict:
    return s.state.get("scenes", {}) or {}


def inputs(s: CanonicalState) -> list[dict]:
    return s.state.get("inputs", []) or []


def recording(s: CanonicalState) -> dict:
    return s.state.get("recording", {}) or {}


def streaming(s: CanonicalState) -> dict:
    return s.state.get("streaming", {}) or {}


def app(s: CanonicalState) -> dict:
    return s.state.get("app", {}) or {}


def find_scene(s: CanonicalState, name: str) -> dict | None:
    for sc in scenes(s).get("scenes", []) or []:
        if sc.get("sceneName") == name:
            return sc
    return None


def find_input(s: CanonicalState, *, name: str | None = None,
               kind: str | None = None) -> dict | None:
    for inp in inputs(s):
        if name is not None and inp.get("inputName") == name:
            return inp
        if kind is not None and inp.get("inputKind") == kind:
            return inp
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
