"""
Task brave-tab-count-at-least-three-001.

Instruction:
  Open at least three tabs in the Brave browser.

State-based check:
  - browser.tab_count >= 3
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    count = h.tab_count(post)
    return h.result(
        h.assert_gte(count, 3, "browser.tab_count"),
    )
