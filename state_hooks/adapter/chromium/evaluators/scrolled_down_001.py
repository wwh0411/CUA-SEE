"""
Task chromium-scrolled-down-001.

Instruction:
  Scroll the active tab down so the page is no longer at the top
  (scrollY > 500 px).

State-based check:
  - active.scroll.y > 500
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

THRESHOLD = 500


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    scroll = h.active(post).get("scroll") or {}
    y = scroll.get("y")
    return EvalResult.from_reasons([
        Reason((y or 0) > THRESHOLD,
               f"active.scroll.y > {THRESHOLD} (got={y!r})"),
    ])
