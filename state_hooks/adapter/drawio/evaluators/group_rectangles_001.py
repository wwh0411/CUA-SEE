"""
Task drawio-group-rectangles-001.

Instruction:
  Create three rectangles labeled 模块A / 模块B / 模块C on the draw.io canvas,
  place them at different positions, then select all three and group them
  (Edit > Group, Ctrl+G).

State-based check:
  - Three vertices exist with the required labels.
  - Those three cells share the same parent.
  - That shared parent is a group cell — i.e. it has style_base == 'group',
    style['group'] == '1', or its style starts with 'group;'. (drawio writes
    'group;' as the default for Edit > Group.)
  - The shared parent itself is not a layer (layer parent would be '0').
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


REQUIRED_LABELS = {"模块A", "模块B", "模块C"}


def _is_group_cell(cell: dict | None) -> bool:
    if cell is None:
        return False
    style = cell.get("style") or {}
    if style.get("group") in ("1", "true"):
        return True
    base = (cell.get("style_base") or "").lower()
    return base == "group"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages in snapshot")])

    reasons: list[Reason] = []

    label_to_cell: dict[str, dict] = {}
    for label in REQUIRED_LABELS:
        matches = h.find_cells(page, label=label, vertex=True)
        if not matches:
            reasons.append(Reason(False, f"missing rectangle labeled {label!r}"))
        else:
            label_to_cell[label] = matches[0]
            reasons.append(Reason(True, f"found rectangle {label!r}"))

    if len(label_to_cell) < 3:
        return EvalResult.from_reasons(reasons)

    parents = {c.get("parent") for c in label_to_cell.values()}
    if len(parents) != 1:
        reasons.append(Reason(False,
            f"the three rectangles have differing parents: {parents}"))
        return EvalResult.from_reasons(reasons)

    shared_parent_id = next(iter(parents))
    reasons.append(Reason(True, f"three rectangles share parent {shared_parent_id!r}"))

    if shared_parent_id == "0":
        reasons.append(Reason(False, "shared parent is the model root, not a group"))
        return EvalResult.from_reasons(reasons)

    by_id = {c["id"]: c for c in page["cells"]}
    parent_cell = by_id.get(shared_parent_id)
    if parent_cell is None:
        # Some drawio versions reparent grouped cells directly under the layer
        # cell. In that case `is_group` will be false; this is a failure.
        reasons.append(Reason(False, f"parent cell {shared_parent_id!r} not found"))
        return EvalResult.from_reasons(reasons)

    if parent_cell.get("parent") == "0":
        reasons.append(Reason(False,
            f"shared parent {shared_parent_id!r} is a layer, not a group"))
        return EvalResult.from_reasons(reasons)

    reasons.append(Reason(_is_group_cell(parent_cell),
        f"shared parent has group style "
        f"(style_base={parent_cell.get('style_base')!r}, "
        f"style.group={(parent_cell.get('style') or {}).get('group')!r})"))

    return EvalResult.from_reasons(reasons)
