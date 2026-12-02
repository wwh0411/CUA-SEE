# LibreOffice State Catalog

## Runtime / Transport

LibreOffice uses **UNO (Universal Network Objects)** as its scripting API.
On macOS, the UNO Python runtime cannot be exec'd from outside LibreOffice's
app bundle (Hardened Runtime), so we ship a **Python macro** that runs inside
LibreOffice's own Python and exposes state via a lightweight HTTP server on
`localhost:2017`.

On Linux/Docker, `python3-uno` (apt package) can connect directly without
the HTTP layer — see `docker_adapter.py` (TODO).

### Setup (one-time per machine)

```
LibreOfficeAdapter.connect()
  ├─ Copies helper_macro.py → ~/Library/.../LibreOffice/4/user/Scripts/python/
  ├─ Registers onStartApp event in registrymodifications.xcu
  └─ Triggers soffice "vnd.sun.star.script:state_hook_helper.py$start_server..."
```

After first setup, the server **auto-starts on every LibreOffice launch**.

### HTTP endpoints

| Endpoint | Method | Returns |
|---|---|---|
| `/ping` | GET | Version string (e.g. `"3"`) |
| `/state` | GET | Full JSON snapshot of all open documents |
| `/reload` | GET | Hot-reload macro from disk (dev only) |

---

## Snapshot shape

```
CanonicalState.state
├── documents[]        — one entry per open document
│   ├── url            — file:// URI
│   ├── title          — window title
│   ├── modified       — bool (unsaved changes)
│   ├── is_active      — bool (focused window)
│   ├── type           — "writer" | "calc" | "impress" | "draw" | "other"
│   ├── doc_props      — title, author, subject, keywords, language, …
│   └── writer / calc / impress / draw   (type-specific, see below)
├── active             — shortcut to the focused document entry
└── app
    ├── doc_count      — total open documents
    └── active_url     — URL of focused document
```

---

## Common fields (all document types)

### doc_props

| Field | UNO source | Notes |
|---|---|---|
| `title` | `DocumentProperties.Title` | Document title metadata |
| `subject` | `DocumentProperties.Subject` | |
| `author` | `DocumentProperties.Author` | Initial author |
| `description` | `DocumentProperties.Description` | |
| `keywords` | `DocumentProperties.Keywords` | list[str] |
| `modified_by` | `DocumentProperties.ModifiedBy` | Last editor |
| `creation_date` | `DocumentProperties.CreationDate` | str (ISO-like) |
| `language` | `DocumentProperties.Language` | e.g. `"en-US"` |

---

## Writer fields (`doc.writer`)

### Text content

| Field | Type | Notes |
|---|---|---|
| `text` | str | Full plain text of entire document |
| `paragraph_count` | int | Non-table paragraph count |
| `paragraphs[]` | list | Detailed per-paragraph data (see below) |
| `styles_used` | list[str] | Unique paragraph style names, in order of appearance |
| `outline` | list | Heading hierarchy: `[{level, text}]` (outline_level 1-9) |

### paragraphs[]

Each entry:

| Field | Type | Notes |
|---|---|---|
| `text` | str | Plain text of paragraph |
| `is_table` | bool | True = this element is a table (fmt is empty) |
| `table_name` | str | Only when is_table=True |
| `fmt` | dict | Paragraph formatting (see Paragraph fmt below) |
| `portions[]` | list | Per-run character formatting (see Portion fmt below) |

### Paragraph fmt

