"""Base helpers for Thunderbird evaluators.

All helpers accept either a CanonicalState dataclass or its to_dict()
serialization.  Always access state via inner_state() / meta_get() so both
forms work.
"""
from __future__ import annotations

from typing import Any

from ...core.schema import Reason
from ...core.state_access import inner_state, meta_get


# ── low-level accessors ────────────────────────────────────────────────────────

def _s(state) -> dict:
    return inner_state(state)


def ui(state) -> dict:
    return _s(state).get("ui") or {}


def preferences(state) -> dict:
    return _s(state).get("preferences") or {}


def accounts(state) -> list[dict]:
    return _s(state).get("accounts") or []


def addressbook(state) -> dict:
    return _s(state).get("addressbook") or {}


def compose(state) -> dict:
    return _s(state).get("compose") or {}


def app_info(state) -> dict:
    return _s(state).get("app") or {}


# ── UI helpers ─────────────────────────────────────────────────────────────────

def current_tab_mode(state) -> str | None:
    """Active tab mode name, e.g. 'mail3PaneTab', 'preferencesTab'."""
    return ui(state).get("current_tab_mode")


def active_space(state) -> str | None:
    """Active space button ID without 'Button' suffix, e.g. 'mail', 'calendar'."""
    return ui(state).get("active_space")


def pane_layout(state) -> dict:
    return ui(state).get("pane_layout") or {}


def is_folder_pane_visible(state) -> bool | None:
    return pane_layout(state).get("folder_pane_visible")


def is_message_pane_visible(state) -> bool | None:
    return pane_layout(state).get("message_pane_visible")


def selected_folder(state) -> dict | None:
    return ui(state).get("selected_folder")


# ── Preference helpers ─────────────────────────────────────────────────────────

def pref(state, key: str) -> Any:
    """Look up a preference by name."""
    return preferences(state).get(key)


# ── Account helpers ────────────────────────────────────────────────────────────

def find_account(state, *, name: str | None = None, email: str | None = None,
                 server_type: str | None = None) -> dict | None:
    """Find the first account matching the given criteria."""
    for acc in accounts(state):
        if name and acc.get("name") != name:
            continue
        if server_type and acc.get("type") != server_type:
            continue
        if email:
            ids = acc.get("identities") or []
            if not any(i.get("email") == email for i in ids):
                continue
        return acc
    return None


# ── Address book helpers ───────────────────────────────────────────────────────

def ab_books(state) -> list[dict]:
    return addressbook(state).get("books") or []


def find_ab_book(state, name: str) -> dict | None:
    return next((b for b in ab_books(state) if b.get("name") == name), None)


# ── Compose helpers ────────────────────────────────────────────────────────────

def compose_open_count(state) -> int:
    return compose(state).get("open_count") or 0


def compose_windows(state) -> list[dict]:
    return compose(state).get("windows") or []


# ── Common assertion helpers ───────────────────────────────────────────────────

def assert_eq(actual, expected, name: str) -> Reason:
    if actual == expected:
        return Reason(True, f"{name} == {expected!r}")
    return Reason(False, f"{name}: expected {expected!r}, got {actual!r}")


def assert_true(val, name: str, message: str = "") -> Reason:
    if val:
        return Reason(True, f"{name} is True")
    return Reason(False, f"{name} is False" + (f" — {message}" if message else ""))


def assert_pref(state, key: str, expected, name: str | None = None) -> Reason:
    val = pref(state, key)
    label = name or key
    return assert_eq(val, expected, label)
