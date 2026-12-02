# -*- coding: utf-8 -*-
# v6 — adds text graphic objects (images) to Writer state
"""
LibreOffice Python macro — state-hook HTTP helper server.

Runs INSIDE LibreOffice's Python environment. Starts an HTTP server on
localhost:2017 returning full document state as JSON.

Auto-start: LibreOfficeAdapter writes an onStartApp event binding into
  registrymodifications.xcu so this runs on every LibreOffice startup.

Manual trigger:
  soffice "vnd.sun.star.script:state_hook_helper.py$start_server?language=Python&location=user"
"""

import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

import uno

_PORT    = 2017
_VERSION = "7.1"
_server_thread = None
_httpd = None

# ── UNO constants ─────────────────────────────────────────────────────────────
# Maps use both int keys (Linux) and string keys (macOS Enum.value)
_ALIGN_MAP = {
    0: "left", 1: "right", 2: "justified", 3: "center", 4: "left",
    "STANDARD": "left", "LEFT": "left", "RIGHT": "right",
    "CENTER": "center", "BLOCK": "justified",
}
_VALIGN_MAP = {
    0: "top", 1: "center", 2: "bottom",
    "STANDARD": "top", "TOP": "top", "CENTER": "center", "BOTTOM": "bottom",
}
_WEIGHT_BOLD  = 110   # CharWeight threshold (BOLD=150)
_POSTURE_NONE = {0, "NONE"}   # FontSlant.NONE (int on Linux, str on macOS)
_ULINE_NONE   = {0, "NONE"}   # FontUnderline.NONE
_STRIKE_NONE  = {0, "NONE"}

_LINE_SPACING_MODE = {
    0: "proportional", 1: "minimum", 2: "leading",
    3: "fixed", 4: "leading", 5: "proportional",
    "PROP": "proportional", "MINIMUM": "minimum", "LEADING": "leading",
    "FIX": "fixed",
}
_CELL_TYPE = {
    0: "empty", 1: "numeric", 2: "string", 3: "formula", 4: "boolean",
    "EMPTY": "empty", "VALUE": "numeric", "TEXT": "string",
    "FORMULA": "formula",
}
_COND_OP_MAP = {
    0: "none", 1: "equal", 2: "not_equal", 3: "greater",
    4: "greater_equal", 5: "less", 6: "less_equal",
    7: "between", 8: "not_between", 9: "formula",
    "NONE": "none", "EQUAL": "equal", "NOT_EQUAL": "not_equal",
    "GREATER": "greater", "GREATER_EQUAL": "greater_equal",
    "LESS": "less", "LESS_EQUAL": "less_equal",
    "BETWEEN": "between", "NOT_BETWEEN": "not_between",
    "FORMULA": "formula",
}

# ── generic helpers ───────────────────────────────────────────────────────────

def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _color(val):
    """UNO color int → '#rrggbb' or None if automatic (-1 / 0xFFFFFFFF)."""
    if val is None or val < 0 or val == 0xFFFFFFFF:
        return None
    return f"#{val & 0xFFFFFF:06x}"


def _enum_name(val, default=""):
    """Convert UNO Enum → string name, int → int, else default.

    macOS returns uno.Enum objects (unhashable) for many UNO properties;
    Linux returns plain int. This normalises both to a dict-key-safe type.
    """
    if isinstance(val, (int, float)):
        return int(val)
    if hasattr(val, "value"):
        return val.value
    return default


def _ls(ls_struct):
    if ls_struct is None:
        return None
    return {"mode": _LINE_SPACING_MODE.get(_enum_name(ls_struct.Mode), str(ls_struct.Mode)),
            "height": ls_struct.Height}


_NUMBERING_TYPE_MAP = {
    0: "upper_letter", 1: "lower_letter", 2: "roman_upper", 3: "roman_lower",
    4: "arabic", 5: "none", 6: "char_special", 7: "page", 8: "bitmap",
    "CHARS_UPPER_LETTER": "upper_letter", "CHARS_LOWER_LETTER": "lower_letter",
    "ROMAN_UPPER": "roman_upper", "ROMAN_LOWER": "roman_lower",
    "ARABIC": "arabic", "NUMBER_NONE": "none", "CHAR_SPECIAL": "char_special",
    "PAGE_DESCRIPTOR": "page", "BITMAP": "bitmap",
}

def _numbering_type_str(para):
    """Return 'numbered', 'bullet', or None from NumberingRules."""
    try:
        rules = para.NumberingRules
        if rules is None:
            return None
        level = _safe(lambda: para.NumberingLevel, 0)
        if level is None or level < 0:
            return None
        props = rules.getByIndex(max(0, level))
        for p in props:
            if p.Name == "NumberingType":
                val = _enum_name(p.Value)
                nt = _NUMBERING_TYPE_MAP.get(val)
                if nt in ("char_special", "bitmap"):
                    return "bullet"
                elif nt == "none":
                    return None
                elif nt is not None:
                    return "numbered"
                return None
        return None
    except Exception:
        return None


# ── character / paragraph formatting ─────────────────────────────────────────

def _highlight_color(obj):
    """Return the effective highlight/background color as an int, or None.

    LibreOffice has two properties:
      - CharHighlight: legacy enum (com.sun.star.awt.FontHighlightColor).
        Value 0xFFFFFF means "no highlight" in the enum.  Value -1 / 0xFFFFFFFF
        means automatic/unset.
      - CharBackColor: modern RGB property.  0xFFFFFFFF / -1 means transparent.

    Pass code may set either or both.  We expose whichever is a meaningful
    (non-white, non-automatic) color, preferring CharHighlight when valid
    because it maps to visible "highlighting" in the UI.
    """
    hl = _safe(lambda: obj.CharHighlight, -1)
    if hl is not None and hl not in (-1, 0xFFFFFF, 0xFFFFFFFF):
        return hl
    bc = _safe(lambda: obj.CharBackColor, -1)
    if bc is not None and bc not in (-1, 0xFFFFFFFF):
        return bc
    return None


def _char_props(obj) -> dict:
    """Extract character properties from any XPropertySet (para, portion, cell)."""
    weight = _safe(lambda: obj.CharWeight, 0) or 0
    posture  = _enum_name(_safe(lambda: obj.CharPosture, 0))
    uline    = _enum_name(_safe(lambda: obj.CharUnderline, 0))
    strike   = _enum_name(_safe(lambda: obj.CharStrikeout, 0))
    return {
        "font_name":     _safe(lambda: obj.CharFontName),
        "font_size":     _safe(lambda: obj.CharHeight),        # points
        "bold":          weight > _WEIGHT_BOLD,
        "italic":        posture not in _POSTURE_NONE,
        "underline":     uline not in _ULINE_NONE,
        "underline_style": _safe(lambda: int(obj.CharUnderline), 0),
        "underline_color": _safe(lambda: _color(obj.CharUnderlineColor)),
        "strikethrough": strike not in _STRIKE_NONE,
        "color":         _safe(lambda: _color(obj.CharColor)),
        "bg_color":      _safe(lambda: _color(_highlight_color(obj))),
        "superscript":   (_safe(lambda: obj.CharEscapement) or 0) > 0,
        "subscript":     (_safe(lambda: obj.CharEscapement) or 0) < 0,
        "language":      _safe(lambda: obj.CharLocale.Language),
        "kerning":       _safe(lambda: obj.CharKerning),
        "char_style":    _safe(lambda: obj.CharStyleName),
    }


