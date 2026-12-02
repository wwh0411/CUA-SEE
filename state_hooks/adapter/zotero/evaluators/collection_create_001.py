"""
Task zotero-collection-create-001.

Instruction:
  Create a collection named "OS-Gym Reading List" and add the Gym-Anything
  paper to it.

State-based check:
  - a collection with that exact name exists
  - the Gym-Anything paper is a member of that collection
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

COLLECTION_NAME = "OS-Gym Reading List"
TARGET_TITLE    = "Gym-Anything: A Universal Operating System Gym"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    col = h.find_collection(post, COLLECTION_NAME)
    if col is None:
        return EvalResult.from_reasons([
            Reason(False, f"collection {COLLECTION_NAME!r} not found")])
    item = h.find_item(post, title=TARGET_TITLE)
    if item is None:
        return EvalResult.from_reasons([
            Reason(True, f"collection {COLLECTION_NAME!r} exists"),
            Reason(False, f"paper {TARGET_TITLE!r} not in library")])
    member_keys = {c.get("key") for c in item.get("collections", [])}
    return EvalResult.from_reasons([
        Reason(True, f"collection {COLLECTION_NAME!r} exists"),
        Reason(col["key"] in member_keys,
               f"item.collections contains {col['key']!r} "
               f"(actual={sorted(member_keys)})"),
    ])
