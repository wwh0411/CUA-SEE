"""
Task obs-scene-switch-001.

Instruction:
  Switch the program output to the scene named "Game".

State-based check:
  - scenes.current_program == "Game"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h

TARGET = "Game"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    return EvalResult.from_reasons([
        h.assert_eq(h.scenes(post).get("current_program"), TARGET,
                    "scenes.current_program"),
    ])
