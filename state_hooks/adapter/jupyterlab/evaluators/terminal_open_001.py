"""
Task jupyterlab-terminal-open-001.

Instruction:
  Open at least one terminal inside JupyterLab.

State-based check:
  - len(state.terminals) >= 1
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    ts = h.terminals(post)
    return EvalResult.from_reasons([
        Reason(len(ts) >= 1,
               f"at least one terminal is open (count={len(ts)})"),
    ])
