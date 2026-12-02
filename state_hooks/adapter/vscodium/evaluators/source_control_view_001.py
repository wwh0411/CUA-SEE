"""
Task vscodium-source-control-view-001.

Instruction:
  Open the Source Control view in the activity bar.

State-based check:
  - sidebar.active_view contains "Source Control" (case-insensitive)
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    v = h.sidebar(post).get("active_view") or ""
    return EvalResult.from_reasons([
        Reason("source control" in v.lower(),
               f"sidebar.active_view contains 'Source Control' (got={v!r})"),
    ])