| Field | UNO property | Type | Notes |
|---|---|---|---|
| `style` | `ParaStyleName` | str | e.g. `"Heading 1"`, `"Default Paragraph Style"` |
| `alignment` | `ParaAdjust` | str | `"left"` / `"right"` / `"center"` / `"justified"` |
| `line_spacing` | `ParaLineSpacing` | dict | `{mode, height}` — see values below |
| `space_above` | `ParaTopMargin` | int | 1/100 mm |
| `space_below` | `ParaBottomMargin` | int | 1/100 mm |
| `left_margin` | `ParaLeftMargin` | int | 1/100 mm |
| `right_margin` | `ParaRightMargin` | int | 1/100 mm |
| `first_indent` | `ParaFirstLineIndent` | int | 1/100 mm |
| `outline_level` | `OutlineLevel` | int | 0=body text, 1-9=heading depth |
| `numbering_level` | `NumberingLevel` | int | -1=not a list item |
| `is_list_item` | `NumberingIsNumber` | bool | |
| `numbering_type` | `NumberingRules` | str/null | `"numbered"` (arabic/roman/letter) or `"bullet"` (char_special/bitmap) or null (none/no list) |
| `keep_together` | `ParaKeepTogether` | bool | Prevent page break inside |
| `page_break_before` | `BreakType` | bool | Manual page break before paragraph |
| `tab_stops` | `ParaTabStops` | list | `[{pos, align}]` |
| `font_name` | `CharFontName` | str | Default font for paragraph |
| `font_size` | `CharHeight` | float | Points |
| `bold` | `CharWeight > 110` | bool | |
| `italic` | `CharPosture != 0` | bool | |
| `underline` | `CharUnderline != 0` | bool | |
| `underline_style` | `CharUnderline` | int | 0=none, 1=single, 2=double, 3=dotted, … (FontUnderline enum) |
| `underline_color` | `CharUnderlineColor` | str/null | `"#rrggbb"` |
| `strikethrough` | `CharStrikeout != 0` | bool | |
| `color` | `CharColor` | str/null | `"#rrggbb"` or null if automatic |
| `bg_color` | `CharHighlight` / `CharBackColor` | str/null | Highlight / background color |
| `superscript` | `CharEscapement > 0` | bool | |
| `subscript` | `CharEscapement < 0` | bool | |
| `language` | `CharLocale.Language` | str | e.g. `"en"` |
| `kerning` | `CharKerning` | int | 1/100 pt |

#### line_spacing values

| `mode` string | Meaning | `height` unit |
|---|---|---|
| `"proportional"` | Standard spacing (single/1.5/double etc.) | % of normal line height — **100=single, 150=1.5×, 200=double** |
| `"minimum"` | At least N but can be taller | 1/100 mm |
| `"leading"` | Leading (gap between lines) | 1/100 mm |
| `"fixed"` | Exactly N, regardless of font size | 1/100 mm |

**Double spacing example**: `{"mode": "proportional", "height": 200}`
**Single spacing example**: `{"mode": "proportional", "height": 100}`

When checking line spacing, always use `mode == "proportional"` with a height threshold, not `mode == "FIX"`.

#### Paragraph text matching — IMPORTANT

`paragraphs[i].text` comes from UNO `getString()`, which **includes footnote anchor characters** (footnote reference numbers) appended to the text. For example, a paragraph ending with a footnote will have `"...sentence text.1"` or `"...sentence text.²"`.

**Never use exact `==` to match paragraph text.** Always use `startswith()`:
```python
# WRONG — breaks when the paragraph has footnote anchors
if para["text"] == "This is the target paragraph.":

# CORRECT
if para["text"].startswith("This is the target paragraph."):
```

### Portion fmt (portions[])

Same character fields as above, plus:

| Field | Notes |
|---|---|
| `text` | The actual text of this run |
| `char_style` | `CharStyleName` — character style applied (e.g. `"Emphasis"`, `"Strong Emphasis"`, `""` for none) |
| `hyperlink_url` | `HyperLinkURL` — hyperlink destination URL (e.g. `"#Santidad"` for bookmark link, `""` for none) |
| `hyperlink_name` | `HyperLinkName` — hyperlink name attribute (`""` for none) |

Portions represent **mixed formatting within one paragraph** — e.g. one word
bold, one word red. If the whole paragraph has uniform formatting, there is
typically one portion.

### Tables

| Field | Notes |
|---|---|
| `table_count` | Number of tables |
| `tables[].name` | Table name |
| `tables[].row_count` | |
| `tables[].col_count` | |
| `tables[].cells["r,c"]` | `{text, fmt}` — fmt is the first paragraph's fmt in that cell |

### Comments (annotations)

