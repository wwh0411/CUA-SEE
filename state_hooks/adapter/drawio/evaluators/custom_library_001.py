"""
Task drawio-custom-library-001.

Instruction (paraphrased):
  Import a custom shape library file (.xml) via File > Open Library / Import
  Library. Drag shapes from the imported library onto the canvas. Mix custom
  and built-in shapes. Save and export.

State-based check (best-effort — see note):
  - At least one vertex uses style.shape that's not blank (i.e. a non-default
    shape resource — the basic rectangle/ellipse have no explicit shape key).
  - At least one vertex without shape= present (mixing built-in and custom).
  - File saved.

NOTE: drawio does not write "loaded libraries" into the saved file. We can
only observe that *shapes from a library style* ended up on the canvas. If
no library was imported, the agent would have had to add `shape=` cells
manually — which the task explicitly forbids ("must be from custom library").
This is the closest state-only proxy to "the agent used a custom library".
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages")])

    has_custom_shape = False
    has_plain_vertex = False
    for c in page.get("cells") or []:
        if not c.get("vertex"):
            continue
        style = c.get("style") or {}
        if style.get("shape"):
            has_custom_shape = True
        elif not (c.get("style_base")):  # no base style ⇒ plain rectangle
            has_plain_vertex = True

    return EvalResult.from_reasons([
        Reason(has_custom_shape,
               "at least one vertex uses style.shape (custom-library shape)"),
        Reason(has_plain_vertex,
               "at least one plain vertex (mixing built-in and custom shapes)"),
        Reason(post.meta.modified is False,
               f"file saved (modified={post.meta.modified})"),
    ])
