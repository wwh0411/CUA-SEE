"""
Task obs-scene-created-001.

Instruction:
  Create a new scene named "Intro".

State-based check:
  - a scene with name "Intro" exists in scenes.scenes
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET = "Intro"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    sc = h.find_scene(post, TARGET)
    return EvalResult.from_reasons([
        Reason(sc is not None,
               f"scene {TARGET!r} exists (got={[s.get('sceneName') for s in h.scenes(post).get('scenes', [])]})"),
    ])