| Field | Notes |
|---|---|
| `comment_count` | |
| `comments[].author` | |
| `comments[].content` | Comment text |
| `comments[].date` | ISO-like datetime string |
| `comments[].resolved` | bool |

### Tracked changes (redlines)

| Field | Notes |
|---|---|
| `tracked_change_count` | |
| `tracked_changes[].author` | |
| `tracked_changes[].type` | `"Insert"` / `"Delete"` / `"Format"` |
| `tracked_changes[].comment` | |
| `tracked_changes[].date` | |

### Bookmarks

| Field | Notes |
|---|---|
| `bookmark_count` | Number of bookmarks in the document |
| `bookmarks[].name` | Bookmark name string |
| `bookmarks[].text` | Text content at bookmark position |

### Footnotes & endnotes

| Field | Notes |
|---|---|
| `footnote_count` | Total footnotes + endnotes |
| `footnotes[].type` | `"footnote"` / `"endnote"` |
| `footnotes[].anchor` | Text at anchor point |
| `footnotes[].content` | Footnote body text |

### Page layout

| Field | UNO source | Notes |
|---|---|---|
| `page_style.width` | `PageStyles["Default Page Style"].Width` | 1/100 mm |
| `page_style.height` | same | 1/100 mm |
| `page_style.margin_top` | `TopMargin` | 1/100 mm |
| `page_style.margin_bottom` | `BottomMargin` | |
| `page_style.margin_left` | `LeftMargin` | |
| `page_style.margin_right` | `RightMargin` | |
| `page_style.orientation` | derived | `"portrait"` / `"landscape"` |
| `page_style.header_enabled` | `HeaderIsOn` | bool |
| `page_style.footer_enabled` | `FooterIsOn` | bool |
| `page_style.column_count` | `TextColumns.getColumnCount()` | Number of text columns (1=single, 2=two-column, etc.) |
| `page_style.header_text` | `HeaderText.getString()` | Plain text of default header |
| `page_style.header_paragraphs[]` | `HeaderText` enumerated | Same structure as `paragraphs[]` — includes `text`, `fmt` (font_name, font_size, bold, etc.), `portions[]` |
| `page_style.footer_text` | `FooterText.getString()` | Plain text of default footer |
| `page_style.footer_paragraphs[]` | `FooterText` enumerated | Same structure as `paragraphs[]` |

### Document statistics

| Field | Notes |
|---|---|
| `doc_stats.word_count` | |
| `doc_stats.char_count` | |
| `doc_stats.para_count` | |
| `doc_stats.page_count` | |

### Images (text graphic objects)

| Field | UNO source | Notes |
|---|---|---|
| `image_count` | `getTextGraphicObjects().getCount()` | Number of embedded images |
| `images[].name` | `Name` | Internal object name |
| `images[].width` | `Width` | 1/100 mm |
| `images[].height` | `Height` | 1/100 mm |
| `images[].graphic_url` | `GraphicURL` | Source URL or internal reference |
| `images[].anchor_type` | `AnchorType` | UNO enum: `"AT_PARAGRAPH"`, `"AS_CHARACTER"`, `"AT_PAGE"`, etc. |
| `images[].size_protected` | `SizeProtect` | bool — size is locked |

**Unit conversion for image size**: 3 inches = 7620 (1/100 mm). Use ±50 tolerance for verifiers.

### Cursor / selection / view

| Field | Notes |
|---|---|
| `selected_text` | Currently selected text |
| `cursor_fmt` | Paragraph fmt dict at cursor position |
| `cursor_page` | Page number where cursor is (1-based) |
| `zoom_level` | View zoom % |

---

## Calc fields (`doc.calc`)

### Sheet overview

| Field | Notes |
|---|---|
| `sheet_count` | |
| `sheet_names` | list[str] |
| `active_sheet` | Name of currently displayed sheet |
| `named_ranges[]` | `[{name, content}]` — named ranges/formulas |
| `cursor_cell` | `{row, col, sheet}` — 0-based |
| `cursor_cell_fmt` | Cell fmt dict at cursor position |
| `zoom_level` | View zoom % |

### sheets[]

