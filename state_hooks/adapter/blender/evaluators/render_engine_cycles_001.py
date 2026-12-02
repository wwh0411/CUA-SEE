"""
Task blender-render-engine-cycles-001.

Instruction:
  Switch the active scene's render engine to Cycles, and set the
  resolution to 1920x1080.

State-based check:
  - scene.render_engine == "CYCLES"
  - scene.resolution_x == 1920
  - scene.resolution_y == 1080
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    sc = h.scene(post)
    return EvalResult.from_reasons([
        h.assert_eq(sc.get("render_engine"), "CYCLES", "scene.render_engine"),
        h.assert_eq(sc.get("resolution_x"), 1920, "scene.resolution_x"),
        h.assert_eq(sc.get("resolution_y"), 1080, "scene.resolution_y"),
    ])
