"""
Scaffolded helpers for OnlyOffice per-task evaluators.

Evaluators are plain functions:
    def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult

These helpers wrap common OnlyOffice state-assertion patterns. Any assertion
that can't be expressed here is fine to write in raw Python in the evaluator.

Polymorphic: every helper accepts either a CanonicalState dataclass or its
to_dict() serialization — route all access through inner_state() / meta_get().
"""

from __future__ import annotations

from typing import Any

from ...core.schema import CanonicalState, EvalResult, Reason
from ...core.state_access import inner_state, meta_get


# ── access helpers ────────────────────────────────────────────────────────────

def app(state: Any) -> dict:
    return inner_state(state).get("app") or {}


def document(state: Any) -> dict:
    return inner_state(state).get("document") or {}


def editor(state: Any) -> dict:
    return inner_state(state).get("editor") or {}


def tabs(state: Any) -> list[dict]:
    return inner_state(state).get("tabs") or []


def recent_files(state: Any) -> list[dict]:
    return inner_state(state).get("recent_files") or []


def is_editor_open(state: Any) -> bool:
    """True when at least one document editor is open and its editor object
    loaded successfully."""
    return bool(editor(state).get("is_available"))


def open_doc_title(state: Any) -> str | None:
    return document(state).get("title") or document(state).get("doc_name")


def open_doc_type(state: Any) -> str | None:
    """Returns 'word', 'cell', 'slide', 'pdf' or None."""
    return document(state).get("doctype")


def recent_paths(state: Any) -> list[str]:
    return [f["path"] for f in recent_files(state)]


# ── assertion primitives ──────────────────────────────────────────────────────

def assert_eq(actual: Any, expected: Any, name: str) -> Reason:
    return Reason(actual == expected,
                  f"{name}: expected {expected!r}, got {actual!r}")


def assert_truthy(actual: Any, name: str) -> Reason:
    return Reason(bool(actual), f"{name}: expected truthy, got {actual!r}")


def assert_false(actual: Any, name: str) -> Reason:
    return Reason(not bool(actual), f"{name}: expected falsy, got {actual!r}")


def assert_in(value: Any, container: Any, name: str) -> Reason:
    ok = value in container
    return Reason(ok, f"{name}: {value!r} {'in' if ok else 'not in'} {container!r}")


def assert_doctype(state: Any, expected_doctype: str) -> Reason:
    actual = open_doc_type(state)
    return assert_eq(actual, expected_doctype, "document.doctype")


def assert_track_revisions(state: Any, expected: bool) -> Reason:
    actual = editor(state).get("track_revisions")
    return assert_eq(actual, expected, "editor.track_revisions")


def assert_can_undo(state: Any, expected: bool) -> Reason:
    actual = editor(state).get("can_undo")
    return assert_eq(actual, expected, "editor.can_undo")


# ── result builder ────────────────────────────────────────────────────────────

def result(*reasons: Reason) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
