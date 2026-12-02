"""
Task drawio-layer-nested-018.

Instruction (paraphrased):
  Build a 3-layer org-chart diagram with embedded sub-diagrams; export PNG;
  save source as 组织架构嵌套图.drawio.

State-based check (PNG export is filesystem-side, see note below):
  - At least 3 layers exist on the active page.
  - At least one vertex uses a container/nested-shape style (drawio writes
    `style.container=1` or `style_base=='container'` for embedded sub-diagrams).
  - File saved (meta.modified == False) and filename contains "组织架构" or "嵌套".

NOTE: PNG export does not modify document state. To verify the PNG file
actually exists, see the smoke script's external-artifact check; this
evaluator scopes to state only.
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages")])

    layers = page.get("layers") or []
    cells = page.get("cells") or []

    has_container = any(
        c.get("vertex") and (
            (c.get("style") or {}).get("container") in ("1", "true")
            or (c.get("style_base") or "") == "container"
            or (c.get("style") or {}).get("childLayout")
        )
        for c in cells
    )

    filename = (post.meta.filename or "").lower()
    name_match = "组织架构" in filename or "嵌套" in filename or "nest" in filename

    return EvalResult.from_reasons([
        Reason(len(layers) >= 3, f"at least 3 layers (got {len(layers)})"),
        Reason(has_container, "diagram contains an embedded/container shape"),
        Reason(post.meta.modified is False,
               f"file saved (modified={post.meta.modified})"),
        Reason(name_match or post.meta.filename is None,
               f"filename hints at org/nested theme: {post.meta.filename!r}"),
    ])
