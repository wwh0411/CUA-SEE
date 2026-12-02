"""
Task vscodium-terminal-open-001.

Instruction:
  Open the integrated terminal (Ctrl+`).

State-based check:
  - terminals.count >= 1
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    cnt = h.terminals(post).get("count") or 0
    return EvalResult.from_reasons([
        Reason(cnt >= 1, f"terminals.count >= 1 (got={cnt})"),
    ])
