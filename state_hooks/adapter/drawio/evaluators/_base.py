"""
Helpers used by per-task evaluators in this directory.

Evaluators are plain functions:

    def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult

`pre` may be None for absolute-state tasks (e.g. "after opening file X, cell C
must be red"); diff-style tasks read both.

These helpers wrap the most common state-assertion patterns. Anything they can't
express is fine to write in raw Python inside the evaluator — the registry just
calls the function.
"""

from __future__ import annotations

import re
from typing import Callable, Iterable

from ...core.schema import CanonicalState, EvalResult, Reason
from ...core.state_access import inner_state, meta_get, raw_data

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    """Strip HTML tags and decode basic entities for label matching."""
    s = _HTML_TAG_RE.sub("", text)
    s = s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&nbsp;", " ")
    return s.strip()


# ── access helpers ────────────────────────────────────────────────────────────

def pages(state) -> list[dict]:
    return inner_state(state).get("document", {}).get("pages", [])


def active_page(state) -> dict | None:
    pid = inner_state(state).get("ui", {}).get("active_page")
    for p in pages(state):
        if p["id"] == pid:
            return p
    return pages(state)[0] if pages(state) else None


def all_cells(state) -> list[dict]:
    out = []
    for p in pages(state):
        out.extend(p.get("cells", []))
    return out


def cells_on_page(page: dict) -> list[dict]:
    return page.get("cells", [])


def find_cells(state_or_page, *, label: str | None = None,
               style_key: str | None = None,
               style_value: str | None = None,
               style_base: str | None = None,
               vertex: bool | None = None,
               edge: bool | None = None) -> list[dict]:
    # Accept CanonicalState, full canonical dict, or an already-extracted page dict.
    if isinstance(state_or_page, CanonicalState):
        cells = all_cells(state_or_page)
    elif isinstance(state_or_page, dict) and "cells" in state_or_page and "id" in state_or_page:
        cells = cells_on_page(state_or_page)
    else:
        cells = all_cells(state_or_page)
    out = []
    for c in cells:
        if label is not None:
            raw_val = c.get("value") or ""
            # Strip HTML tags so find_cells(label="Начало") matches
            # '<font style="...">Начало</font>' transparently.
            if raw_val != label and _strip_html(raw_val) != label:
                continue
        if vertex is not None and bool(c.get("vertex")) != vertex:
            continue
        if edge is not None and bool(c.get("edge")) != edge:
            continue
        if style_base is not None:
            # Match either a bare style token (style_base field) or a kv flag (e.g. group=1).
            cell_style_base = (c.get("style_base") or "").lower()
            kv_flag = (c.get("style") or {}).get(style_base)
            if cell_style_base != style_base.lower() and not kv_flag:
                continue
        if style_key is not None:
            v = (c.get("style") or {}).get(style_key)
            if style_value is not None and (v or "").lower() != style_value.lower():
                continue
            if style_value is None and v is None:
                continue
        out.append(c)
    return out


# ── container / hierarchy helpers ────────────────────────────────────────────

def children(page: dict, cell_id: str) -> list[dict]:
    """Direct children of a cell (cells whose parent == cell_id)."""
    return [c for c in page.get("cells", []) if c.get("parent") == cell_id]


def descendants(page: dict, cell_id: str) -> list[dict]:
    """All descendants of a cell via BFS (recursive children)."""
    result, queue = [], [cell_id]
    while queue:
        pid = queue.pop(0)
        kids = [c for c in page.get("cells", []) if c.get("parent") == pid]
        result.extend(kids)
        queue.extend(k["id"] for k in kids)
    return result


def cell_values_in(page: dict, cell_id: str) -> list[str]:
    """Return all non-empty value strings among descendants of cell_id.

    Use this to check the field names inside a drawio table/container shape.
    In drawio ER diagrams each field is a separate child cell whose ``value``
    holds the field name — there is NO ``style.fields`` attribute.

    Example::

        table = h.find_cells(page, label="users", vertex=True)[0]
        vals  = h.cell_values_in(page, table["id"])
        # vals might be ['id', 'email', 'created_at', ...]
    """
    return [c["value"] for c in descendants(page, cell_id) if c.get("value")]


def page_values(page: dict) -> list[str]:
    """All non-empty cell values on the entire page (flattened)."""
    return [c["value"] for c in page.get("cells", []) if c.get("value")]


# ── assertion primitives — every one returns a Reason ─────────────────────────

def assert_eq(actual, expected, name: str) -> Reason:
    return Reason(passed=(actual == expected),
                  message=f"{name}: expected {expected!r}, got {actual!r}")


def assert_close(actual: float | None, expected: float, name: str,
                 tol: float = 1.0) -> Reason:
    if actual is None:
        return Reason(False, f"{name}: expected ~{expected}, got None")
    ok = abs(actual - expected) <= tol
    return Reason(ok, f"{name}: expected {expected}±{tol}, got {actual}")


def assert_color_eq(actual: str | None, expected: str, name: str) -> Reason:
    """Compare hex colors case-insensitively. Accepts both #RGB and #RRGGBB."""
    if actual is None:
        return Reason(False, f"{name}: expected {expected}, got None")
    a = actual.strip().lower().lstrip("#")
    e = expected.strip().lower().lstrip("#")
    if len(a) == 3:
        a = "".join(ch * 2 for ch in a)
    if len(e) == 3:
        e = "".join(ch * 2 for ch in e)
    ok = a == e
    return Reason(ok, f"{name}: expected #{e.upper()}, got {actual!r}")


def assert_truthy(actual, name: str) -> Reason:
    return Reason(bool(actual), f"{name}: expected truthy, got {actual!r}")


def assert_any(reasons: list[Reason], name: str) -> Reason:
    """At least one of the underlying reasons must pass."""
    ok = any(r.passed for r in reasons)
    msg = name + ": " + ("at least one matched" if ok
                         else "none matched (" + " | ".join(r.message for r in reasons) + ")")
    return Reason(ok, msg)


# ── result builder ────────────────────────────────────────────────────────────

def result(*reasons: Reason | Iterable[Reason]) -> EvalResult:
    flat: list[Reason] = []
    for r in reasons:
        if isinstance(r, Reason):
            flat.append(r)
        else:
            flat.extend(r)
    return EvalResult.from_reasons(flat)