def _para_props(para) -> dict:
    """Paragraph-level properties (extends char props)."""
    p = _char_props(para)
    p.update({
        "style":          _safe(lambda: para.ParaStyleName),
        "alignment":      _ALIGN_MAP.get(_enum_name(_safe(lambda: para.ParaAdjust, 0)), "left"),
        "line_spacing":   _safe(lambda: _ls(para.ParaLineSpacing)),
        "space_above":    _safe(lambda: para.ParaTopMargin),    # 1/100 mm
        "space_below":    _safe(lambda: para.ParaBottomMargin),
        "left_margin":    _safe(lambda: para.ParaLeftMargin),
        "right_margin":   _safe(lambda: para.ParaRightMargin),
        "first_indent":   _safe(lambda: para.ParaFirstLineIndent),
        "outline_level":  _safe(lambda: para.OutlineLevel, 0),  # 0=body, 1-9=heading
        "numbering_level":_safe(lambda: para.NumberingLevel, -1),
        "is_list_item":   _safe(lambda: para.NumberingIsNumber, False),
        "numbering_type": _numbering_type_str(para),
        "keep_together":  _safe(lambda: para.ParaKeepTogether, False),
        "page_break_before": _safe(lambda: (
            para.BreakType.value in ("PAGE_BEFORE", "PAGE_BOTH")
            if hasattr(para.BreakType, "value")
            else int(para.BreakType) in (2, 4)
        ), False),
        "tab_stops":      _safe(lambda: [
            {"pos": t.Position, "align": t.Alignment} for t in para.ParaTabStops
        ], []),
    })
    return p


def _portion_props(portion) -> dict | None:
    ptype = _safe(lambda: portion.TextPortionType, "")
    text  = _safe(lambda: portion.getString(), "")
    if not text or ptype not in ("Text", ""):
        return None
    p = _char_props(portion)
    p["text"] = text
    p["hyperlink_url"] = _safe(lambda: portion.HyperLinkURL, "")
    p["hyperlink_name"] = _safe(lambda: portion.HyperLinkName, "")
    return p


# ── Writer ────────────────────────────────────────────────────────────────────

def _enumerate_paragraphs(xText, max_para=500) -> list:
    result = []
    try:
        en = xText.createEnumeration()
        while en.hasMoreElements() and len(result) < max_para:
            el = en.nextElement()
            if _safe(lambda: el.supportsService("com.sun.star.text.TextTable"), False):
                result.append({"text": "", "is_table": True,
                                "table_name": _safe(lambda: el.Name, ""),
                                "fmt": {}, "portions": []})
                continue
            if not _safe(lambda: el.supportsService("com.sun.star.text.Paragraph"), False):
                continue
            text  = _safe(lambda: el.getString(), "")
            fmt   = _para_props(el)
            portions = []
            try:
                pen = el.createEnumeration()
                while pen.hasMoreElements():
                    pp = _portion_props(pen.nextElement())
                    if pp:
                        portions.append(pp)
            except Exception:
                pass
            result.append({"text": text, "is_table": False, "fmt": fmt, "portions": portions})
    except Exception:
        pass
    return result


def _writer_footnotes(doc) -> list:
    notes = []
    try:
        xNotes = doc.getFootnotes()
        for i in range(xNotes.getCount()):
            fn = xNotes.getByIndex(i)
            notes.append({
                "type":    "footnote",
                "anchor":  _safe(lambda: fn.getAnchorText().getString(), ""),
                "content": _safe(lambda: fn.getText().getString(), ""),
            })
    except Exception:
        pass
    try:
        xEnd = doc.getEndnotes()
        for i in range(xEnd.getCount()):
            fn = xEnd.getByIndex(i)
            notes.append({
                "type":    "endnote",
                "anchor":  _safe(lambda: fn.getAnchorText().getString(), ""),
                "content": _safe(lambda: fn.getText().getString(), ""),
            })
    except Exception:
        pass
    return notes


def _writer_styles_used(paragraphs) -> list:
    seen, result = set(), []
    for p in paragraphs:
        s = p.get("fmt", {}).get("style")
        if s and s not in seen:
            seen.add(s)
            result.append(s)
    return result


def _writer_outline(paragraphs) -> list:
    """Heading hierarchy from outline_level > 0."""
    return [
        {"level": p["fmt"].get("outline_level", 0), "text": p["text"]}
        for p in paragraphs
        if not p.get("is_table") and p.get("fmt", {}).get("outline_level", 0) > 0
    ]


def _page_style_info(doc) -> dict:
    try:
        styles = doc.getStyleFamilies().getByName("PageStyles")
        pg = None
        for name in ("Default Page Style", "Standard", "Default"):
            try:
                pg = styles.getByName(name)
                break
            except Exception:
                continue
        if pg is None and styles.getCount() > 0:
            pg = styles.getByIndex(0)
        if pg is None:
            return {}
        col_count = 1
        try:
            tc = pg.TextColumns
            if tc:
                col_count = tc.getColumnCount()
        except Exception:
            pass
        header_paragraphs = []
        try:
            if _safe(lambda: pg.HeaderIsOn, False):
                header_paragraphs = _enumerate_paragraphs(pg.HeaderText)
        except Exception:
            pass
        footer_paragraphs = []
        try:
            if _safe(lambda: pg.FooterIsOn, False):
                footer_paragraphs = _enumerate_paragraphs(pg.FooterText)
        except Exception:
            pass
        return {
            "width":           _safe(lambda: pg.Width),
            "height":          _safe(lambda: pg.Height),
            "margin_top":      _safe(lambda: pg.TopMargin),
            "margin_bottom":   _safe(lambda: pg.BottomMargin),
            "margin_left":     _safe(lambda: pg.LeftMargin),
            "margin_right":    _safe(lambda: pg.RightMargin),
            "orientation":     "landscape" if _safe(lambda: pg.Width, 0) > _safe(lambda: pg.Height, 0) else "portrait",
            "column_count":    col_count,
            "header_enabled":  _safe(lambda: pg.HeaderIsOn, False),
            "footer_enabled":  _safe(lambda: pg.FooterIsOn, False),
            "header_text":     _safe(lambda: pg.HeaderText.getString(), ""),
            "header_paragraphs": header_paragraphs,
            "footer_text":     _safe(lambda: pg.FooterText.getString(), ""),
            "footer_paragraphs": footer_paragraphs,
        }
    except Exception:
        return {}


def _writer_doc_stats(doc) -> dict:
    try:
        stats = {s.Name: s.Value for s in doc.getDocumentProperties().DocumentStatistics}
        return {
            "word_count":    stats.get("WordCount"),
            "char_count":    stats.get("CharacterCount"),
            "para_count":    stats.get("ParagraphCount"),
            "page_count":    stats.get("PageCount"),
        }
    except Exception:
        return {}


