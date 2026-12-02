"""
Task obs-studio-mode-001.

Instruction:
  Enable Studio Mode (View → Studio Mode).

State-based check:
  - app.studio_mode is True
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    return EvalResult.from_reasons([
        h.assert_eq(h.app(post).get("studio_mode"), True, "app.studio_mode"),
    ])
