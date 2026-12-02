"""
Task zotero-add-item-001.

Instruction:
  Add a new "journalArticle" item to the library whose Title is
  "Gym-Anything: A Universal Operating System Gym".

State-based check:
  - an item exists whose type is "journalArticle"
  - its title field matches exactly
  - it is not in the trash (deleted=False)
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET_TITLE = "Gym-Anything: A Universal Operating System Gym"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    item = h.find_item(post, title=TARGET_TITLE)
    if item is None:
        return EvalResult.from_reasons([
            Reason(False, f"no item with title {TARGET_TITLE!r}")])
    return EvalResult.from_reasons([
        h.assert_eq(item["type"], "journalArticle", "item.type"),
        h.assert_eq(item["fields"].get("title"), TARGET_TITLE, "item.title"),
        Reason(not item.get("deleted"), "item is not in trash"),
    ])