def _writer_state(doc) -> dict:
    xText = _safe(lambda: doc.getText())
    paragraphs = _enumerate_paragraphs(xText) if xText else []
    text = _safe(lambda: xText.getString(), "") if xText else ""

    state = {
        "text":              text,
        "paragraphs":        paragraphs,
        "paragraph_count":   len([p for p in paragraphs if not p.get("is_table")]),
        "styles_used":       _writer_styles_used(paragraphs),
        "outline":           _writer_outline(paragraphs),
        "page_style":        _page_style_info(doc),
        "doc_stats":         _writer_doc_stats(doc),
        "footnotes":         _writer_footnotes(doc),
        "footnote_count":    0,
    }
    state["footnote_count"] = len(state["footnotes"])

    # tables
    tables = []
    try:
        xTbl = doc.getTextTables()
        for i in range(xTbl.getCount()):
            t = xTbl.getByIndex(i)
            n_rows = _safe(lambda: t.getRows().getCount(), 0)
            n_cols = _safe(lambda: t.getColumns().getCount(), 0)
            cells = {}
            for r in range(min(n_rows, 50)):
                for c in range(min(n_cols, 50)):
                    try:
                        cell = t.getCellByPosition(c, r)
                        ct = cell.getText()
                        cell_text = ct.getString()
                        # paragraph format of first paragraph in cell
                        cell_fmt = {}
                        try:
                            en = ct.createEnumeration()
                            if en.hasMoreElements():
                                cell_fmt = _para_props(en.nextElement())
                        except Exception:
                            pass
                        cells[f"{r},{c}"] = {
                            "text": cell_text, "fmt": cell_fmt,
                            "bg_color": _safe(lambda: _color(cell.BackColor)),
                            "border_top": _safe(lambda: cell.TopBorder.OuterLineWidth > 0, False),
                            "border_bottom": _safe(lambda: cell.BottomBorder.OuterLineWidth > 0, False),
                            "border_left": _safe(lambda: cell.LeftBorder.OuterLineWidth > 0, False),
                            "border_right": _safe(lambda: cell.RightBorder.OuterLineWidth > 0, False),
                        }
                    except Exception:
                        pass
            tables.append({
                "name":      _safe(lambda: t.Name, ""),
                "row_count": n_rows, "col_count": n_cols,
                "cells":     cells,
            })
    except Exception:
        pass
    state["tables"]      = tables
    state["table_count"] = len(tables)

    # comments
    comments = []
    try:
        en = doc.getTextFields().createEnumeration()
        while en.hasMoreElements():
            f = en.nextElement()
            if _safe(lambda: f.supportsService("com.sun.star.text.TextField.Annotation"), False):
                comments.append({
                    "author":  _safe(lambda: f.getPropertyValue("Author"), ""),
                    "content": _safe(lambda: f.getPropertyValue("Content"), ""),
                    "date":    _safe(lambda: str(f.getPropertyValue("DateTimeValue")), ""),
                    "resolved":_safe(lambda: f.getPropertyValue("Resolved"), False),
                })
    except Exception:
        pass
    state["comments"]      = comments
    state["comment_count"] = len(comments)

    # tracked changes (redlines)
    redlines = []
    try:
        en = doc.getRedlines().createEnumeration()
        while en.hasMoreElements():
            r = en.nextElement()
            redlines.append({
                "author":  _safe(lambda: r.getPropertyValue("Author"), ""),
                "type":    _safe(lambda: r.getPropertyValue("RedlineType"), ""),
                "comment": _safe(lambda: r.getPropertyValue("RedlineComment"), ""),
                "date":    _safe(lambda: str(r.getPropertyValue("DateTimeValue")), ""),
            })
    except Exception:
        pass
    state["tracked_changes"]      = redlines
    state["tracked_change_count"] = len(redlines)

    # bookmarks
    bookmarks = []
    try:
        xBM = doc.getBookmarks()
        for name in xBM.getElementNames():
            bm = xBM.getByName(name)
            bookmarks.append({
                "name": name,
                "text": _safe(lambda: bm.getString(), ""),
            })
    except Exception:
        pass
    state["bookmarks"]      = bookmarks
    state["bookmark_count"] = len(bookmarks)

    # graphic objects (images) — getGraphicObjects(), not getTextGraphicObjects()
    images = []
    _img_dbg = None
    try:
        xGO = doc.getGraphicObjects()
        names = list(xGO.getElementNames()) if xGO else []
        for name in names:
            go = xGO.getByName(name)
            images.append({
                "name":       name,
                "width":      _safe(lambda: go.Width, 0),
                "height":     _safe(lambda: go.Height, 0),
                "graphic_url": _safe(lambda: go.GraphicURL, ""),
                "anchor_type": _enum_name(_safe(lambda: go.AnchorType, 0)),
                "size_protected": _safe(lambda: go.SizeProtect, False),
            })
    except Exception as _img_e:
        import traceback as _tb
        _img_dbg = _tb.format_exc()
    state["images"]      = images
    state["image_count"] = len(images)
    if _img_dbg:
        state["_img_debug"] = _img_dbg

    # cursor / selection / view
    try:
        ctrl = doc.getCurrentController()
        sel = ctrl.getSelection()
        if sel and sel.getCount() > 0:
            r0 = sel.getByIndex(0)
            state["selected_text"] = _safe(lambda: r0.getString(), "")
            state["cursor_fmt"]    = _para_props(r0)
        vc = ctrl.getViewCursor()
        state["cursor_page"]  = _safe(lambda: vc.getPage())
        state["zoom_level"]   = _safe(lambda: ctrl.getViewSettings().ZoomValue)
        state["view_mode"]    = _safe(lambda: ctrl.getViewSettings().ViewLayoutColumns)
    except Exception:
        pass

    return state


# ── Calc ──────────────────────────────────────────────────────────────────────

def _cell_props(cell) -> dict:
    p = _char_props(cell)
    h = _enum_name(_safe(lambda: cell.HoriJustify, 0))
    v = _enum_name(_safe(lambda: cell.VertJustify, 0))
    ct = _enum_name(_safe(lambda: cell.getType(), 0))
    p.update({
        "alignment":      _ALIGN_MAP.get(h, "left"),
        "vertical_align": _VALIGN_MAP.get(v, "top"),
        "bg_color":       _safe(lambda: _color(cell.CellBackColor)),
        "number_format":  _safe(lambda: cell.NumberFormat),
        "wrap_text":      _safe(lambda: cell.IsTextWrapped, False),
        "formula":        _safe(lambda: cell.getFormula()
                                 if cell.getFormula().startswith("=") else None),
        "cell_type":      _CELL_TYPE.get(ct, "unknown"),
        "border_top":     _safe(lambda: cell.TopBorder.OuterLineWidth > 0, False),
        "border_bottom":  _safe(lambda: cell.BottomBorder.OuterLineWidth > 0, False),
        "border_left":    _safe(lambda: cell.LeftBorder.OuterLineWidth > 0, False),
        "border_right":   _safe(lambda: cell.RightBorder.OuterLineWidth > 0, False),
    })
    return p


def _calc_named_ranges(doc) -> list:
    named = []
    try:
        xNR = getattr(doc, "NamedRanges", None)
        if xNR is None:
            xNR = doc.getNamedRanges()
        for name in xNR.getElementNames():
            nr = xNR.getByName(name)
            content = _safe(lambda: nr.Content, None)
            if content is None:
                content = _safe(lambda: nr.getContent(), "")
            named.append({
                "name":    name,
                "content": content if content is not None else "",
            })
    except Exception:
        pass
    return named


