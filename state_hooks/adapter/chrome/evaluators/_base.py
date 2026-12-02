"""
Scaffolded helpers for Chrome per-task evaluators.

Evaluators are plain functions:
    def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult

These helpers wrap common Chrome state-assertion patterns.
Polymorphic: each helper accepts either a CanonicalState dataclass or its
to_dict() serialisation — route all access through inner_state() / meta_get().

State namespace layout (mirrors ChromeAdapter.snapshot()):
  state.browser   — user_agent, online, tab_count, cdp_version
  state.tabs      — list[{id, url, title, type, favicon_url, attached}]
  state.active    — url, origin, pathname, title, referrer, has_focus,
                    visibility_state, scroll, viewport, history_length,
                    cookies_count
  state.chrome    — ua_brands, ua_platform, bookmark_count, bookmarks_tree,
                    top_sites, extensions, extension_count, profile_name
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Iterable

from ...core.schema import CanonicalState, EvalResult, Reason
from ...core.state_access import inner_state, meta_get


# -- namespace accessors ------------------------------------------------------

def browser(s: Any) -> dict:
    return inner_state(s).get("browser") or {}


def tabs(s: Any) -> list[dict]:
    return inner_state(s).get("tabs") or []


def active(s: Any) -> dict:
    return inner_state(s).get("active") or {}


def chrome(s: Any) -> dict:
    return inner_state(s).get("chrome") or {}


# -- tab helpers --------------------------------------------------------------

def find_tab(s: Any, *,
             url_substring: str | None = None,
             host: str | None = None,
             title_substring: str | None = None) -> dict | None:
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
    return len(tabs(s))


def active_url(s: Any) -> str | None:
    return active(s).get("url")


def active_title(s: Any) -> str | None:
    return active(s).get("title")


def active_host(s: Any) -> str | None:
    url = active_url(s)
    if not url:
        return None
    return urllib.parse.urlparse(url).hostname or None


# -- Chrome-specific accessors ------------------------------------------------

def do_not_track(s: Any) -> str | None:
    return browser(s).get("do_not_track")


def bookmark_count(s: Any) -> int | None:
    return chrome(s).get("bookmark_count")


def top_sites(s: Any) -> list | None:
    return chrome(s).get("top_sites")


def extensions(s: Any) -> list | None:
    return chrome(s).get("extensions")


def extension_settings(s: Any) -> dict | None:
    return chrome(s).get("extension_settings")


def extension_count(s: Any) -> int | None:
    return chrome(s).get("extension_count")


def settings_prefs(s: Any) -> dict | None:
    return chrome(s).get("settings_prefs")


def settings_pref(s: Any, key: str) -> Any:
    prefs = settings_prefs(s)
    if not prefs:
        return None
    return prefs.get(key)


def theme_color_scheme(s: Any) -> int | None:
    return chrome(s).get("theme_color_scheme")


def default_search_engine(s: Any) -> dict | None:
    return chrome(s).get("default_search_engine")


def profile_name(s: Any) -> str | None:
    return chrome(s).get("profile_name")


def find_extension(s: Any, *, name_substring: str | None = None,
                   ext_id: str | None = None) -> dict | None:
    exts = extensions(s)
    if not exts:
        return None
    for e in exts:
        if ext_id is not None and e.get("id") != ext_id:
            continue
        if name_substring is not None and name_substring not in (e.get("name") or ""):
            continue
        return e
    return None


# -- assertion primitives -----------------------------------------------------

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
    tab = find_tab(s, url_substring=url_substring,
                   host=host, title_substring=title_substring)
    criteria = []
    if url_substring:   criteria.append(f"url contains {url_substring!r}")
    if host:            criteria.append(f"host={host!r}")
    if title_substring: criteria.append(f"title contains {title_substring!r}")
    desc = " AND ".join(criteria) or "(any)"
    return Reason(tab is not None,
                  f"tab exists [{desc}]: {'found' if tab else 'not found'}")


def assert_extension_installed(s: Any, *, name_substring: str | None = None,
                               ext_id: str | None = None) -> Reason:
    ext = find_extension(s, name_substring=name_substring, ext_id=ext_id)
    criteria = []
    if name_substring: criteria.append(f"name contains {name_substring!r}")
    if ext_id:         criteria.append(f"id={ext_id!r}")
    desc = " AND ".join(criteria) or "(any)"
    return Reason(ext is not None,
                  f"extension [{desc}]: {'found' if ext else 'not found'}")


# -- result builder ----------------------------------------------------------

def result(*reasons: Reason | Iterable[Reason]) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
