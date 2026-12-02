"""
Task blender-camera-location-001.

Instruction:
  Move the default Camera to (5, -5, 3) world coordinates.

State-based check:
  - an object named "Camera" exists and is of type CAMERA
  - its location is (5, -5, 3) within 0.05 units
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET = [5.0, -5.0, 3.0]


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    cam = h.find_object(post, "Camera")
    if cam is None:
        return EvalResult.from_reasons([Reason(False, "no object named 'Camera'")])
    return EvalResult.from_reasons([
        h.assert_eq(cam.get("type"), "CAMERA", "object.type"),
        h.assert_vec_close(cam.get("location"), TARGET, "camera.location", tol=0.05),
    ])