def _calc_sheet_charts(sh) -> list:
    charts = []
    try:
        xCharts = sh.getCharts()
        for i in range(xCharts.getCount()):
            tc = xCharts.getByIndex(i)
            ci = {"name": _safe(lambda: tc.getName(), "")}
            try:
                eo = tc.getEmbeddedObject()
                if eo is not None:
                    ci["has_title"] = _safe(lambda: eo.HasMainTitle, False)
                    if ci["has_title"]:
                        t = _safe(lambda: eo.getTitle())
                        ci["title"] = _safe(lambda: t.String, "") if t else ""
                    ci["has_legend"] = _safe(lambda: eo.HasLegend, False)
                    if ci["has_legend"]:
                        legend = _safe(lambda: eo.getLegend())
                        if legend:
                            align = _safe(lambda: legend.Alignment)
                            align_val = _enum_name(align) if align is not None else None
                            align_map = {0: "left", 1: "top", 2: "right", 3: "bottom",
                                         "LEFT": "left", "TOP": "top", "RIGHT": "right", "BOTTOM": "bottom"}
                            ci["legend_position"] = align_map.get(align_val, str(align_val)) if align_val is not None else None
                    area = _safe(lambda: eo.getArea())
                    if area:
                        fc = _safe(lambda: area.FillColor)
                        if fc is not None:
                            ci["chart_area_bg_color"] = "#{:06x}".format(fc & 0xFFFFFF)
                    diag = _safe(lambda: eo.getDiagram())
                    if diag:
                        ci["diagram_type"] = _safe(lambda: diag.DiagramType, "")
            except Exception:
                pass
            charts.append(ci)
    except Exception:
        pass
    return charts


def _calc_sheet_sparklines(sh) -> list:
    groups = []
    try:
        xGroups = sh.getSparklineGroups()
        for gi in range(len(xGroups)):
            grp = xGroups[gi]
            attrs = _safe(lambda: grp.getSparklineGroupAttributes(), None)
            type_val = _enum_name(_safe(lambda: attrs.Type, 0)) if attrs else 0
            type_map = {0: "line", 1: "column", 2: "stacked",
                        "Line": "line", "Column": "column", "Stacked": "stacked"}
            sparklines = []
            sls = _safe(lambda: grp.getSparklines(), [])
            for si in range(len(sls)):
                sl = sls[si]
                pos_col = _safe(lambda: sl.getColumn(), -1)
                pos_row = _safe(lambda: sl.getRow(), -1)
                dr = _safe(lambda: sl.getInputRange(), None)
                data_range = None
                if dr is not None:
                    data_range = {
                        "start_row": _safe(lambda: dr.StartRow, 0),
                        "start_col": _safe(lambda: dr.StartColumn, 0),
                        "end_row": _safe(lambda: dr.EndRow, 0),
                        "end_col": _safe(lambda: dr.EndColumn, 0),
                    }
                sparklines.append({
                    "row": pos_row, "col": pos_col,
                    "data_range": data_range,
                })
            groups.append({
                "type": type_map.get(type_val, str(type_val)),
                "sparkline_count": len(sparklines),
                "sparklines": sparklines,
            })
    except Exception:
        pass
    return groups


def _calc_sheet_cond_formats(doc, sh) -> list:
    results = []
    try:
        cur = sh.createCursor()
        cur.gotoStartOfUsedArea(False)
        cur.gotoEndOfUsedArea(True)
        ra = cur.getRangeAddress()

        seen = set()
        sample_rows = list(range(ra.StartRow, min(ra.StartRow + 5, ra.EndRow + 1)))
        mid_row = (ra.StartRow + ra.EndRow) // 2
        if mid_row not in sample_rows:
            sample_rows.append(mid_row)
        sample_cols = list(range(ra.StartColumn, min(ra.StartColumn + 5, ra.EndColumn + 1)))

        for ri in sample_rows:
            for ci in sample_cols:
                try:
                    cell = sh.getCellByPosition(ci, ri)
                    cf = cell.getPropertyValue("ConditionalFormat")
                    if cf is None or cf.getCount() == 0:
                        continue
                    for ei in range(cf.getCount()):
                        entry = cf.getByIndex(ei)
                        op = _enum_name(_safe(lambda: entry.Operator, ""))
                        f1 = str(_safe(lambda: entry.Formula1, ""))
                        f2 = str(_safe(lambda: entry.Formula2, ""))
                        sn = str(_safe(lambda: entry.StyleName, ""))
                        key = (str(op), f1, f2, sn)
                        if key in seen:
                            continue
                        seen.add(key)

                        bg = None
                        if sn:
                            try:
                                cs = doc.getStyleFamilies().getByName("CellStyles")
                                st = cs.getByName(sn)
                                bg_val = _safe(lambda: st.CellBackColor)
                                if bg_val is not None:
                                    bg = _color(bg_val)
                            except Exception:
                                pass

                        results.append({
                            "operator": _COND_OP_MAP.get(op, str(op)),
                            "formula1": f1,
                            "formula2": f2,
                            "style_name": sn,
                            "style_bg_color": bg,
                        })
                except Exception:
                    continue
    except Exception:
        pass
    return results