| Field | Notes |
|---|---|
| `name` | Sheet tab name |
| `hidden` | bool — sheet is hidden |
| `tab_color` | `"#rrggbb"` or null |
| `used_range` | `{start_row, start_col, end_row, end_col, rows, cols}` |
| `cells["r,c"]` | `{value, display, fmt}` — only non-empty cells, up to 500 |
| `col_widths{col_idx}` | Column widths (1/100 mm) for used columns |
| `row_heights{row_idx}` | Row heights (1/100 mm) for used rows |
| `freeze_row` | Row index of freeze split (0 = no freeze) |
| `freeze_col` | Column index of freeze split |
| `merged_cells[]` | `"startR,startC:endR,endC"` strings |
| `charts[]` | Embedded charts on the sheet (see Charts below) |

### Charts (`sheets[].charts[]`)

| Field | Notes |
|---|---|
| `name` | Internal chart object name |
| `has_title` | bool — chart has a main title |
| `title` | Main title text (only when has_title=True) |
| `has_legend` | bool — chart has a legend |
| `diagram_type` | UNO diagram type string e.g. `"com.sun.star.chart.BarDiagram"` |
| `chart_area_bg_color` | `"#rrggbb"` — chart area (wall) background fill color |
| `legend_position` | `"left"` / `"top"` / `"right"` / `"bottom"` — legend alignment (only when has_legend=True) |

Common `diagram_type` values:
- `com.sun.star.chart.BarDiagram` — bar/column chart (Vertical=True → column, False → bar)
- `com.sun.star.chart.LineDiagram` — line chart
- `com.sun.star.chart.AreaDiagram` — area chart
- `com.sun.star.chart.CircleDiagram` — pie chart
- `com.sun.star.chart.XYDiagram` — scatter/XY chart

### Sparklines (`sheets[].sparkline_groups[]`) — LO 7.6+

| Field | Notes |
|---|---|
| `sparkline_groups[]` | Sparkline groups on the sheet |
| `sparkline_groups[].type` | `"line"` / `"column"` / `"stacked"` |
| `sparkline_groups[].sparkline_count` | Number of sparklines in the group |
| `sparkline_groups[].sparklines[].row` | Cell row where sparkline renders (0-based) |
| `sparkline_groups[].sparklines[].col` | Cell column where sparkline renders (0-based) |
| `sparkline_groups[].sparklines[].data_range` | `{start_row, start_col, end_row, end_col}` — input data range |

### Conditional formatting (`sheets[].conditional_formats[]`)

| Field | Notes |
|---|---|
| `conditional_formats[]` | List of unique conditional format rules found on the sheet |
| `conditional_formats[].operator` | Condition operator: `"greater"`, `"less"`, `"equal"`, `"between"`, `"formula"`, etc. |
| `conditional_formats[].formula1` | First operand/threshold (e.g. `"1000"`) |
| `conditional_formats[].formula2` | Second operand (for `between` etc.), empty if unused |
| `conditional_formats[].style_name` | Cell style name applied when condition is true |
| `conditional_formats[].style_bg_color` | `"#rrggbb"` — resolved background color from the style, or null |

Sampled from cells in the used area (corners + middle). Deduped by (operator, formula1, formula2, style_name).

### Page style (per-sheet print scaling)

| Field | UNO source | Notes |
|---|---|---|
| `page_style.name` | `Sheet.PageStyle` | Page style name (e.g. `"Default"`) |
| `page_style.page_scale` | `PageScale` | Scale percentage (0=auto, 10-400) |
| `page_style.scale_to_pages` | `ScaleToPages` | Fit to N total pages (0=disabled, 1=fit-to-one-page) |
| `page_style.scale_to_pages_x` | `ScaleToPagesX` | Fit to N pages wide (0=disabled) |
| `page_style.scale_to_pages_y` | `ScaleToPagesY` | Fit to N pages tall (0=disabled) |

**Fit-to-one-page detection**: `scale_to_pages == 1` OR (`scale_to_pages_x == 1` AND `scale_to_pages_y == 1`)

### Cell annotations (`sheets[].annotations[]`)

