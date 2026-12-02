"""
Task zotero-extra-field-001.

Instruction:
  In the Gym-Anything paper, set the "Extra" field so that it contains the
  Chinese text "相关工作" (related work).

State-based check:
  - the item's Extra field contains the substring "相关工作"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET_TITLE = "Gym-Anything: A Universal Operating System Gym"
TARGET_FRAGMENT = "相关工作"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    item = h.find_item(post, title=TARGET_TITLE)
    if item is None:
        return EvalResult.from_reasons([
            Reason(False, f"target paper {TARGET_TITLE!r} not in library")])
    extra = item["fields"].get("extra")
    return EvalResult.from_reasons([
        h.assert_contains(extra, TARGET_FRAGMENT, "item.extra"),
    ])