def _calc_sheet_state(doc, sh) -> dict:
    sdata = {
        "name":      _safe(lambda: sh.getName(), ""),
        "hidden":    _safe(lambda: not sh.IsVisible, False),
        "tab_color": _safe(lambda: _color(sh.TabColor)),
        "cells":     {},
        "used_range": None,
        "col_widths": {},
        "row_heights": {},
        "freeze_row":  None,
        "freeze_col":  None,
        "merged_cells": [],
        "charts": [],
        "sparkline_groups": [],
    }

    # used range + cell data
    try:
        cur = sh.createCursor()
        cur.gotoStartOfUsedArea(False)
        cur.gotoEndOfUsedArea(True)
        ra = cur.getRangeAddress()
        n_rows = ra.EndRow   - ra.StartRow   + 1
        n_cols = ra.EndColumn - ra.StartColumn + 1
        sdata["used_range"] = {
            "start_row": ra.StartRow, "start_col": ra.StartColumn,
            "end_row":   ra.EndRow,   "end_col":   ra.EndColumn,
            "rows": n_rows, "cols": n_cols,
        }
        cap_rows = min(n_rows, 500)
        end_r = ra.StartRow + cap_rows - 1
        try:
            arr = sh.getCellRangeByPosition(
                ra.StartColumn, ra.StartRow, ra.EndColumn, end_r
            ).getDataArray()
        except Exception:
            arr = None
        cell_map = {}
        if arr is not None:
            for ri, row in enumerate(arr):
                for ci, val in enumerate(row):
                    if val == "" or (isinstance(val, float) and val == 0.0):
                        continue
                    r_abs = ra.StartRow    + ri
                    c_abs = ra.StartColumn + ci
                    cell  = sh.getCellByPosition(c_abs, r_abs)
                    v = val if not isinstance(val, float) or val != int(val) else int(val)
                    cell_map[f"{r_abs},{c_abs}"] = {
                        "value":   v,
                        "display": _safe(lambda: cell.getString(), ""),
                        "fmt":     _safe(lambda: _cell_props(cell), {}),
                    }
                    if len(cell_map) >= 500:
                        break
                if len(cell_map) >= 500:
                    break
        else:
            for r in range(ra.StartRow, min(ra.EndRow + 1, ra.StartRow + 200)):
                for c in range(ra.StartColumn, ra.EndColumn + 1):
                    cell = sh.getCellByPosition(c, r)
                    ct = _enum_name(_safe(lambda: cell.getType(), 0))
                    if ct in (0, "EMPTY"):
                        continue
                    v = cell.getValue() if ct in (1, "VALUE") else cell.getString()
                    if isinstance(v, float) and v == int(v):
                        v = int(v)
                    cell_map[f"{r},{c}"] = {
                        "value":   v,
                        "display": _safe(lambda: cell.getString(), ""),
                        "fmt":     _safe(lambda: _cell_props(cell), {}),
                    }
                    if len(cell_map) >= 500:
                        break
                if len(cell_map) >= 500:
                    break
        sdata["cells"] = cell_map
    except Exception:
        pass

    # column widths (first 30 cols in used range)
    try:
        start_col = sdata["used_range"]["start_col"] if sdata["used_range"] else 0
        end_col   = min((sdata["used_range"]["end_col"] if sdata["used_range"] else 0) + 1, 30)
        cols_obj  = sh.getColumns()
        for ci in range(start_col, end_col):
            col = cols_obj.getByIndex(ci)
            sdata["col_widths"][ci] = _safe(lambda: col.Width)   # 1/100 mm
    except Exception:
        pass

    # row heights (first 50 rows in used range)
    try:
        start_row = sdata["used_range"]["start_row"] if sdata["used_range"] else 0
        end_row   = min((sdata["used_range"]["end_row"] if sdata["used_range"] else 0) + 1, 50)
        rows_obj  = sh.getRows()
        for ri in range(start_row, end_row):
            row = rows_obj.getByIndex(ri)
            sdata["row_heights"][ri] = _safe(lambda: row.Height)
    except Exception:
        pass

    # merged cells — use collapseToMergedArea (reliable on macOS + Linux)
    try:
        qcur = sh.createCursor()
        qcur.gotoStartOfUsedArea(False)
        qcur.gotoEndOfUsedArea(True)
        ra = qcur.getRangeAddress()
        for ri in range(ra.StartRow, min(ra.EndRow + 1, 200)):
            for ci in range(ra.StartColumn, min(ra.EndColumn + 1, 50)):
                cell = sh.getCellByPosition(ci, ri)
                mcur = sh.createCursorByRange(cell)
                mcur.collapseToMergedArea()
                addr = mcur.getRangeAddress()
                if addr.StartRow != addr.EndRow or addr.StartColumn != addr.EndColumn:
                    entry = f"{addr.StartRow},{addr.StartColumn}:{addr.EndRow},{addr.EndColumn}"
                    if entry not in sdata["merged_cells"]:
                        sdata["merged_cells"].append(entry)
    except Exception:
        pass

    # freeze rows/cols — use XViewSplitable.getSplitRow/Column (macOS compatible)
    try:
        ctrl = doc.getCurrentController()
        if ctrl is not None and _safe(lambda: ctrl.hasFrozenPanes(), False):
            fr = _safe(lambda: int(ctrl.getSplitRow()), 0)
            fc = _safe(lambda: int(ctrl.getSplitColumn()), 0)
            if fr > 0:
                sdata["freeze_row"] = fr
            if fc > 0:
                sdata["freeze_col"] = fc
    except Exception:
        pass

    # charts
    sdata["charts"] = _calc_sheet_charts(sh)

    # sparklines (LO 7.6+)
    sdata["sparkline_groups"] = _calc_sheet_sparklines(sh)

    # conditional formatting
    sdata["conditional_formats"] = _calc_sheet_cond_formats(doc, sh)

    # page style (print scaling)
    try:
        ps_name = _safe(lambda: sh.PageStyle, "Default")
        ps_fam = doc.getStyleFamilies().getByName("PageStyles")
        ps = ps_fam.getByName(ps_name)
        sdata["page_style"] = {
            "name":             ps_name,
            "page_scale":       _safe(lambda: ps.PageScale, 0),
            "scale_to_pages":   _safe(lambda: ps.ScaleToPages, 0),
            "scale_to_pages_x": _safe(lambda: ps.ScaleToPagesX, 0),
            "scale_to_pages_y": _safe(lambda: ps.ScaleToPagesY, 0),
        }
    except Exception:
        pass

    # cell annotations (notes)
    try:
        annots = sh.getAnnotations()
        ann_list = []
        for i in range(annots.getCount()):
            ann = annots.getByIndex(i)
            pos = ann.getPosition()
            txt = _safe(lambda: ann.getString(), "")
            if txt:
                ann_list.append({"row": pos.Row, "col": pos.Column, "text": txt})
        sdata["annotations"] = ann_list
    except Exception:
        sdata["annotations"] = []

    return sdata


def _calc_state(doc) -> dict:
    state = {}
    try:
        xSheets = doc.getSheets()
        names   = xSheets.getElementNames()
        state["sheet_count"]  = len(names)
        state["sheet_names"]  = list(names)
        state["named_ranges"] = _calc_named_ranges(doc)
        state["sheets"]       = [_calc_sheet_state(doc, xSheets.getByName(n)) for n in names]
    except Exception:
        state["sheets"] = []

    try:
        ctrl = doc.getCurrentController()
        state["active_sheet"]    = _safe(lambda: ctrl.getActiveSheet().getName())
        addr = ctrl.getCellAddress()
        state["cursor_cell"]     = {"row": addr.Row, "col": addr.Column, "sheet": addr.Sheet}
        cur_cell = ctrl.getActiveSheet().getCellByPosition(addr.Column, addr.Row)
        state["cursor_cell_fmt"] = _cell_props(cur_cell)
    except Exception:
        pass

    # zoom_level — separate block; getViewSettings() not available on Calc macOS,
    # try direct property first (SpreadsheetViewSettings interface)
    try:
        if ctrl is None:
            ctrl = doc.getCurrentController()
        zv = _safe(lambda: ctrl.ZoomValue)
        if zv is None:
            zv = _safe(lambda: ctrl.getPropertyValue("ZoomValue"))
        if zv is None:
            zv = _safe(lambda: ctrl.getViewSettings().ZoomValue)
        if zv is not None:
            state["zoom_level"] = int(zv)
    except Exception:
        pass

    return state


# ── Impress ───────────────────────────────────────────────────────────────────

_FILL_STYLE_MAP = {
    0: "none", 1: "solid", 2: "gradient", 3: "bitmap", 4: "hatch",
    "NONE": "none", "SOLID": "solid", "GRADIENT": "gradient",
    "BITMAP": "bitmap", "HATCH": "hatch",
}

_TRANSITION_MAP = {
    0: "none", 1: "blinds_h", 2: "blinds_v", 3: "box_in", 4: "box_out",
    5: "checkerboard_across", 6: "checkerboard_down", 7: "comb_h", 8: "comb_v",
    9: "cover_down", 10: "cover_left", 11: "cover_right", 12: "cover_up",
    13: "dissolve", 14: "fade_smoothly", 15: "fade_through_black",
    16: "push_down", 17: "push_left", 18: "push_right", 19: "push_up",
    20: "random", 21: "random_bars_h", 22: "random_bars_v",
    23: "split_h_in", 24: "split_h_out", 25: "split_v_in", 26: "split_v_out",
    27: "strips_left_down", 28: "strips_left_up", 29: "strips_right_down",
    30: "strips_right_up", 31: "uncover_down", 32: "uncover_left",
    33: "uncover_right", 34: "uncover_up", 35: "vertical_lines",
    36: "horizontal_lines", 37: "wipe_down", 38: "wipe_left",
    39: "wipe_right", 40: "wipe_up", 41: "wheel_1", 42: "wheel_2",
    43: "wheel_3", 44: "wheel_4", 45: "wheel_8",
}