| Field | Notes |
|---|---|
| `annotations[]` | Cell annotations (notes) on the sheet |
| `annotations[].row` | 0-based row index |
| `annotations[].col` | 0-based column index |
| `annotations[].text` | Annotation text content |

Only non-empty annotations are included. Retrieved via `sheet.getAnnotations()` (XSheetAnnotations).

### Cell fmt (`cells["r,c"].fmt`)

| Field | Notes |
|---|---|
| `font_name` | |
| `font_size` | Points |
| `bold` | |
| `italic` | |
| `underline` | |
| `color` | Text color `"#rrggbb"` |
| `bg_color` | Cell background `"#rrggbb"` |
| `alignment` | `"left"` / `"right"` / `"center"` / `"justified"` |
| `vertical_align` | `"top"` / `"center"` / `"bottom"` |
| `wrap_text` | bool |
| `formula` | Formula string (e.g. `"=SUM(A1:A10)"`) or null |
| `cell_type` | `"empty"` / `"numeric"` / `"string"` / `"formula"` / `"boolean"` |
| `border_top/bottom/left/right` | bool — has visible border on that side |
| `number_format` | UNO format index (int); use NumberFormats service to decode |

---

## Impress fields (`doc.impress`)

### Overview

| Field | Notes |
|---|---|
| `slide_count` | |
| `page_width` | Slide page width in 1/100 mm (all slides share same size) |
| `page_height` | Slide page height in 1/100 mm |
| `page_orientation` | `"portrait"` / `"landscape"` — derived from width vs height |
| `active_slide_index` | Name of current slide (LO uses name, not index) |
| `zoom_level` | |
| `view_mode` | `"normal"` / `"outline"` / `"notes"` / `"slide_sorter"` |

### slides[]

| Field | Notes |
|---|---|
| `index` | 0-based |
| `name` | Slide name (internal) |
| `layout` | Layout index (0-20+; see LO docs for mapping) |
| `hidden` | bool — slide is skipped in presentation |
| `master_name` | Name of master slide template |
| `background_color` | `"#rrggbb"` or null — slide background fill color (only when fill style is solid) |
| `background_fill_style` | `"none"` / `"solid"` / `"gradient"` / `"bitmap"` / `"hatch"` |
| `notes` | Plain text of notes page |
| `transition.type` | Transition name e.g. `"fade_smoothly"`, `"none"` |
| `transition.duration` | Seconds |
| `transition.auto_advance` | bool |
| `transition.advance_time` | Auto-advance delay (seconds) |
| `footer_visible` | bool — slide footer is visible |
| `footer_text` | Footer text string |
| `datetime_visible` | bool — date/time placeholder is visible |
| `datetime_fixed` | bool — True = fixed date text, False = auto-updating |
| `datetime_text` | Fixed date/time text string (only meaningful when datetime_fixed=True) |
| `shapes[]` | All shapes on slide (see Shape below) |
| `animations[]` | Per-shape custom animation effects on this slide (see Animations below) |

### Slide animations (`slides[].animations[]`)

| Field | Notes |
|---|---|
| `target_shape` | Name of the shape this animation targets |
| `preset_class` | `"entrance"` / `"exit"` / `"emphasis"` / `"motion-path"` |
| `preset_id` | UNO preset identifier e.g. `"ooo-entrance-fade-in"`, `"ooo-entrance-appear"` |
| `begin_delay` | Delay before animation starts (seconds, float) |
| `duration` | Animation duration (seconds, float) |

Common `preset_id` values for entrance effects:
- `ooo-entrance-fade-in` — Fade
- `ooo-entrance-appear` — Appear
- `ooo-entrance-fly-in` — Fly In
- `ooo-entrance-wipe` — Wipe
- `ooo-entrance-dissolve-in` — Dissolve

Extracted from `page.getAnimationNode()` tree via `XAnimationNode.UserData` preset
metadata. Empty list when no custom animations are set on the slide.

### Master slides (`master_slides[]`)

| Field | Notes |
|---|---|
| `master_slide_count` | Number of master slides |
| `master_slides[].index` | 0-based |
| `master_slides[].name` | Master page name (e.g. `"Default"`) |
| `master_slides[].shapes[]` | All shapes on master slide (same Shape structure as regular slides) |

