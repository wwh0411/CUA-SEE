"""
Task obs-audio-input-added-001.

Instruction:
  Add a microphone audio source named "Mic" (any audio capture kind).

State-based check:
  - an input named "Mic" exists with input_kind starting "wasapi_input_capture",
    "coreaudio_input_capture", or "pulse_input_capture"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

MIC_KINDS_PREFIX = (
    "wasapi_input_capture",   # Windows
    "coreaudio_input_capture",# macOS
    "pulse_input_capture",    # Linux/PulseAudio
    "alsa_input_capture",     # Linux/ALSA
)
TARGET_NAME = "Mic"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    inp = h.find_input(post, name=TARGET_NAME)
    if inp is None:
        return EvalResult.from_reasons([
            Reason(False, f"no input named {TARGET_NAME!r}")])
    kind = inp.get("inputKind") or ""
    return EvalResult.from_reasons([
        Reason(True, f"input {TARGET_NAME!r} present (kind={kind!r})"),
        Reason(any(kind.startswith(p) for p in MIC_KINDS_PREFIX),
               f"input.kind is a microphone capture (got={kind!r})"),
    ])
