"""
Scaffolded helpers for Brave-browser per-task evaluators.

Evaluators are plain functions:
    def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult

These helpers wrap common Brave state-assertion patterns.
Polymorphic: each helper accepts either a CanonicalState dataclass or its
to_dict() serialisation — route all access through inner_state() / meta_get().

State namespace layout (mirrors BraveAdapter.snapshot()):
  state.browser   — user_agent, online, tab_count, cdp_version
  state.tabs      — list[{id, url, title, type, favicon_url, attached}]
  state.active    — url, origin, pathname, title, referrer, has_focus,
                    visibility_state, scroll, viewport, history_length,
                    cookies_count
  state.brave     — is_brave, ua_brands, ua_platform,
                    rewards.{enabled, supported, initialized},
                    bookmark_count, top_sites
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Iterable

from ...core.schema import CanonicalState, EvalResult, Reason
from ...core.state_access import inner_state, meta_get


# ── namespace accessors ───────────────────────────────────────────────────────

def browser(s: Any) -> dict:
    """Return the state.browser dict."""
    return inner_state(s).get("browser") or {}


def tabs(s: Any) -> list[dict]:
    """Return the state.tabs list."""
    return inner_state(s).get("tabs") or []


def active(s: Any) -> dict:
    """Return the state.active dict (foreground tab probe)."""
    return inner_state(s).get("active") or {}


def brave(s: Any) -> dict:
    """Return the state.brave dict (Brave-specific APIs)."""
    return inner_state(s).get("brave") or {}


def rewards(s: Any) -> dict:
    """Return the state.brave.rewards dict."""
    return brave(s).get("rewards") or {}


# ── tab helpers ───────────────────────────────────────────────────────────────

def find_tab(s: Any, *,
             url_substring: str | None = None,
             host: str | None = None,
             title_substring: str | None = None) -> dict | None:
    """Return the first tab matching the given criteria, or None."""
    for t in tabs(s):
        url   = t.get("url") or ""
        title = t.get("title") or ""
        if url_substring is not None and url_substring not in url:
            continue
        if host is not None and urllib.parse.urlparse(url).hostname != host:
            continue
        if title_substring is not None and title_substring not in title:
            continue
        return t
    return None


def tab_count(s: Any) -> int:
    """Return number of open page tabs."""
    return len(tabs(s))


def active_url(s: Any) -> str | None:
    """Return the URL of the foreground tab."""
    return active(s).get("url")


def active_title(s: Any) -> str | None:
    """Return the title of the foreground tab."""
    return active(s).get("title")


def active_host(s: Any) -> str | None:
    """Return the hostname of the foreground tab's URL, or None."""
    url = active_url(s)
    if not url:
        return None
    return urllib.parse.urlparse(url).hostname or None


# ── Brave-specific accessors ──────────────────────────────────────────────────

def is_brave(s: Any) -> bool | None:
    """True when navigator.brave.isBrave() resolved to true."""
    return brave(s).get("is_brave")


def rewards_enabled(s: Any) -> bool | None:
    """True when Brave Rewards is enabled for this profile."""
    return rewards(s).get("enabled")


def rewards_supported(s: Any) -> bool | None:
    """True when Brave Rewards is available in this build/region."""
    return rewards(s).get("supported")


def rewards_initialized(s: Any) -> bool | None:
    """True when the Brave Rewards wallet has been initialised."""
    return rewards(s).get("initialized")


def bookmark_count(s: Any) -> int | None:
    """Total number of bookmark items (folders excluded) in the profile."""
    return brave(s).get("bookmark_count")


def top_sites(s: Any) -> list | None:
    """List of pinned new-tab speed-dial sites."""
    return brave(s).get("top_sites")


# ── assertion primitives ──────────────────────────────────────────────────────

def assert_eq(actual: Any, expected: Any, name: str) -> Reason:
    return Reason(actual == expected,
                  f"{name}: expected {expected!r}, got {actual!r}")


def assert_truthy(actual: Any, name: str) -> Reason:
    return Reason(bool(actual), f"{name}: expected truthy, got {actual!r}")


def assert_false(actual: Any, name: str) -> Reason:
    return Reason(not bool(actual), f"{name}: expected falsy, got {actual!r}")


def assert_gte(actual: Any, minimum: Any, name: str) -> Reason:
    ok = actual is not None and actual >= minimum
    return Reason(ok, f"{name}: expected >= {minimum}, got {actual!r}")


def assert_host(url: str | None, expected_host: str, name: str) -> Reason:
    if not url:
        return Reason(False,
                      f"{name}: expected host {expected_host!r}, url=None")
    host = urllib.parse.urlparse(url).hostname
    return Reason(host == expected_host,
                  f"{name}: expected host {expected_host!r}, got {host!r}")


def assert_url_substring(url: str | None, substring: str, name: str) -> Reason:
    if not url:
        return Reason(False, f"{name}: url is None, expected to contain {substring!r}")
    return Reason(substring in url,
                  f"{name}: expected {substring!r} in url {url!r}")


def assert_title_contains(title: str | None, substring: str, name: str) -> Reason:
    if not title:
        return Reason(False, f"{name}: title is None")
    return Reason(substring in title,
                  f"{name}: expected {substring!r} in title {title!r}")


def assert_tab_exists(s: Any, *,
                      url_substring: str | None = None,
                      host: str | None = None,
                      title_substring: str | None = None) -> Reason:
    """Assert that a tab matching the criteria is open."""
    tab = find_tab(s, url_substring=url_substring,
                   host=host, title_substring=title_substring)
    criteria = []
    if url_substring:  criteria.append(f"url contains {url_substring!r}")
    if host:           criteria.append(f"host={host!r}")
    if title_substring: criteria.append(f"title contains {title_substring!r}")
    desc = " AND ".join(criteria) or "(any)"
    return Reason(tab is not None,
                  f"tab exists [{desc}]: {'found' if tab else 'not found'}")


# ── result builder ────────────────────────────────────────────────────────────

def result(*reasons: Reason | Iterable[Reason]) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
