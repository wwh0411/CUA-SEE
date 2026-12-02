"""
Task drawio-copy-paste-style-001.

Instruction (paraphrased):
  1. Create a rectangle with fillColor=#DAE8FC, strokeColor=#6C8EBF, fontColor=#FFFFFF.
  2. Create two more default-style rectangles.
  3. Copy the styled rectangle's style and paste it onto the other two.

State-based check:
  - At least 3 vertex cells exist.
  - At least 3 of them share the same (fillColor, strokeColor, fontColor)
    triplet, where fillColor matches #DAE8FC.

NOTE: We cannot verify *that* the user invoked Copy/Paste-Style (that's a UI
action with no state effect). We verify the outcome: three cells share the
expected style triplet.
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


EXPECTED_FILL   = "#DAE8FC"
EXPECTED_STROKE = "#6C8EBF"
EXPECTED_FONT   = "#FFFFFF"


def _norm_color(c: str | None) -> str:
    if not c:
        return ""
    s = c.strip().lower().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return s


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages")])

    vertices = [c for c in (page.get("cells") or []) if c.get("vertex")]

    def count_with(key: str, expected: str) -> int:
        return sum(
            1 for c in vertices
            if _norm_color((c.get("style") or {}).get(key)) == _norm_color(expected)
        )

    fill_n   = count_with("fillColor",   EXPECTED_FILL)
    stroke_n = count_with("strokeColor", EXPECTED_STROKE)
    font_n   = count_with("fontColor",   EXPECTED_FONT)

    return EvalResult.from_reasons([
        Reason(fill_n   >= 3, f"≥3 vertices with fillColor={EXPECTED_FILL} (got {fill_n})"),
        Reason(stroke_n >= 3, f"≥3 vertices with strokeColor={EXPECTED_STROKE} (got {stroke_n})"),
        Reason(font_n   >= 3, f"≥3 vertices with fontColor={EXPECTED_FONT} (got {font_n})"),
    ])
