"""
Task brave-specific-tab-open-001.

Instruction:
  In the Brave browser, open a tab with Wikipedia's "Operating system" article.

State-based check:
  - A tab with url containing "en.wikipedia.org/wiki/Operating_system" is open.
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    return h.result(
        h.assert_tab_exists(
            post,
            url_substring="en.wikipedia.org/wiki/Operating_system",
        ),
    )
