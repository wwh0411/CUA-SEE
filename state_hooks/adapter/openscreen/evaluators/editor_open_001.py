"""
Task openscreen-editor-open-001.

Instruction:
  After recording finishes, the video editor should open.

State-based check:
  - at least one window with type "editor" exists, OR
  - editor.open is True for the attached window
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    via_window = len(h.windows_of_type(post, "editor")) >= 1
    via_dom = bool(h.editor(post).get("open"))
    return EvalResult.from_reasons([
        Reason(via_window or via_dom,
               f"editor window present (window_count={len(h.windows_of_type(post, 'editor'))}, "
               f"dom.open={via_dom!r})"),
    ])
