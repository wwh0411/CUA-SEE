"""
Task blender-cube-deleted-001.

Instruction:
  Delete the default startup cube ("Cube").

State-based check:
  - no object named "Cube" exists
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    cube = h.find_object(post, "Cube")
    return EvalResult.from_reasons([
        Reason(cube is None,
               f"default cube absent (found={cube and cube.get('name')})"),
    ])
