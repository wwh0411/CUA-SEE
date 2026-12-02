"""
Parse the XML string returned by drawio's EditorUi.getFileData(true, ...).

The XML is the canonical persistent form drawio writes to .drawio files:

  <mxfile>
    <diagram id="..." name="Page-1">
      <mxGraphModel ...>
        <root>
          <mxCell id="0"/>
          <mxCell id="1" parent="0"/>                  <- default layer
          <mxCell id="2" parent="1" vertex="1" value="A" style="...">
            <mxGeometry x="0" y="0" width="120" height="60" as="geometry"/>
          </mxCell>
          ...
        </root>
      </mxGraphModel>
    </diagram>
    <diagram .../>
  </mxfile>

A cell whose parent is "0" is a layer; everything else is a vertex or edge
(or a child of a group/swimlane). Layers always carry parent="0".
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Iterable


# ── style parsing ─────────────────────────────────────────────────────────────

def parse_style(style: str | None) -> tuple[str | None, dict[str, str]]:
    """Return (base_style_name, {key: value}). Tokens without '=' are base names.
    Per drawio convention, the first such token is the named base style; if more
    than one base name appears we keep the first (drawio's runtime does the same)."""
    if not style:
        return None, {}
    base: str | None = None
    kv: dict[str, str] = {}
    for tok in style.split(";"):
        tok = tok.strip()
        if not tok:
            continue
        if "=" in tok:
            k, v = tok.split("=", 1)
            kv[k.strip()] = v.strip()
        elif base is None:
            base = tok
    return base, kv


# ── dataclasses ───────────────────────────────────────────────────────────────

@dataclass
class CellGeometry:
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None
    relative: bool = False
    source_point: tuple[float, float] | None = None
    target_point: tuple[float, float] | None = None
    points: list[tuple[float, float]] = field(default_factory=list)
    offset: tuple[float, float] | None = None


@dataclass
class DrawioCell:
    id: str
    parent: str | None
    vertex: bool
    edge: bool
    value: str
    style_raw: str
    style_base: str | None
    style: dict[str, str]
    geometry: CellGeometry | None
    source: str | None
    target: str | None
    visible: bool
    collapsed: bool
    connectable: bool

    # populated after the page is fully parsed
    layer_id: str | None = field(default=None)

    def is_group(self, children_by_parent: dict[str, list[str]]) -> bool:
        return bool(children_by_parent.get(self.id))


@dataclass
class DrawioLayer:
    id: str
    name: str
    visible: bool
    locked: bool
    cell_ids: list[str] = field(default_factory=list)


@dataclass
class DrawioPage:
    id: str
    name: str
    cells: list[DrawioCell] = field(default_factory=list)
    layers: list[DrawioLayer] = field(default_factory=list)
    background: str | None = None

    # quick indexes (built lazily by helpers)
    def cell_by_id(self, cid: str) -> DrawioCell | None:
        for c in self.cells:
            if c.id == cid:
                return c
        return None

    def cells_by_label(self, label: str) -> list[DrawioCell]:
        return [c for c in self.cells if c.value == label]

    def cells_matching(self, predicate) -> list[DrawioCell]:
        return [c for c in self.cells if predicate(c)]


@dataclass
class DrawioDocument:
    pages: list[DrawioPage] = field(default_factory=list)

    def page_by_id(self, pid: str) -> DrawioPage | None:
        for p in self.pages:
            if p.id == pid:
                return p
        return None

    def page_by_name(self, name: str) -> DrawioPage | None:
        for p in self.pages:
            if p.name == name:
                return p
        return None


# ── parser ────────────────────────────────────────────────────────────────────

def _float(s: str | None) -> float | None:
    if s is None:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _bool(s: str | None, default: bool = False) -> bool:
    if s is None:
        return default
    return s in ("1", "true", "True")


def _parse_geometry(geom_el: ET.Element | None) -> CellGeometry | None:
    if geom_el is None:
        return None
    g = CellGeometry(
        x=_float(geom_el.get("x")),
        y=_float(geom_el.get("y")),
        width=_float(geom_el.get("width")),
        height=_float(geom_el.get("height")),
        relative=_bool(geom_el.get("relative")),
    )
    for child in geom_el:
        if child.tag == "mxPoint":
            x, y = _float(child.get("x")) or 0.0, _float(child.get("y")) or 0.0
            kind = child.get("as")
            if kind == "sourcePoint":
                g.source_point = (x, y)
            elif kind == "targetPoint":
                g.target_point = (x, y)
            elif kind == "offset":
                g.offset = (x, y)
        elif child.tag == "Array" and child.get("as") == "points":
            for pt in child.findall("mxPoint"):
                g.points.append((_float(pt.get("x")) or 0.0, _float(pt.get("y")) or 0.0))
    return g


def _resolve_value(cell_el: ET.Element) -> str:
    """drawio stores value either as the @value attribute (plain string) or, for
    user objects with custom attributes, as the parent <UserObject label='...'>
    wrapping an <mxCell>. _parse_cell handles both — this just extracts the label."""
    return cell_el.get("value", "") or ""


def _parse_cell(cell_el: ET.Element, value_override: str | None = None,
                user_attrs: dict | None = None) -> DrawioCell:
    style_raw = cell_el.get("style", "") or ""
    base, kv = parse_style(style_raw)
    geom = _parse_geometry(cell_el.find("mxGeometry"))

    value = value_override if value_override is not None else _resolve_value(cell_el)

    cell = DrawioCell(
        id=cell_el.get("id", ""),
        parent=cell_el.get("parent"),
        vertex=_bool(cell_el.get("vertex")),
        edge=_bool(cell_el.get("edge")),
        value=value,
        style_raw=style_raw,
        style_base=base,
        style=kv,
        geometry=geom,
        source=cell_el.get("source"),
        target=cell_el.get("target"),
        visible=_bool(cell_el.get("visible"), default=True),
        collapsed=_bool(cell_el.get("collapsed")),
        connectable=_bool(cell_el.get("connectable"), default=True),
    )
    if user_attrs:
        # User-object custom attributes are exposed under style for now to keep
        # the schema flat; evaluator code that needs them can do `cell.style.get(k)`.
        for k, v in user_attrs.items():
            if k not in cell.style:
                cell.style[k] = v
    return cell


def _iter_cell_elements(root_el: ET.Element) -> Iterable[tuple[ET.Element, str | None, dict | None]]:
    """Walk <root> yielding (mxCell, value_override, user_attrs). Handles both
    plain <mxCell> and <UserObject ... ><mxCell ../></UserObject> / <object ...><mxCell ../></object>."""
    for child in root_el:
        if child.tag == "mxCell":
            yield child, None, None
        elif child.tag in ("UserObject", "object"):
            inner = child.find("mxCell")
            if inner is None:
                continue
            attrs = dict(child.attrib)
            label = attrs.pop("label", None) or attrs.pop("name", None) or ""
            # the user object's id replaces the inner mxCell's id at runtime
            outer_id = attrs.pop("id", None)
            if outer_id and not inner.get("id"):
                inner.set("id", outer_id)
            yield inner, label, attrs


def _parse_page(diagram_el: ET.Element) -> DrawioPage:
    page = DrawioPage(
        id=diagram_el.get("id", ""),
        name=diagram_el.get("name", ""),
    )

    model_el = diagram_el.find("mxGraphModel")
    if model_el is None:
        return page
    page.background = model_el.get("background")
    root_el = model_el.find("root")
    if root_el is None:
        return page

    layer_ids: set[str] = set()
    for cell_el, val, attrs in _iter_cell_elements(root_el):
        parent = cell_el.get("parent")
        cell = _parse_cell(cell_el, value_override=val, user_attrs=attrs)
        page.cells.append(cell)

        # layers: top-level cells whose parent is "0" (the model root)
        if parent == "0":
            layer_ids.add(cell.id)
            _, layer_style = parse_style(cell.style_raw)
            page.layers.append(DrawioLayer(
                id=cell.id,
                name=cell.value or ("Background" if cell.id == "1" else cell.id),
                visible=cell.visible,
                locked=layer_style.get("locked", "0") in ("1", "true"),
            ))

    # resolve layer_id per cell by walking parents until hitting a layer
    by_id = {c.id: c for c in page.cells}
    for c in page.cells:
        cur = c.parent
        # If the cell itself is a layer (parent="0"), it has no layer_id.
        if c.id in layer_ids:
            continue
        while cur and cur not in layer_ids and cur in by_id:
            cur = by_id[cur].parent
        c.layer_id = cur if cur in layer_ids else None
        if c.layer_id:
            for layer in page.layers:
                if layer.id == c.layer_id:
                    layer.cell_ids.append(c.id)
                    break

    return page


def parse_drawio_xml(xml: str) -> DrawioDocument:
    """Top-level: parse the XML returned by getFileData(true) into a DrawioDocument."""
    if not xml:
        return DrawioDocument()
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise ValueError(f"Invalid drawio XML: {e}") from e

    doc = DrawioDocument()
    if root.tag == "mxfile":
        for diag in root.findall("diagram"):
            doc.pages.append(_parse_page(diag))
    elif root.tag == "diagram":
        doc.pages.append(_parse_page(root))
    elif root.tag == "mxGraphModel":
        # Wrap into a synthetic single-page document.
        synth = ET.Element("diagram", {"id": "synthetic", "name": "Page-1"})
        synth.append(root)
        doc.pages.append(_parse_page(synth))
    return doc


# ── serialization helpers ─────────────────────────────────────────────────────

def doc_to_dict(doc: DrawioDocument) -> dict:
    """Plain-dict view of a parsed document — used to fill CanonicalState.state."""
    return {
        "pages": [
            {
                "id": p.id,
                "name": p.name,
                "background": p.background,
                "layers": [
                    {"id": l.id, "name": l.name, "visible": l.visible,
                     "locked": l.locked, "cell_ids": list(l.cell_ids)}
                    for l in p.layers
                ],
                "cells": [
                    {
                        "id": c.id,
                        "parent": c.parent,
                        "layer_id": c.layer_id,
                        "vertex": c.vertex,
                        "edge": c.edge,
                        "value": c.value,
                        "style_raw": c.style_raw,
                        "style_base": c.style_base,
                        "style": dict(c.style),
                        "geometry": (
                            None if c.geometry is None else {
                                "x": c.geometry.x, "y": c.geometry.y,
                                "width": c.geometry.width, "height": c.geometry.height,
                                "relative": c.geometry.relative,
                                "source_point": c.geometry.source_point,
                                "target_point": c.geometry.target_point,
                                "points": list(c.geometry.points),
                                "offset": c.geometry.offset,
                            }
                        ),
                        "source": c.source,
                        "target": c.target,
                        "visible": c.visible,
                        "collapsed": c.collapsed,
                        "connectable": c.connectable,
                    }
                    for c in p.cells
                ],
            }
            for p in doc.pages
        ],
    }
