"""
Task brave-scrolled-down-001.

Instruction:
  On the currently open page in Brave, scroll down at least 1 000 pixels.

State-based check:
  - active.scroll.y >= 1000
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    scroll_y = (h.active(post).get("scroll") or {}).get("y")
    return h.result(
        h.assert_gte(scroll_y, 1000, "active.scroll.y"),
    )
