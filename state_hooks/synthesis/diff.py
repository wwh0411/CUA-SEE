"""
Compute the diff between a source drawio state and a PASS canonical state.

Used by the diff-mode pipeline to give the verifier LLM the exact cell
structures that the task creates/modifies, instead of asking it to guess.
"""

from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..adapter.core.schema import CanonicalState


# ── cell extraction ───────────────────────────────────────────────────────────

def extract_cells_from_canonical(state: "CanonicalState") -> dict[str, dict]:
    """Return id → cell-dict map from a CanonicalState object."""
    d = state.to_dict() if hasattr(state, "to_dict") else state
    out: dict[str, dict] = {}
    pages = (d.get("state") or {}).get("document", {}).get("pages", [])
    for page in pages:
        for c in page.get("cells", []):
            cid = c.get("id")
            if cid and cid not in ("0", "1"):
                out[cid] = c
    return out


def extract_cells_from_xml(source_xml: str) -> dict[str, dict]:
    """Return id → cell-dict map by statically parsing raw mxfile XML.

    Does NOT require a running drawio process — suitable for computing
    the source-side of the diff in LLM mode.
    """
    from ..adapter.drawio.parser import parse_drawio_xml

    doc = parse_drawio_xml(source_xml)
    out: dict[str, dict] = {}
    for page in doc.pages:
        for c in page.cells:
            if c.id in ("0", "1"):
                continue
            geo: dict | None = None
            if c.geometry:
                g = c.geometry
                geo = {"x": g.x, "y": g.y, "width": g.width, "height": g.height}
            out[c.id] = {
                "id": c.id,
                "value": c.value or "",
                "vertex": bool(c.vertex),
                "edge": bool(c.edge),
                "style": c.style or {},
                "style_base": c.style_base,
                "geometry": geo,
                "source": c.source,
                "target": c.target,
                "parent": c.parent,
                "layer_id": c.layer_id,
                "visible": getattr(c, "visible", True),
            }
    return out


# ── diff computation ──────────────────────────────────────────────────────────

def compute_diff(pre_cells: dict[str, dict],
                 post_cells: dict[str, dict]) -> dict:
    """Compare two id→cell-dict maps and return a structured diff."""
    pre_ids = set(pre_cells)
    post_ids = set(post_cells)

    added   = [post_cells[i] for i in sorted(post_ids - pre_ids)]
    removed = [pre_cells[i]  for i in sorted(pre_ids  - post_ids)]

    modified: list[dict] = []
    for cid in sorted(pre_ids & post_ids):
        b, a = pre_cells[cid], post_cells[cid]
        if _cell_changed(b, a):
            modified.append({"id": cid, "before": b, "after": a})

    return {"added": added, "modified": modified, "removed": removed}


def _cell_changed(before: dict, after: dict) -> bool:
    for k in ("value", "style", "geometry", "source", "target", "visible"):
        if before.get(k) != after.get(k):
            return True
    return False


def is_empty(diff: dict) -> bool:
    return (not diff.get("added") and
            not diff.get("modified") and
            not diff.get("removed"))


# ── rendering ─────────────────────────────────────────────────────────────────

def render_diff_for_prompt(diff: dict, max_cells: int = 60) -> str:
    """Human-readable diff suitable for injection into a verifier LLM prompt."""
    added    = diff.get("added", [])
    modified = diff.get("modified", [])
    removed  = diff.get("removed", [])

    if not added and not modified and not removed:
        return "(no changes detected between source and PASS state)"

    lines: list[str] = []
    count = 0

    if added:
        lines.append(f"ADDED ({len(added)} new cells):")
        for c in added:
            if count >= max_cells:
                lines.append("  ... (truncated)")
                break
            lines.append("  + " + _fmt_cell(c))
            count += 1

    if modified:
        lines.append(f"MODIFIED ({len(modified)} cells):")
        for m in modified:
            if count >= max_cells:
                lines.append("  ... (truncated)")
                break
            b, a = m["before"], m["after"]
            val_change = ""
            if b.get("value") != a.get("value"):
                val_change = f"  value: {b.get('value')!r} → {a.get('value')!r}"
            lines.append(f"  ~ id={m['id']}{val_change}")
            # style key diffs
            bs = b.get("style") or {}
            as_ = a.get("style") or {}
            for k in sorted(set(bs) | set(as_)):
                bv, av = bs.get(k), as_.get(k)
                if bv != av:
                    lines.append(f"      style.{k}: {bv!r} → {av!r}")
            # geometry diffs
            bg = b.get("geometry") or {}
            ag = a.get("geometry") or {}
            for k in ("x", "y", "width", "height"):
                bv, av = bg.get(k), ag.get(k)
                if bv != av:
                    lines.append(f"      geo.{k}: {bv} → {av}")
            count += 1

    if removed:
        lines.append(f"REMOVED ({len(removed)} cells):")
        for c in removed:
            if count >= max_cells:
                lines.append("  ... (truncated)")
                break
            lines.append("  - " + _fmt_cell(c))
            count += 1

    return "\n".join(lines)


def _fmt_cell(c: dict) -> str:
    style  = c.get("style") or {}
    shape  = style.get("shape", "")
    tag    = shape or c.get("style_base") or (
        "edge" if c.get("edge") else "vertex" if c.get("vertex") else "?"
    )
    _v = c.get("value")
    val    = ("" if _v is None else str(_v))[:50]
    parts  = [f"[{tag}]", f"id={c.get('id')}", f"value={val!r}"]

    g = c.get("geometry") or {}
    if all(g.get(k) is not None for k in ("x", "y", "width", "height")):
        parts.append(
            f"geo:({g['x']:.0f},{g['y']:.0f},{g['width']:.0f}×{g['height']:.0f})"
        )

    if c.get("edge"):
        parts.append(f"src→tgt:{c.get('source')!r}→{c.get('target')!r}")

    kv = {k: v for k, v in style.items() if k != "shape"}
    if kv:
        kv_str = ", ".join(f"{k}={v!r}" for k, v in list(kv.items())[:8])
        parts.append(f"style:{{{kv_str}}}")

    return "  ".join(parts)
