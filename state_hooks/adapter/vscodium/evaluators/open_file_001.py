"""
Task vscodium-open-file-001.

Instruction:
  Open `README.md` in the editor and make it the active tab.

State-based check:
  - a tab whose name is `README.md` exists and is active
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET = "README.md"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    tab = h.find_tab(post, name=TARGET)
    if tab is None:
        return EvalResult.from_reasons([
            Reason(False, f"no editor tab named {TARGET!r}")])
    return EvalResult.from_reasons([
        Reason(True, f"tab {TARGET!r} present"),
        h.assert_eq(tab.get("active"), True, "tab.active"),
    ])