Master slide shapes use the same format as regular slide shapes — includes
`type`, `name`, `text`, `position`, `size`, `fmt` (font_name, font_size, bold,
color, etc.), and `paragraphs[]` with per-portion formatting.

### Presentation settings (`presentation`)

| Field | UNO source | Notes |
|---|---|---|
| `display` | `Presentation.Display` | Display number for slideshow (0=default, 1=display 1, 2=display 2, …) |
| `is_full_screen` | `Presentation.IsFullScreen` | bool — full screen mode |
| `is_always_on_top` | `Presentation.IsAlwaysOnTop` | bool |
| `is_endless` | `Presentation.IsEndless` | bool — loop presentation |
| `pause` | `Presentation.Pause` | Seconds to pause between loops |
| `use_pen` | `Presentation.UsePen` | bool — pen annotation mode |
| `presenter_screen_enabled` | Config: `.../Misc/Start/EnablePresenterScreen` | bool — Presenter Console on/off (default True, global LO setting) |

### Custom presentations (`custom_presentations[]`)

| Field | UNO source | Notes |
|---|---|---|
| `name` | `getCustomPresentations().getElementNames()` | Custom show name string |
| `slide_count` | `show.getCount()` | Number of slides in the custom show |
| `slide_names` | `show.getByIndex(i).Name` | Ordered list of slide names included in the show |

Custom presentations are named subsets of slides defined via Slide Show > Custom Slide Shows.
Empty list when no custom shows are defined.

### Shape

| Field | Notes |
|---|---|
| `type` | UNO shape type string e.g. `"com.sun.star.presentation.TitleTextShape"` |
| `name` | Shape name |
| `text` | Plain text content |
| `position.x / .y` | Position in 1/100 mm |
| `size.width / .height` | 1/100 mm |
| `fmt` | Character properties at shape level (font, size, bold, color, …) |
| `paragraphs[]` | Per-paragraph fmt + portions inside the shape |
| `table_row_count` | Number of rows (only for table shapes) |
| `table_col_count` | Number of columns (only for table shapes) |
| `table_cells["r,c"]` | `{text, bg_color, bg_fill_style}` — cell data keyed by "row,col" (only for table shapes). `bg_color`: `"#rrggbb"` or null. `bg_fill_style`: `"none"`/`"solid"`/`"gradient"`/`"bitmap"`/`"hatch"` |
| `shadow` | bool — shape has drop shadow enabled |
| `shadow_color` | `"#rrggbb"` — shadow color (only when shadow=True) |
| `shadow_x_distance` | Shadow horizontal offset in 1/100 mm (only when shadow=True) |
| `shadow_y_distance` | Shadow vertical offset in 1/100 mm (only when shadow=True) |
| `shadow_transparence` | Shadow transparency percentage 0-100 (only when shadow=True) |
| `image_brightness` | `AdjustLuminance` int (-100 to +100, default 0). Only for GraphicObjectShape |
| `image_contrast` | `AdjustContrast` int (-100 to +100, default 0). Only for GraphicObjectShape |
| `graphic_url` | `GraphicURL` — internal or external graphic reference. Only for GraphicObjectShape |
| `children[]` | List of child shapes (same Shape structure, recursive). Only for GroupShape (`com.sun.star.drawing.GroupShape`). Each child has `type`, `name`, `text`, `position`, `size`, `fmt`, `paragraphs[]`, etc. |

---

## Draw fields (`doc.draw`)

| Field | Notes |
|---|---|
| `page_count` | Number of draw pages |
| `pages[].index` | |
| `pages[].name` | |
| `pages[].shapes[]` | Same shape structure as Impress |

---

## Common task → field mapping

