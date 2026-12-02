"""
Task openscreen-main-window-focused-001.

Instruction:
  Bring the Openscreen launch (main) window to the foreground.

State-based check:
  - window.type is "main"
  - window.has_focus is True
  - window.visibility_state == "visible"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    w = h.window(post)
    return EvalResult.from_reasons([
        h.assert_eq(w.get("type"), "main", "window.type"),
        h.assert_eq(w.get("has_focus"), True, "window.has_focus"),
        h.assert_eq(w.get("visibility_state"), "visible", "window.visibility_state"),
    ])
