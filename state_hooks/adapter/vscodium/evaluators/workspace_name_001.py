"""
Task vscodium-workspace-name-001.

Instruction:
  Open the `OS-Gym` folder as the VS Code workspace.

State-based check:
  - workspace.name == "OS-Gym"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h

EXPECTED = "OS-Gym"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    return EvalResult.from_reasons([
        h.assert_eq(h.workspace(post).get("name"), EXPECTED, "workspace.name"),
    ])
