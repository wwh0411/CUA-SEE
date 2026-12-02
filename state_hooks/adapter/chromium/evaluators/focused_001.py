"""
Task chromium-focused-001.

Instruction:
  Make the browser window the foreground / focused window.

State-based check:
  - active.has_focus is True
  - active.visibility_state == "visible"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    a = h.active(post)
    return EvalResult.from_reasons([
        h.assert_eq(a.get("has_focus"), True, "active.has_focus"),
        h.assert_eq(a.get("visibility_state"), "visible", "active.visibility_state"),
    ])
