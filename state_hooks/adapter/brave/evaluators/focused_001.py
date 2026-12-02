"""
Task brave-focused-001.

Instruction:
  Make the Brave browser window the active foreground window so the page
  has focus and its visibility state is "visible".

State-based check:
  - active.has_focus == True
  - active.visibility_state == "visible"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    a = h.active(post)
    vis = a.get("visibility_state")
    return h.result(
        h.assert_eq(a.get("has_focus"), True, "active.has_focus"),
        Reason(vis == "visible",
               f"active.visibility_state == 'visible' (got={vis!r})"),
    )
