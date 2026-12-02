"""
Task smplayer-volume-50-001.

Instruction:
  Open SMPlayer, load a video, set the volume to 50, and make sure the volume
  is not muted while a file is loaded.

State-based check:
  - audio.volume ≈ 50 (tol 1)
  - audio.mute is False
  - playback.path is non-null (something is loaded)
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    a = h.audio(post)
    p = h.playback(post)
    return EvalResult.from_reasons([
        h.assert_close(a.get("volume"), 50.0, "audio.volume", tol=1),
        h.assert_eq(a.get("mute"), False, "audio.mute"),
        Reason(p.get("path") is not None, f"a file is loaded (path={p.get('path')!r})"),
    ])
