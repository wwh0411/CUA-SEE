"""
Task vscodium-dirty-file-001.

Instruction:
  Edit `notes.txt` so it has unsaved changes (the editor shows a filled
  dot on the tab).

State-based check:
  - the tab named `notes.txt` has dirty=True
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET = "notes.txt"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    tab = h.find_tab(post, name=TARGET)
    if tab is None:
        return EvalResult.from_reasons([
            Reason(False, f"no editor tab named {TARGET!r}")])
    return EvalResult.from_reasons([
        Reason(True, f"tab {TARGET!r} present"),
        h.assert_eq(tab.get("dirty"), True, "tab.dirty"),
    ])
