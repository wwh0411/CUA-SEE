"""
Task drawio-layer-lock-cover-001.

Instruction (paraphrased):
  Starting from /home/user/Documents/initial.drawio:
  1. Lock the existing content's layer.
  2. Add a new layer named "New" above it.
  3. On "New", draw a borderless (strokeColor=none) rectangle that fully covers
     everything on the locked layer.
  4. Save the file.

State-based check:
  - At least two layers exist.
  - One layer is locked.
  - One layer is named "New" and is positioned *after* the locked layer
    (drawio renders later layer cells on top, so "above" === later index).
  - The "New" layer contains at least one vertex whose style.strokeColor is
    "none" and whose geometry covers the bounding box of everything on the
    locked layer.
  - meta.modified is False (file saved).
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def _bbox(cells: list[dict]) -> tuple[float, float, float, float] | None:
    xs1, ys1, xs2, ys2 = [], [], [], []
    for c in cells:
        g = c.get("geometry") or {}
        if g.get("x") is None or g.get("width") is None:
            continue
        x, y = g["x"], g.get("y") or 0
        w, ht = g["width"], g.get("height") or 0
        xs1.append(x); ys1.append(y); xs2.append(x + w); ys2.append(y + ht)
    if not xs1:
        return None
    return min(xs1), min(ys1), max(xs2), max(ys2)


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages")])

    layers = page.get("layers") or []
    if len(layers) < 2:
        return EvalResult.from_reasons([
            Reason(False, f"expected ≥2 layers, got {len(layers)}")])

    locked = [l for l in layers if l.get("locked")]
    new_layer = next((l for l in layers if (l.get("name") or "").strip() == "New"), None)

    reasons: list[Reason] = [
        Reason(len(locked) >= 1, f"at least one layer is locked (locked={[l['name'] for l in locked]})"),
        Reason(new_layer is not None, "layer named 'New' exists"),
    ]
    if not locked or new_layer is None:
        return EvalResult.from_reasons(reasons)

    locked_layer = locked[0]
    # "above" — drawio renders layers in document order, so the New layer must
    # appear AFTER the locked layer in `layers`.
    locked_idx = layers.index(locked_layer)
    new_idx = layers.index(new_layer)
    reasons.append(Reason(new_idx > locked_idx,
        f"'New' (idx={new_idx}) is above locked layer (idx={locked_idx})"))

    by_id = {c["id"]: c for c in page["cells"]}
    new_cells = [by_id[cid] for cid in new_layer.get("cell_ids", []) if cid in by_id]
    locked_cells = [by_id[cid] for cid in locked_layer.get("cell_ids", []) if cid in by_id]

    borderless = [c for c in new_cells
                  if c.get("vertex") and (c.get("style") or {}).get("strokeColor") == "none"]
    reasons.append(Reason(bool(borderless),
        f"'New' contains a borderless vertex (count={len(borderless)})"))

    if borderless and locked_cells:
        cover = max(borderless, key=lambda c: (c["geometry"] or {}).get("width", 0)
                                              * (c["geometry"] or {}).get("height", 0))
        cb = _bbox([cover])
        lb = _bbox(locked_cells)
        if cb is not None and lb is not None:
            covers = cb[0] <= lb[0] + 1 and cb[1] <= lb[1] + 1 \
                     and cb[2] >= lb[2] - 1 and cb[3] >= lb[3] - 1
            reasons.append(Reason(covers,
                f"covering rect {cb} contains locked-content bbox {lb}"))

    reasons.append(Reason(post.meta.modified is False,
        f"file saved (modified={post.meta.modified})"))

    return EvalResult.from_reasons(reasons)
