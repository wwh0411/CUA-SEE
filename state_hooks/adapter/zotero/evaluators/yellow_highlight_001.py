"""
Task zotero-yellow-highlight-001.

Instruction:
  Open the PDF attached to the Gym-Anything paper and add a yellow highlight
  annotation. Zotero's default yellow is #ffd400.

State-based check:
  - the Gym-Anything paper has at least one PDF attachment
  - at least one highlight annotation exists under that attachment whose
    color is the Zotero "yellow" (#ffd400, case-insensitive)
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET_TITLE = "Gym-Anything: A Universal Operating System Gym"
YELLOW = "#ffd400"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    item = h.find_item(post, title=TARGET_TITLE)
    if item is None:
        return EvalResult.from_reasons([
            Reason(False, f"paper {TARGET_TITLE!r} not in library")])

    pdf_ids = [
        a["id"] for a in h.attachments(post)
        if a.get("parent_id") == item["id"] and
           (a.get("content_type") or "").lower() == "application/pdf"
    ]
    if not pdf_ids:
        return EvalResult.from_reasons([
            Reason(False, "no PDF attachment under the paper")])

    yellow_highlights = [
        a for a in h.annotations(post)
        if a.get("parent_id") in pdf_ids
           and a.get("type") == "highlight"
           and (a.get("color") or "").lower().lstrip("#") == YELLOW.lstrip("#")
    ]
    return EvalResult.from_reasons([
        Reason(True, f"PDF attachment present (ids={pdf_ids})"),
        Reason(bool(yellow_highlights),
               f"yellow highlight(s) found: {len(yellow_highlights)}"),
    ])
