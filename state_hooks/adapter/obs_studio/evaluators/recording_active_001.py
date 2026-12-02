"""
Task obs-recording-active-001.

Instruction:
  Start a local recording (Output → Start Recording).

State-based check:
  - recording.active is True
  - recording.duration_ms > 0
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    rec = h.recording(post)
    return EvalResult.from_reasons([
        h.assert_eq(rec.get("active"), True, "recording.active"),
        Reason((rec.get("duration_ms") or 0) > 0,
               f"recording.duration_ms > 0 (got={rec.get('duration_ms')!r})"),
    ])
