"""Helpers for chromium-family evaluators."""

from __future__ import annotations

import urllib.parse
from typing import Iterable

from ...core.schema import CanonicalState, EvalResult, Reason


def browser(s: CanonicalState) -> dict:
    return s.state.get("browser", {}) or {}


def tabs(s: CanonicalState) -> list[dict]:
    return s.state.get("tabs", []) or []


def active(s: CanonicalState) -> dict:
    return s.state.get("active", {}) or {}


def find_tab(s: CanonicalState, *, url_substring: str | None = None,
             host: str | None = None,
             title_substring: str | None = None) -> dict | None:
    for t in tabs(s):
        url = t.get("url") or ""
        title = t.get("title") or ""
        if url_substring is not None and url_substring not in url:
            continue
        if host is not None and urllib.parse.urlparse(url).hostname != host:
            continue
        if title_substring is not None and title_substring not in title:
            continue
        return t
    return None


def assert_eq(actual, expected, name: str) -> Reason:
    return Reason(actual == expected,
                  f"{name}: expected {expected!r}, got {actual!r}")


def assert_host(url: str | None, expected_host: str, name: str) -> Reason:
    if not url:
        return Reason(False, f"{name}: expected host {expected_host!r}, got url=None")
    host = urllib.parse.urlparse(url).hostname
    return Reason(host == expected_host,
                  f"{name}: expected host {expected_host!r}, got {host!r} (url={url})")


def result(*reasons: Reason | Iterable[Reason]) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