def _shape_state(shape) -> dict:
    text = _safe(lambda: shape.getString(), "")
    s = {
        "type":     _safe(lambda: shape.getShapeType(), ""),
        "name":     _safe(lambda: shape.Name, ""),
        "text":     text,
        "position": {"x": _safe(lambda: shape.Position.X),
                     "y": _safe(lambda: shape.Position.Y)},
        "size":     {"width":  _safe(lambda: shape.Size.Width),
                     "height": _safe(lambda: shape.Size.Height)},
        "fmt":      _char_props(shape),
        "paragraphs": [],
    }
    # table shape: capture row/column counts and cell text via shape.Model
    try:
        model = shape.Model
        if model is not None and hasattr(model, "RowCount"):
            s["table_row_count"] = model.RowCount
            s["table_col_count"] = model.ColumnCount
            cells = {}
            for r in range(s["table_row_count"]):
                for c in range(s["table_col_count"]):
                    try:
                        cell = model.getCellByPosition(c, r)
                        ct = _safe(lambda: cell.getString(), "")
                        cd = {"text": ct}
                        fc = _safe(lambda: cell.getPropertyValue("FillColor"))
                        if fc is not None:
                            cd["bg_color"] = _color(fc)
                        fs = _safe(lambda: _enum_name(cell.getPropertyValue("FillStyle")))
                        if fs is not None:
                            cd["bg_fill_style"] = _FILL_STYLE_MAP.get(fs, str(fs))
                        cells[f"{r},{c}"] = cd
                    except Exception:
                        pass
            s["table_cells"] = cells
    except Exception:
        pass
    # per-paragraph formatting inside the shape
    try:
        xText = shape.getText()
        en = xText.createEnumeration()
        while en.hasMoreElements():
            el = en.nextElement()
            if _safe(lambda: el.supportsService("com.sun.star.text.Paragraph"), False):
                portions = []
                try:
                    pen = el.createEnumeration()
                    while pen.hasMoreElements():
                        pp = _portion_props(pen.nextElement())
                        if pp:
                            portions.append(pp)
                except Exception:
                    pass
                s["paragraphs"].append({
                    "text":     _safe(lambda: el.getString(), ""),
                    "fmt":      _para_props(el),
                    "portions": portions,
                })
    except Exception:
        pass
    # shadow properties
    try:
        s["shadow"] = bool(_safe(lambda: shape.Shadow, False))
        if s["shadow"]:
            s["shadow_color"] = _color(_safe(lambda: shape.ShadowColor, 0))
            s["shadow_x_distance"] = _safe(lambda: shape.ShadowXDistance, 0)
            s["shadow_y_distance"] = _safe(lambda: shape.ShadowYDistance, 0)
            s["shadow_transparence"] = _safe(lambda: shape.ShadowTransparence, 0)
    except Exception:
        s["shadow"] = False
    # image properties (GraphicObjectShape)
    try:
        if "GraphicObject" in _safe(lambda: shape.getShapeType(), ""):
            s["image_brightness"] = _safe(lambda: shape.AdjustLuminance, 0)
            s["image_contrast"] = _safe(lambda: shape.AdjustContrast, 0)
            s["graphic_url"] = _safe(lambda: shape.GraphicURL, "")
    except Exception:
        pass
    # GroupShape: recurse into children
    try:
        if "GroupShape" in _safe(lambda: shape.getShapeType(), ""):
            children = []
            for ci in range(shape.getCount()):
                children.append(_shape_state(shape.getByIndex(ci)))
            s["children"] = children
    except Exception:
        pass
    return s


def _slide_hidden(page) -> bool:
    """Check if an Impress slide is hidden/skipped.
    macOS: IsSkipped does not exist — fall back to not Visible.
    """
    try:
        return page.IsSkipped
    except Exception:
        pass
    try:
        return not page.getPropertyValue("Visible")
    except Exception:
        return False


def _find_animation_target(node) -> str:
    try:
        target = node.Target
        if target is not None:
            if hasattr(target, "Name"):
                return target.Name
            if hasattr(target, "Shape") and hasattr(target.Shape, "Name"):
                return target.Shape.Name
    except Exception:
        pass
    try:
        if hasattr(node, "createEnumeration"):
            en = node.createEnumeration()
            while en.hasMoreElements():
                name = _find_animation_target(en.nextElement())
                if name:
                    return name
    except Exception:
        pass
    return ""


def _slide_animations(page) -> list:
    result = []
    try:
        root = page.getAnimationNode()
        if root is None:
            return result
        _walk_anim_tree(root, result)
    except Exception:
        pass
    return result


def _walk_anim_tree(node, result):
    try:
        user_data = node.UserData
        if user_data:
            preset = {}
            for nv in user_data:
                n = nv.Name
                if n == "preset-class":
                    preset["preset_class"] = nv.Value
                elif n == "preset-id":
                    preset["preset_id"] = nv.Value
                elif n == "preset-sub-type":
                    preset["preset_sub_type"] = nv.Value
            if preset.get("preset_class"):
                target_name = _find_animation_target(node)
                begin = _safe(lambda: node.Begin, 0)
                dur = _safe(lambda: node.Duration, 0)
                result.append({
                    "target_shape": target_name,
                    "preset_class": preset.get("preset_class", ""),
                    "preset_id": preset.get("preset_id", ""),
                    "begin_delay": float(begin) if isinstance(begin, (int, float)) else 0.0,
                    "duration": float(dur) if isinstance(dur, (int, float)) else 0.0,
                })
    except Exception:
        pass
    try:
        if hasattr(node, "createEnumeration"):
            en = node.createEnumeration()
            while en.hasMoreElements():
                _walk_anim_tree(en.nextElement(), result)
    except Exception:
        pass


