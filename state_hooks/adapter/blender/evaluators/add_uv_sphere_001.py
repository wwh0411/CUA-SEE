"""
Task blender-add-uv-sphere-001.

Instruction:
  Add a UV sphere to the scene named "Sphere" with default segment count
  (32) and ring count (16), centered at the origin.

State-based check:
  - an object named "Sphere" exists, type=MESH
  - it sits at (0, 0, 0) within tolerance
  - vertex count matches the default UV sphere (482 = 32*(16-1)+2)
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

EXPECTED_VERTS = 482


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    obj = h.find_object(post, "Sphere")
    if obj is None:
        return EvalResult.from_reasons([Reason(False, "no object named 'Sphere'")])
    mesh = obj.get("mesh") or {}
    return EvalResult.from_reasons([
        h.assert_eq(obj.get("type"), "MESH", "object.type"),
        h.assert_vec_close(obj.get("location"), [0.0, 0.0, 0.0], "object.location", tol=1e-3),
        h.assert_eq(mesh.get("vertex_count"), EXPECTED_VERTS, "mesh.vertex_count"),
    ])
