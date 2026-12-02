"""
Task chromium-tab-count-at-least-three-001.

Instruction:
  Open three tabs in the browser.

State-based check:
  - browser.tab_count >= 3
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

THRESHOLD = 3


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    count = h.browser(post).get("tab_count")
    return EvalResult.from_reasons([
        Reason((count or 0) >= THRESHOLD,
               f"browser.tab_count >= {THRESHOLD} (got={count!r})"),
    ])