def _impress_state(doc) -> dict:
    state = {}
    slides_data = []
    try:
        xPages = doc.getDrawPages()
        state["slide_count"] = xPages.getCount()
        if xPages.getCount() > 0:
            p0 = xPages.getByIndex(0)
            state["page_width"] = _safe(lambda: p0.Width)
            state["page_height"] = _safe(lambda: p0.Height)
            state["page_orientation"] = (
                "landscape" if _safe(lambda: p0.Width, 0) > _safe(lambda: p0.Height, 0)
                else "portrait"
            )
        for i in range(xPages.getCount()):
            page = xPages.getByIndex(i)
            slide = {
                "index":       i,
                "name":        _safe(lambda: page.Name, ""),
                "layout":      _safe(lambda: page.Layout),
                "hidden":      _slide_hidden(page),
                "master_name": _safe(lambda: page.MasterPage.Name, ""),
                "background_color": _safe(lambda: _color(page.Background.FillColor)),
                "background_fill_style": _safe(lambda: _FILL_STYLE_MAP.get(
                    _enum_name(page.Background.FillStyle), "none")),
                "transition": {
                    "type":     _TRANSITION_MAP.get(
                                    _safe(lambda: page.TransitionType, 0), "none"),
                    "duration": _safe(lambda: page.TransitionDuration),
                    "auto_advance": _safe(lambda: page.Change, 0) > 0,
                    "advance_time": _safe(lambda: page.HighResDuration),
                },
                "shapes": [_shape_state(page.getByIndex(j))
                           for j in range(page.getCount())],
                "animations": _slide_animations(page),
                "notes":  "",
                "footer_visible":    _safe(lambda: page.IsFooterVisible, False),
                "footer_text":       _safe(lambda: page.FooterText, ""),
                "datetime_visible":  _safe(lambda: page.IsDateTimeVisible, False),
                "datetime_fixed":    _safe(lambda: page.IsDateTimeFixed, False),
                "datetime_text":     _safe(lambda: page.DateTimeText, ""),
            }
            # notes page
            try:
                notes_page = page.getNotesPage()
                for j in range(notes_page.getCount()):
                    sh = notes_page.getByIndex(j)
                    if "SubtitleTextShape" in _safe(lambda: sh.getShapeType(), ""):
                        slide["notes"] = _safe(lambda: sh.getString(), "")
                        break
                    t = _safe(lambda: sh.getString(), "")
                    if t:
                        slide["notes"] = (slide["notes"] + "\n" + t).strip()
            except Exception:
                pass
            slides_data.append(slide)
    except Exception:
        pass
    state["slides"] = slides_data

    master_slides = []
    try:
        xMasters = doc.getMasterPages()
        state["master_slide_count"] = xMasters.getCount()
        for i in range(xMasters.getCount()):
            mp = xMasters.getByIndex(i)
            master_slides.append({
                "index": i,
                "name":  _safe(lambda: mp.Name, ""),
                "shapes": [_shape_state(mp.getByIndex(j))
                           for j in range(mp.getCount())],
            })
    except Exception:
        pass
    state["master_slides"] = master_slides

    try:
        ctrl = doc.getCurrentController()
        state["active_slide_index"] = _safe(lambda: ctrl.getCurrentPage().Name)
        state["zoom_level"]         = _safe(lambda: ctrl.getViewSettings().ZoomValue)
        state["view_mode"]          = _safe(lambda: {
            0: "normal", 1: "outline", 2: "notes", 3: "handout",
            4: "slide_sorter",
        }.get(ctrl.getCurrentPage().Name, "normal"))
    except Exception:
        pass

    try:
        pres = doc.getPresentation()
        state["presentation"] = {
            "display":          _safe(lambda: pres.Display),
            "is_full_screen":   _safe(lambda: pres.IsFullScreen, True),
            "is_always_on_top": _safe(lambda: pres.IsAlwaysOnTop, False),
            "is_endless":       _safe(lambda: pres.IsEndless, False),
            "pause":            _safe(lambda: pres.Pause, 0),
            "use_pen":          _safe(lambda: pres.UsePen, False),
        }
    except Exception:
        state["presentation"] = {}

    try:
        ctx = uno.getComponentContext()
        smgr = ctx.ServiceManager
        config_prov = smgr.createInstanceWithContext(
            "com.sun.star.configuration.ConfigurationProvider", ctx)
        pv = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
        pv.Name = "nodepath"
        pv.Value = "/org.openoffice.Office.Impress/Misc/Start"
        access = config_prov.createInstanceWithArguments(
            "com.sun.star.configuration.ConfigurationAccess", (pv,))
        state.setdefault("presentation", {})["presenter_screen_enabled"] = _safe(
            lambda: access.getByName("EnablePresenterScreen"), True)
    except Exception:
        pass

    custom_shows = []
    try:
        customs = doc.getCustomPresentations()
        for show_name in customs.getElementNames():
            show = customs.getByName(show_name)
            slide_names = []
            for si in range(show.getCount()):
                pg = show.getByIndex(si)
                slide_names.append(_safe(lambda: pg.Name, ""))
            custom_shows.append({
                "name": show_name,
                "slide_count": show.getCount(),
                "slide_names": slide_names,
            })
    except Exception:
        pass
    state["custom_presentations"] = custom_shows

    return state


# ── Draw ──────────────────────────────────────────────────────────────────────

def _draw_state(doc) -> dict:
    state = {}
    pages = []
    try:
        xPages = doc.getDrawPages()
        state["page_count"] = xPages.getCount()
        for i in range(xPages.getCount()):
            page = xPages.getByIndex(i)
            pages.append({
                "index":  i,
                "name":   _safe(lambda: page.Name, ""),
                "shapes": [_shape_state(page.getByIndex(j))
                           for j in range(page.getCount())],
            })
    except Exception:
        pass
    state["pages"] = pages
    return state


# ── document properties ───────────────────────────────────────────────────────

def _doc_props(doc) -> dict:
    props = {}
    try:
        dp = doc.getDocumentProperties()
        props["title"]         = _safe(lambda: dp.Title)
        props["subject"]       = _safe(lambda: dp.Subject)
        props["author"]        = _safe(lambda: dp.Author)
        props["description"]   = _safe(lambda: dp.Description)
        props["keywords"]      = _safe(lambda: list(dp.Keywords), [])
        props["modified_by"]   = _safe(lambda: dp.ModifiedBy)
        props["creation_date"] = _safe(lambda: str(dp.CreationDate))
        props["language"]      = _safe(lambda: dp.Language)
    except Exception:
        pass
    return props


# ── main snapshot ─────────────────────────────────────────────────────────────

def _get_state() -> dict:
    ctx     = uno.getComponentContext()
    smgr    = ctx.ServiceManager
    desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)

    active_comp = None
    try:
        frame = desktop.getCurrentFrame()
        if frame and frame.getController():
            active_comp = frame.getController().getModel()
    except Exception:
        pass

    docs_state = []
    try:
        en = desktop.getComponents().createEnumeration()
        while en.hasMoreElements():
            comp = en.nextElement()
            url  = _safe(lambda: comp.getURL())
            # Use object identity (not URL) so duplicate-URL docs are distinguished
            try:
                is_active = bool(active_comp and comp == active_comp)
            except Exception:
                is_active = False
            info = {
                "url":       url,
                "title":     _safe(lambda: comp.getTitle()),
                "modified":  _safe(lambda: comp.isModified()),
                "is_active": is_active,
                "type":      None,
                "doc_props": _doc_props(comp),
            }
            svc = lambda s: _safe(lambda: comp.supportsService(s), False)
            if svc("com.sun.star.text.TextDocument"):
                info["type"]   = "writer"
                info["writer"] = _writer_state(comp)
            elif svc("com.sun.star.sheet.SpreadsheetDocument"):
                info["type"] = "calc"
                info["calc"] = _calc_state(comp)
            elif svc("com.sun.star.presentation.PresentationDocument"):
                info["type"]    = "impress"
                info["impress"] = _impress_state(comp)
            elif svc("com.sun.star.drawing.DrawingDocument"):
                info["type"] = "draw"
                info["draw"] = _draw_state(comp)
            else:
                info["type"] = "other"
            docs_state.append(info)
    except Exception:
        pass

    active_url = _safe(lambda: active_comp.getURL()) if active_comp else None
    return {"documents": docs_state, "doc_count": len(docs_state),
            "active_url": active_url, "server_ok": True,
            "version": _VERSION}


# ── HTTP server ───────────────────────────────────────────────────────────────