| Task | Key fields |
|---|---|
| Type / edit text | `writer.text`, `writer.paragraphs[].text` |
| Change font | `writer.paragraphs[].fmt.font_name` or `portions[].font_name` |
| Change font size | `fmt.font_size` (points) |
| Bold / italic / underline | `fmt.bold`, `fmt.italic`, `fmt.underline` |
| Text color | `fmt.color` |
| Highlight color | `fmt.bg_color` |
| Change paragraph style | `fmt.style` |
| Change alignment | `fmt.alignment` |
| Change line spacing | `fmt.line_spacing` |
| Set page margins | `page_style.margin_*` |
| Set column layout | `page_style.column_count` |
| Add header / footer | `page_style.header_text`, `page_style.footer_text` |
| Format header text | `page_style.header_paragraphs[].fmt.*` (font_name, font_size, bold, etc.) |
| Insert table | `table_count`, `tables[]` |
| Edit table cell | `tables[].cells["r,c"].text` |
| Add comment | `comment_count`, `comments[]` |
| Accept / reject change | `tracked_change_count` |
| Insert footnote | `footnote_count`, `footnotes[]` |
| Insert image | `image_count`, `images[]` |
| Resize image | `images[].width`, `images[].height` |
| Enter cell value | `calc.sheets[].cells["r,c"].value` |
| Enter formula | `calc.sheets[].cells["r,c"].fmt.formula` |
| Format cell (color/bold) | `calc.sheets[].cells["r,c"].fmt.*` |
| Rename sheet | `calc.sheet_names` |
| Hide / show sheet | `calc.sheets[].hidden` |
| Change column width | `calc.sheets[].col_widths` |
| Change row height | `calc.sheets[].row_heights` |
| Merge cells | `calc.sheets[].merged_cells` |
| Freeze rows/cols | `calc.sheets[].freeze_row/col` |
| Insert sparklines | `calc.sheets[].sparkline_groups[]` |
| Apply conditional formatting | `calc.sheets[].conditional_formats[]` |
| Add named range | `calc.named_ranges` |
| Change slide orientation | `impress.page_orientation`, `impress.page_width`, `impress.page_height` |
| Navigate slide | `impress.active_slide_index` |
| Edit slide text | `impress.slides[].shapes[].text` |
| Add / delete slide | `impress.slide_count` |
| Hide slide | `impress.slides[].hidden` |
| Set slide transition | `impress.slides[].transition.*` |
| Add slide notes | `impress.slides[].notes` |
| Change slide layout | `impress.slides[].layout` |
| Set slide background color | `impress.slides[].background_color`, `impress.slides[].background_fill_style` |
| Change master template | `impress.slides[].master_name` |
| Set slide footer | `impress.slides[].footer_visible/text` |
| Set slide date/time | `impress.slides[].datetime_visible/fixed/text` |
| Set slideshow display | `impress.presentation.display` |
| Toggle slideshow fullscreen | `impress.presentation.is_full_screen` |
| Set endless loop presentation | `impress.presentation.is_endless` |
| Create custom slide show | `impress.custom_presentations[].name/slide_count/slide_names` |

---

## What is NOT captured

| Missing | Reason / workaround |
|---|---|
| Clipboard content | UNO has no clipboard read API |
| Undo history entries | UNO exposes only depth, not history items |
| Macro list / IDE state | Not part of document model |
| Chart internal data series | Chart title/type/legend captured; internal data points not enumerated |
| Spelling error positions | Accessible but expensive; not included |
| Find & Replace dialog state | UI-only, no UNO exposure |
| Custom toolbar / menu state | UI config, not document state |
| AutoCorrect replacements made | No event log in UNO |
| Print settings (per-job) | PrinterSettings service exists but not included |
| Individual undo steps | Only `isModified()` boolean is available |

---

## How to extend

- **Add a Writer field**: edit `_writer_state()` in `helper_macro.py`
- **Add character/para format**: edit `_char_props()` / `_para_props()`
- **Add Calc sheet property**: edit `_calc_sheet_state()`
- **Add Impress slide property**: edit `_impress_state()` / `_shape_state()`
- After editing, copy to LO user scripts dir and hit `GET /reload`

## Unit conversion reference

| LO unit | Real unit | Conversion |
|---|---|---|
| `1/100 mm` | mm | ÷ 100 |
| `1/100 mm` | cm | ÷ 1000 |
| `1/100 mm` | inches | ÷ 2540 |
| Points (font) | pt | direct |
