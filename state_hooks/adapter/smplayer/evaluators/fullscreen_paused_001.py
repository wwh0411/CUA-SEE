"""
Task smplayer-fullscreen-paused-001.

Instruction:
  Open the file /home/user/Videos/sample.mp4, enter fullscreen mode, then
  pause playback exactly at the 30-second mark.

State-based check:
  - window.fullscreen is True
  - playback.paused is True
  - playback.time_pos ≈ 30 (tol 1s — seek-quantization isn't exact on most codecs)
  - playback path basename matches sample.mp4
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    p = h.playback(post)
    w = h.window(post)
    return EvalResult.from_reasons([
        h.assert_eq(w.get("fullscreen"), True, "window.fullscreen"),
        h.assert_eq(p.get("paused"), True, "playback.paused"),
        h.assert_close(p.get("time_pos"), 30.0, "playback.time_pos", tol=1.0),
        h.assert_path_eq(p.get("path"), "/home/user/Videos/sample.mp4",
                         "playback.path", by_basename=True),
    ])