def _open_url(file_url: str) -> dict:
    """Open a document in LibreOffice by file:// URL.

    If a document with the same URL is already open, close it first so we
    always get a clean, unmodified copy — avoiding duplicate-URL confusion
    where both docs appear is_active=True.
    """
    try:
        import time
        ctx     = uno.getComponentContext()
        smgr    = ctx.ServiceManager
        desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)

        # Close existing documents with the same URL
        try:
            en = desktop.getComponents().createEnumeration()
            to_close = []
            while en.hasMoreElements():
                comp = en.nextElement()
                if _safe(lambda: comp.getURL()) == file_url:
                    to_close.append(comp)
            for comp in to_close:
                try:
                    comp.setModified(False)
                except Exception:
                    pass
                try:
                    comp.close(True)
                except Exception:
                    pass
            if to_close:
                time.sleep(0.3)
        except Exception:
            pass

        # Remove LibreOffice lock file (.~lock.<name>#) so no "file in use" dialog
        try:
            import os as _os
            from urllib.parse import unquote as _unquote
            local_path = _unquote(file_url.replace("file://", ""))
            lock = _os.path.join(_os.path.dirname(local_path),
                                 ".~lock." + _os.path.basename(local_path) + "#")
            if _os.path.exists(lock):
                _os.remove(lock)
        except Exception:
            pass

        # Suppress dialogs that would block the HTTP thread:
        #   Hidden=True           → load into an invisible frame.  CRITICAL on
        #                           macOS: this server runs on a worker thread
        #                           (ThreadingHTTPServer), and creating a VISIBLE
        #                           document window from a non-main thread
        #                           deadlocks Cocoa (NSWindow must be built on the
        #                           main thread) while holding the UNO SolarMutex,
        #                           hanging every subsequent UNO call.  A hidden
        #                           frame still has a full controller, so model
        #                           edits and .uno: dispatches work unchanged.
        #   MacroExecutionMode=4  → don't ask about macros in the doc
        #   UpdateDocMode=1       → don't ask about refreshing linked content
        def _pv(name, value):
            pv = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
            pv.Name = name
            pv.Value = value
            return pv
        open_props = (
            _pv("Hidden",             True),
            _pv("MacroExecutionMode", 4),
            _pv("UpdateDocMode",      1),
        )
        doc = desktop.loadComponentFromURL(file_url, "_blank", 0, open_props)
        if doc is None:
            return {"ok": False, "error": "loadComponentFromURL returned None"}
        time.sleep(0.5)   # let rendering settle
        return {"ok": True, "url": _safe(lambda: doc.getURL(), file_url)}
    except Exception:
        return {"ok": False, "error": traceback.format_exc()}


class _DesktopProxy:
    """Wraps the real Desktop so getCurrentFrame() falls back to the first
    available document when LibreOffice is running in the background (no
    focused window) — prevents NoneType errors in LLM-generated pass_code."""
    def __init__(self, real):
        self._real = real

    def getCurrentFrame(self):
        frame = _safe(lambda: self._real.getCurrentFrame())
        if frame is not None:
            return frame
        # Fall back: return the frame of the first open document
        try:
            en = self._real.getComponents().createEnumeration()
            while en.hasMoreElements():
                comp = en.nextElement()
                ctrl = _safe(lambda: comp.getCurrentController())
                if ctrl:
                    f = _safe(lambda: ctrl.getFrame())
                    if f:
                        return f
        except Exception:
            pass
        return None

    def __getattr__(self, name):
        return getattr(self._real, name)


def _execute_code(code: str) -> dict:
    """Execute arbitrary Python/UNO code inside LibreOffice's Python runtime.

    Before exec, activates the first available document frame so that
    desktop.getCurrentFrame() works even when LO has no focused window
    (e.g. running from a background terminal). This is the common pattern
    in LLM-generated pass_code.
    Returns {"ok": True} on success or {"ok": False, "error": "..."} on failure.
    """
    try:
        # Activate first available frame so getCurrentFrame() is non-None
        try:
            ctx     = uno.getComponentContext()
            smgr    = ctx.ServiceManager
            desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
            if desktop.getCurrentFrame() is None:
                en = desktop.getComponents().createEnumeration()
                while en.hasMoreElements():
                    comp = en.nextElement()
                    ctrl = _safe(lambda: comp.getCurrentController())
                    if ctrl:
                        frame = _safe(lambda: ctrl.getFrame())
                        if frame:
                            frame.activate()
                            break
        except Exception:
            pass

        exec(code, {"uno": uno, "__name__": "__lo_exec__"})  # noqa: S102
        return {"ok": True}
    except Exception:
        return {"ok": False, "error": traceback.format_exc()}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def do_GET(self):
        if self.path in ("/state", "/state/"):
            try:
                body = json.dumps(_get_state(), default=str).encode("utf-8")
                self._respond(200, "application/json; charset=utf-8", body)
            except Exception:
                err = json.dumps({"error": traceback.format_exc()}).encode()
                self._respond(500, "application/json", err)
        elif self.path in ("/ping", "/ping/"):
            self._respond(200, "text/plain", _VERSION.encode())
        elif self.path in ("/reload", "/reload/"):
            self._respond(200, "text/plain", b"reloading...")
            threading.Thread(target=_do_reload, daemon=True).start()
        elif self.path.startswith("/open"):
            # GET /open?url=file:///path/to/file.ext
            from urllib.parse import urlparse, parse_qs
            qs   = parse_qs(urlparse(self.path).query)
            urls = qs.get("url", [])
            if not urls:
                self._respond(400, "application/json",
                              json.dumps({"ok": False, "error": "missing ?url="}).encode())
                return
            result = _open_url(urls[0])  # parse_qs already decoded once; urls[0] is a proper file:// URI
            self._respond(200, "application/json", json.dumps(result).encode())
        else:
            self.send_response(404); self.end_headers()

    def do_POST(self):
        if self.path in ("/execute", "/execute/"):
            try:
                length = int(self.headers.get("Content-Length", 0))
                body   = self.rfile.read(length)
                req    = json.loads(body.decode("utf-8"))
                code   = req.get("code", "")
                result = _execute_code(code)
                out    = json.dumps(result).encode("utf-8")
                self._respond(200, "application/json; charset=utf-8", out)
            except Exception:
                err = json.dumps({"ok": False, "error": traceback.format_exc()}).encode()
                self._respond(500, "application/json", err)
        else:
            self.send_response(404); self.end_headers()

    def _respond(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _do_reload():
    import sys, importlib, time
    global _httpd, _server_thread
    old = _httpd
    if old:
        old.shutdown()
    _httpd = None
    _server_thread = None
    time.sleep(0.5)
    mod = __name__
    if mod in sys.modules:
        try:
            importlib.reload(sys.modules[mod])
            sys.modules[mod].start_server()
            return
        except Exception:
            pass
    start_server()


def start_server(*args):
    global _server_thread, _httpd
    if _server_thread and _server_thread.is_alive():
        return
    try:
        _httpd = ThreadingHTTPServer(("127.0.0.1", _PORT), _Handler)
    except OSError:
        return
    _server_thread = threading.Thread(target=_httpd.serve_forever, daemon=True)
    _server_thread.start()


def stop_server(*args):
    global _httpd
    if _httpd:
        _httpd.shutdown()
        _httpd = None
