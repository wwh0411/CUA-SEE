"""
Task openscreen-recording-started-001.

Instruction:
  Start a screen recording. While the recording is active the HUD overlay
  window opens.

State-based check:
  - recording.active is True, OR
  - at least one window with type "hud-overlay" exists
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    rec_active = h.recording(post).get("active")
    has_hud = len(h.windows_of_type(post, "hud-overlay")) >= 1
    return EvalResult.from_reasons([
        Reason(bool(rec_active) or has_hud,
               f"recording active or HUD overlay open "
               f"(recording.active={rec_active!r}, hud_count={len(h.windows_of_type(post, 'hud-overlay'))})"),
    ])
