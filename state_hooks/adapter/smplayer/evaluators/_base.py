"""Helpers for smplayer evaluators."""

from __future__ import annotations

import os
from typing import Iterable

from ...core.schema import CanonicalState, EvalResult, Reason
from ...core.state_access import inner_state, meta_get


def playback(s) -> dict:
    return inner_state(s).get("playback", {})


def audio(s) -> dict:
    return inner_state(s).get("audio", {})


def video(s) -> dict:
    return inner_state(s).get("video", {})


def window(s) -> dict:
    return inner_state(s).get("window", {})


def playlist(s) -> dict:
    return inner_state(s).get("playlist", {})


def subtitle(s) -> dict:
    return inner_state(s).get("subtitle", {})


def assert_eq(actual, expected, name: str) -> Reason:
    return Reason(actual == expected,
                  f"{name}: expected {expected!r}, got {actual!r}")


def assert_close(actual: float | None, expected: float, name: str,
                 tol: float = 0.5) -> Reason:
    if actual is None:
        return Reason(False, f"{name}: expected ~{expected}, got None")
    return Reason(abs(actual - expected) <= tol,
                  f"{name}: expected {expected}±{tol}, got {actual}")


def assert_path_eq(actual: str | None, expected_path: str, name: str,
                   *, by_basename: bool = False) -> Reason:
    """Compare file paths. If `by_basename`, only the trailing filename matters
    (useful when the agent loads a file via picker — the absolute path may
    canonicalize differently than what the task asked for)."""
    if actual is None:
        return Reason(False, f"{name}: expected {expected_path!r}, got None")
    if by_basename:
        return Reason(os.path.basename(actual) == os.path.basename(expected_path),
                      f"{name}: expected basename {os.path.basename(expected_path)!r}, "
                      f"got {actual!r}")
    return Reason(os.path.realpath(actual) == os.path.realpath(expected_path),
                  f"{name}: expected {expected_path!r}, got {actual!r}")


def result(*reasons: Reason | Iterable[Reason]) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
