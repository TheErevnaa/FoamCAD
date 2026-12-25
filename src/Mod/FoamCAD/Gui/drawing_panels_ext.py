# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-1/2/3/4/5: the option panels of the Drawing tab's extended tools (Make Drawing, broken / auxiliary / crop
views, callouts, series, auto-dimension, model-dimension import, annotations, hatch, SVG / print / DWG, resolve,
delete, refresh, rename).

One table drives every panel: ``PANELS[key]`` lists the fields (what the user sees) and ``ROWS`` says how each
field becomes a facade parameter. ``build_params`` is pure (no Qt), so the unit tests run it; ``open_panel`` shows
the stock options dock and runs the operation through ``commands.invoke`` (Done is one undo step, Esc changes
nothing). The tolerance entry of ``DRAWING.DIMENSION`` (tol_plus / tol_minus) is built here too.
"""

from __future__ import annotations

try:  # the shared "then=" helper (PLAN-019 P3)
    from .family_async import call
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]

from foamcad.drawing import model as M
from foamcad.drawing import model_ext as X
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

OPS = {
    "make": "DRAWING.MAKE", "broken": "DRAWING.VIEW.BROKEN", "auxiliary": "DRAWING.VIEW.AUXILIARY",
    "crop": "DRAWING.VIEW.CROP", "rename": "DRAWING.SHEET.RENAME", "delete": "DRAWING.DELETE",
    "refresh": "DRAWING.REFRESH", "resolve": "DRAWING.DIMENSION.RESOLVE", "callout": "DRAWING.DIMENSION.CALLOUT",
    "series": "DRAWING.DIMENSION.SERIES", "auto": "DRAWING.DIMENSION.AUTO", "import": "DRAWING.DIMENSION.IMPORT",
    "annotate": "DRAWING.ANNOTATE", "hatch": "DRAWING.HATCH", "svg": "DRAWING.EXPORT.SVG", "print": "DRAWING.PRINT",
    "dwg": "DRAWING.EXPORT.DWG",
}
NO_SCALE = "auto"
PRINT_PAPERS = ("sheet", "A4", "A3", "A2", "A1", "A0", "Letter", "Tabloid")
PRINT_SCALES = ("fit", "1:1", "1:2", "1:5", "2:1", "50%")
SIDES = ("+", "-")
NO_PICK = "(none)"

# ------------------------------------------------------------------ pure: field -> facade parameter

#: (facade parameter, panel field, converter, required)
#: s text (omitted when empty), n number, i int, b bool, len length (Quantity mm), len? a length omitted when 0 (its
#: label says what 0 stands for), len0 a length whose 0 is sent (BUG-4795), i0 the same for an int,
#: ang an angle (Quantity deg), list comma-separated names, pick a choice where NO_PICK means absent.
ROWS = {  # i18n-ok: facade parameter / form field codes
    "make": (("source", "source", "list", True), ("template", "template", "s", False),
             ("projection", "projection", "proj", False), ("name", "name", "s", False), ("iso", "iso", "b", False),
             ("hidden_lines", "hidden_lines", "b", False), ("scale", "scale", "scale", False)),
    "broken": (("base", "base", "s", True), ("axis", "axis", "s", False), ("start", "start", "len", True),
               ("end", "end", "len", True), ("gap", "gap", "len0", False), ("hide_base", "hide_base", "b", False),
               ("name", "name", "s", False)),
    "auxiliary": (("base", "base", "s", True), ("edge", "edge", "s", True), ("side", "side", "s", False),
                  ("gap", "gap", "len0", False), ("name", "name", "s", False)),
    "crop": (("views", "views", "list", True), ("width", "width", "len", True), ("height", "height", "len", True),
             ("x", "x", "len?", False), ("y", "y", "len?", False), ("frame", "frame", "b", False),
             ("name", "name", "s", False)),
    "rename": (("sheet", "sheet", "s", True), ("label", "label", "s", True)),
    "delete": (("objects", "objects", "list", True),),
    "refresh": (("sheet", "sheet", "pick", False),),
    "resolve": (("dimension", "dimension", "s", True), ("edge", "edge", "s", True),
                ("reference", "reference", "i0", False)),
    "callout": (("view", "view", "s", True), ("edge", "edge", "s", True), ("kind", "kind", "s", False),
                ("through", "through", "b", False), ("count", "count", "i?", False), ("depth", "depth", "len?", False),
                ("size", "size", "len?", False), ("size2", "size2", "len?", False), ("pitch", "pitch", "len?", False),
                ("x", "x", "len?", False), ("y", "y", "len?", False), ("name", "name", "s", False)),
    "series": (("view", "view", "s", True), ("points", "points", "list", True), ("mode", "mode", "s", False),
               ("axis", "axis", "s", False), ("side", "side", "s", False), ("spacing", "spacing", "len?", False),
               ("name", "name", "s", False)),
    "auto": (("view", "view", "s", True), ("overall", "overall", "b", False), ("holes", "holes", "b", False),
             ("max_holes", "max_holes", "i?", False), ("name", "name", "s", False)),
    "import": (("view", "view", "s", True), ("source", "source", "pick", False), ("name", "name", "s", False)),
    "annotate": (("kind", "kind", "s", True), ("view", "view", "pick", False), ("sheet", "sheet", "pick", False),
                 ("text", "text", "s", False), ("font", "font", "pick", False),
                 ("text_height", "text_height", "len?", False),
                 ("edge", "edge", "s", False), ("edge2", "edge2", "s", False),
                 ("x", "x", "len?", False), ("y", "y", "len?", False), ("process", "process", "s", False),
                 ("weld_type", "weld_type", "s", False), ("side", "side", "s", False),
                 ("all_around", "all_around", "b?", False), ("field", "field", "b?", False),
                 ("size", "size", "s", False), ("characteristic", "characteristic", "s", False),
                 ("tolerance", "tolerance", "s", False), ("datums", "datums", "list", False),
                 ("letter", "letter", "s", False), ("rev", "rev", "s", False), ("date", "date", "s", False),
                 ("by", "by", "s", False), ("extension", "extension", "len?", False), ("name", "name", "s", False)),
    "hatch": (("action", "action", "s", False), ("view", "view", "pick", False), ("face", "face", "s", False),
              ("hatch", "hatch", "pick", False), ("pattern", "pattern", "s", False), ("scale", "scale", "n?", False),
              ("rotation", "rotation", "ang", False), ("name", "name", "s", False)),
    "svg": (("sheet", "sheet", "s", True), ("path", "path", "path.svg", True), ("overwrite", "overwrite", "b", False)),
    "print": (("sheet", "sheet", "s", True), ("path", "path", "path.pdf", True), ("paper", "paper", "s", False),
              ("scale", "scale", "s", False), ("margin", "margin", "len0", False), ("overwrite", "overwrite", "b", False),
              ("send_to_printer", "send_to_printer", "b", False)),
    "dwg": (("sheet", "sheet", "s", True), ("path", "path", "path.dwg", True), ("converter", "converter", "s", False),
            ("overwrite", "overwrite", "b", False)),
}

#: What each annotation kind needs from the form (the facade refuses the rest with advice; this fails sooner).
ANNOTATION_NEEDS = {  # i18n-ok: form field codes
    "note": ("text",), "surface_finish": ("text",), "weld": ("edge",), "centre_mark": ("edge", "view"),
    "centre_line": ("edge", "edge2", "view"), "cosmetic_thread": ("edge", "view"), "revision": ("text",),
    "gdt_frame": ("characteristic", "tolerance"), "datum": ("letter",),
}
ANNOTATION_PROMPT = {
    "text": "type the text", "edge": "click a model edge in the view", "edge2": "click the second edge in the view",
    "view": "choose the view", "characteristic": "choose the characteristic", "tolerance": "type the tolerance",
    "letter": "type the datum letter",
}


def _quantity(value, unit):
    from foamcad.cad.units import Quantity  # noqa: PLC0415

    return value if isinstance(value, Quantity) else Quantity(float(value), unit)


def _number(value):
    return getattr(value, "value", value)


def _convert(kind, value, field):
    if kind == "s" or kind.startswith("path"):
        text = str(value or "").strip()
        if kind.startswith("path") and text and not text.lower().endswith(kind[4:]):
            text += kind[4:]
        return text or None
    if kind == "list":
        if isinstance(value, (tuple, list)):  # A5-22: a multi-pick field's references
            value = ",".join(str(v) for v in value)
        parts = [p.strip() for p in str(value or "").replace(";", ",").replace("\n", ",").split(",")]
        parts = [p for p in parts if p and p != NO_PICK]
        return parts or None
    if kind == "pick":
        text = str(value or "").strip()
        return None if text in ("", NO_PICK) else text
    if kind == "proj":  # A5-29: "by template" leaves the projection to the template
        text = str(value or "").strip()
        return None if text in ("", M.BY_TEMPLATE) else text
    if kind == "scale":
        text = str(value or NO_SCALE)
        if text == NO_SCALE:
            return None
        left, _, right = text.partition(":")
        return float(left) / float(right)
    if kind == "b":
        return bool(value)
    if kind == "b?":
        return True if value else None
    if kind == "n":
        return float(value)
    if kind == "n?":
        return float(value) if value not in (None, "", 0, 0.0) else None
    if kind in ("i", "i?"):
        number = int(value or 0)
        return number if (kind == "i" or number) else None
    if kind == "i0":
        return None if value is None else int(value)
    if kind == "len":
        return _quantity(value, "mm")
    if kind == "len0":
        return None if value is None else _quantity(value, "mm")
    if kind == "len?":
        if value is None or not _number(value) > 0:
            return None
        return _quantity(value, "mm")
    if kind == "ang":
        return None if value is None else _quantity(value, "deg")
    raise ValueError(tr("unknown converter %s for %s") % (kind, field))  # i18n-ok: codes


def build_params(key, values, sources=()):
    """Facade parameters of panel ``key`` from the form ``values``; raises ValueError (shown to the user) when the
    form cannot be turned into a request."""
    values = dict(values)
    if key == "make":
        # BUG-3393: the panel's Draw pick box when it holds anything, else the selection (or every solid)
        picked = values.get("source")
        picked = [str(p).strip().partition(".")[0] for p in ((picked,) if isinstance(picked, str) else picked or ())]
        values["source"] = ",".join([p for p in picked if p] or list(sources))
    params = {}
    for param, field, kind, required in ROWS[key]:
        got = _convert(kind, values.get(field), field)
        if got is None:
            if required:
                raise ValueError(_missing(key, field))
            continue
        params[param] = got
    if key == "annotate":
        for need in ANNOTATION_NEEDS.get(params["kind"], ()):
            if need not in params:
                raise ValueError(tr("%s needs a value: %s") % (need, tr(ANNOTATION_PROMPT[need])))
    if key == "hatch" and params.get("action", "add") == "add" and "view" not in params:
        raise ValueError(tr("choose the view to hatch"))
    if key == "hatch" and params.get("action") in ("edit", "remove") and "hatch" not in params:
        raise ValueError(tr("choose the hatch to %s") % tr(params["action"]))
    if key == "series" and len(params["points"]) < 2:
        raise ValueError(tr("pick at least two vertices (Object.VertexN)"))
    if key == "crop" and ("x" in params) != ("y" in params):
        raise ValueError(tr("give both the window x and y, or neither"))
    if key in ("callout", "annotate") and ("x" in params) != ("y" in params):
        raise ValueError(tr("give both X and Y on the sheet, or neither (0 = placed beside)"))
    return params


#: BUG-2459: what a missing form field asks for, by field code.
_MISSING_HINTS = {
    "source": "select the solids to draw (or have a solid in the document)",
    "base": "create a drawing view first", "view": "create a drawing view first",
    "edge": "click a model edge in the view", "points": "click the vertices in the view",
    "sheet": "create a drawing sheet first", "path": "choose an output file", "label": "type the new label",
    "objects": "select or type the drawing objects to delete", "dimension": "there is no dimension under review",
    "views": "choose the views to show", "start": "give where the removed span starts",
    "end": "give where the removed span ends", "width": "give the window width", "height": "give the window height",
    "kind": "choose the kind",
}


def _missing(key, field):
    return tr(_MISSING_HINTS[field]) if field in _MISSING_HINTS else tr("%s is needed") % field


def dimension_tolerance(values):
    """``tol_plus`` / ``tol_minus`` of the Drawing Dimension panel: positive lengths, absent when both are 0."""
    plus, minus = values.get("tol_plus"), values.get("tol_minus")
    out = {}
    for key, value in (("tol_plus", plus), ("tol_minus", minus)):
        if value is not None and _number(value) < 0:
            raise ValueError(tr("%s is a positive length; the sign is applied for you") % key)
    if (plus is not None and _number(plus) > 0) or (minus is not None and _number(minus) > 0):
        out["tol_plus"] = _quantity(plus if plus is not None else 0.0, "mm")
        out["tol_minus"] = _quantity(minus if minus is not None else 0.0, "mm")
    return out


def dimension_extras(values):
    """The second reference, measure and tolerance of the Drawing Dimension panel (all optional)."""
    out = {}
    edge2 = str(values.get("edge2") or "").strip()
    if edge2:
        out["edge2"] = edge2
    elif values.get("kind") in M.PAIR_KINDS:
        raise ValueError(tr(
                "a %s dimension measures between two references: select a second edge or vertex") % values["kind"])
    measure = str(values.get("measure") or "").strip()
    if measure and measure != "default":
        out["measure"] = measure
    out.update(dimension_tolerance(values))
    return out


# ------------------------------------------------------------------ panel definitions (data)


def F(name, label, kind="text", default="", choices=(), help="", minimum=0.0, maximum=100000.0, kinds=(), limit=0,
      remember=True):
    return {"name": name, "label": label, "kind": kind, "default": default, "choices": choices, "help": help,
            "minimum": minimum, "maximum": maximum, "kinds": tuple(kinds), "limit": limit, "remember": remember}


def _place(beside=""):
    """BUG-2792: an item's sheet position; a click on the sheet fills both and places it. Not remembered."""
    return [F("x", tr("Position X on sheet (0 = %s)") % (beside or tr("beside")), "length", 0.0, remember=False,
              help="Sheet mm from the left edge; a click on the sheet fills X and Y and places it there"),
            F("y", tr("Position Y on sheet (0 = %s)") % (beside or tr("beside")), "length", 0.0, remember=False,
              help="Sheet mm from the bottom edge")]


def _edge_pick(name, label, default, help="Pick the edge on the sheet or in the model"):
    """PLAN-021 A5-22: a reference picked in the view or on the sheet (Pick / Clear), not a typed name."""
    return F(name, label, "pick", default, help=help, kinds=("Edge",), limit=1)


def _common():
    return {"view": F("view", "In view", "choice", "@view", "@views"),
            "sheet": F("sheet", "Sheet", "choice", "@sheet", "@sheets"),
            "name": lambda default: F("name", "Name", "text", default)}


def panel_fields(key, kind=None):
    """Field dicts of panel ``key`` (sources such as '@views' are filled in by ``open_panel``)."""
    C = _common()
    view, sheet, name = C["view"], C["sheet"], C["name"]
    base = F("base", "From view", "choice", "@view", "@views")
    edge = _edge_pick("edge", "Model edge", "@edge")
    if key == "make":
        try:
            from .drawing_panels import sheet_default  # noqa: PLC0415
        except ImportError:
            from drawing_panels import sheet_default  # type: ignore  # noqa: PLC0415
        return [F("source", "Draw", "pick", "@sources", kinds=("Body",), limit=0, remember=False,
                  help="The solids to draw: pick in the view or the tree; empty draws every top-level solid"),
                F("template", "Template", "choice", sheet_default("template"), tuple(M.TEMPLATES),
                  help="Paper size and border (a *_titleblock template adds the ISO title block)"),
                F("projection", "Projection", "choice", sheet_default("projection"),
                  (M.BY_TEMPLATE,) + tuple(M.PROJECTIONS)),
                F("scale", "Scale", "choice", NO_SCALE, (NO_SCALE,) + tuple(M.scale_text(s) for s in M.STANDARD_SCALES),
                  help="auto picks the largest standard scale that fits all views"),
                F("iso", "Isometric view", "bool", True), F("hidden_lines", "Hidden lines", "bool", False),
                name("Drawing")]
    if key == "broken":
        return [base, F("axis", "Break along", "choice", "horizontal", tuple(X.BREAK_AXES)),
                F("start", "Span starts", "length", 30.0, remember=False,
                  help="Measured from the left (or bottom) of the part; opens at 30 % of the view's length"),
                F("end", "Span ends", "length", 70.0, remember=False,
                  help="Opens at 70 % of the view's length"),
                F("gap", "Gap", "length", 10.0),
                F("hide_base", "Hide the original view", "bool", True,
                  help="The broken view replaces the view it breaks; the original and its dimensions are hidden"),
                name("Broken")]
    if key == "auxiliary":
        return [base, _edge_pick("edge", "Inclined edge", "@edge", help="Straight edge the view looks square onto"),
                F("side", "Look from", "choice", "+", SIDES), F("gap", "Gap", "length", float(M.VIEW_GAP_MM)),
                name("Auxiliary")]
    if key == "crop":
        return [F("views", "Views", "pick", "@view", help="Pick one or more views on the sheet",
                  kinds=("Body",), limit=0),
                F("width", "Window width", "length", 80.0, minimum=0.1), F("height", "Window height", "length", 60.0, minimum=0.1),
                F("x", "Centre X (0 = on the view)", "length", 0.0), F("y", "Centre Y (0 = on the view)", "length", 0.0),
                F("frame", "Draw the outline", "bool", True), name("Crop")]
    if key == "rename":
        return [sheet, F("label", "New label", "text", "")]
    if key == "delete":
        return [F("objects", "Drawing objects", "pick", "@selection", kinds=("Body",), limit=0,
                  help="Pick them on the sheet or in the tree. Dependents go too; the model never does")]
    if key == "refresh":
        return [F("sheet", "Sheet", "choice", NO_PICK, "@sheets+none", help="(none) refreshes every sheet")]
    if key == "resolve":
        return [F("dimension", "Dimension under review", "choice", "@review", "@reviews"),
                _edge_pick("edge", "Edge to measure", "@candidate",
                           help="Pick one of the candidates listed in the review message"),
                F("reference", "Reference (0 or 1)", "int", 0, minimum=0, maximum=1,
                  help="Which reference of a two-reference dimension (default: the one under review)")]
    if key == "callout":
        return [view, edge, F("kind", "Kind", "choice", kind or "hole", tuple(X.CALLOUT_KINDS)),
                F("through", "Through", "bool", False), F("count", "Count (2X, 4X...)", "int", 1, minimum=1, maximum=999),
                F("depth", "Depth (0 = none)", "length", 0.0), F("size", "Size / thread (0 = read)", "length", 0.0),
                F("size2", "Second leg (0 = same)", "length", 0.0), F("pitch", "Thread pitch (0 = none)", "length", 0.0),
                *_place(), name("Callout")]
    if key == "series":
        return [view, F("points", "Vertices", "pick", "@vertices", help="Pick the vertices on the sheet or in the model",
                        kinds=("Vertex",), limit=0),
                F("mode", "Series", "choice", "chain", tuple(X.SERIES_MODES)),
                F("axis", "Along", "choice", "horizontal", tuple(X.SERIES_AXES)),
                F("side", "Side", "choice", "-", SIDES), F("spacing", "Row spacing (0 = 8 mm)", "length", 0.0), name("Series")]
    if key == "auto":
        return [view, F("overall", "Overall size", "bool", True), F("holes", "Hole diameters", "bool", True),
                F("max_holes", "Most holes", "int", 8, minimum=1, maximum=99), name("Auto")]
    if key == "import":
        return [view, F("source", "Model object", "choice", NO_PICK, "@solids+none",  # M7 D-B074-5
                        help="Reads the sketch dimensions of this drawn object only; (none) reads every object of "
                             "the view. An object the view does not show is refused."),
                name("Imported")]
    if key == "annotate":
        return annotate_fields(kind or "note")
    if key == "hatch":
        return [F("action", "Action", "choice", "add", tuple(X.HATCH_ACTIONS)), view,
                F("face", "Face", "text", "Face0", help="FaceN counted from Face0; a section's cut face is Face0"),
                F("hatch", "Hatch (edit / remove)", "choice", NO_PICK, "@hatches+none"),
                F("pattern", "Pattern", "choice", "diagonal", tuple(X.HATCH_PATTERNS)),
                F("scale", "Spacing factor", "number", 1.0, minimum=0.01, maximum=100.0),
                F("rotation", "Rotation", "angle", 0.0, minimum=-360.0, maximum=360.0), name("Hatch")]
    if key in ("svg", "print", "dwg"):
        ext = {"svg": ".svg", "print": ".pdf", "dwg": ".dwg"}[key]
        fields = [sheet, F("path", "File", "text", "@file" + ext)]
        if key == "print":
            fields += [F("paper", "Paper", "choice", "sheet", PRINT_PAPERS,
                         help="sheet prints on the sheet's own paper size"),
                       F("scale", "Print scale", "choice", "1:1", PRINT_SCALES,
                         help="1:1 keeps the sheet's size; fit shrinks it into the paper margin"),
                       F("margin", "Margin", "length", 5.0, minimum=0.0, maximum=100.0),
                       F("send_to_printer", "Also print on a printer", "bool", False,
                         help="Opens the system print dialog after the PDF is written and prints the sheet at the "
                              "same paper and scale")]
        if key == "dwg":
            fields += [F("converter", "Converter program", "text", "",
                         help="ODA File Converter or similar; empty looks at FOAMCAD_DWG_CONVERTER, PATH and Program Files")]
        return fields + [F("overwrite", "Overwrite", "bool", False)]
    raise KeyError(key)


def broken_span(length):
    """BUG-3392: the opening span of a Broken View, the middle 40 % of the part (0.3 L to 0.7 L), in mm; None
    for an unknown length (the form keeps its values)."""
    length = float(length or 0.0)
    if length <= 0.0:
        return None
    return round(0.3 * length, 4), round(0.7 * length, 4)


def break_length(geometry, axis):
    """BUG-3392: how long the view is along a break ``axis`` (model mm), from ``drawing_panels._view_geometry``;
    None without geometry."""
    if not geometry:
        return None
    width, height, _depth = M.projected_extent(geometry["box"], geometry["direction"], geometry["xdirection"])
    return width if axis == "horizontal" else height


def annotate_fields(kind):
    v = F("view", "In view", "choice", "@view+none", "@views+none")
    sheet = F("sheet", "Sheet (no view)", "choice", "@sheet+none", "@sheets+none")
    edge = _edge_pick("edge", "Model edge", "@edge")
    place = _place()
    head = [F("kind", "Kind", "choice", kind, tuple(X.ANNOTATION_KINDS), remember=False)]
    return [f for f in _annotate_fields(kind, v, sheet, edge, place, head)] + [F("name", "Name", "text", "",
                                                                                help="Empty: an automatic name")]


def _text_style(standard):
    """BUG-4706: the font and letter height of an annotation's text; the defaults draw it as before."""
    return [F("font", "Font", "choice", NO_PICK, "@fonts+none", help="(none): the sheet's standard font"),
            F("text_height", tr("Text size (0 = %s)") % standard, "length", 0.0, minimum=0.0, maximum=1000.0,
              help="Letter height on the sheet; a symbol is scaled with its text")]


def _annotate_fields(kind, v, sheet, edge, place, head):
    if kind == "note":
        return head + [v, sheet, F("text", "Text", "text", "")] + _text_style(tr("sheet label size")) + [edge] + place
    if kind == "surface_finish":
        return head + [v, sheet, F("text", "Roughness (Ra 1.6)", "text", "Ra 1.6")] + _text_style("3.5 mm") + [
                       F("process", "Process", "choice", "any", tuple(X.FINISH_PROCESSES)), edge] + place
    if kind == "weld":
        return head + [v, edge, F("weld_type", "Weld", "choice", "fillet", tuple(X.WELD_TYPES)),
                       F("side", "Side", "choice", "arrow", tuple(X.WELD_SIDES)), F("size", "Size", "text", ""),
                       F("text", "Tail text", "text", ""), F("all_around", "All around", "bool", False),
                       F("field", "Field weld", "bool", False)] + place
    if kind in ("centre_mark", "cosmetic_thread"):
        return head + [v, edge, F("extension", "Extension past the circle (0 = 3 mm)", "length", 0.0)]
    if kind == "centre_line":
        return head + [v, edge, _edge_pick("edge2", "Second edge or circle", "@edge2"),
                       F("extension", "Extension (0 = 3 mm)", "length", 0.0)]
    if kind == "revision":
        return head + [sheet, F("rev", "Revision (blank = next letter)", "text", ""), F("text", "Description", "text", ""),
                       F("date", "Date (blank = today)", "text", ""), F("by", "By", "text", "")] + _place(tr("top right"))
    if kind == "gdt_frame":
        return head + [v, sheet, F("characteristic", "Characteristic", "choice", "flatness", tuple(X.GDT_CHARACTERISTICS)),
                       F("tolerance", "Tolerance", "text", "0.05"), F("datums", "Datums (A, B)", "text", "")
                       ] + _text_style("3.6 mm") + [edge] + place
    if kind == "datum":
        return head + [v, sheet, F("letter", "Letter", "text", "A")] + _text_style("4 mm") + [edge] + place
    raise KeyError(kind)


TITLES = {
    "make": "Make Drawing", "broken": "Broken View", "auxiliary": "Auxiliary View", "crop": "Crop View",
    "rename": "Rename Sheet", "delete": "Delete Drawing Objects", "refresh": "Refresh Drawing",
    "resolve": "Resolve Dimension", "callout": "Hole / Chamfer Callout", "series": "Dimension Series",
    "auto": "Auto Dimension", "import": "Import Model Dimensions", "annotate": "Annotation", "hatch": "Hatch",
    "svg": "Export Drawing SVG", "print": "Print to Scale", "dwg": "Export Drawing DWG",
}
INSTRUCTIONS = {
    "make": "A sheet with front, top and right views plus an isometric view, all at one standard scale. "
            "Done makes it in one undo step.",
    "refresh": "Re-checks every dimension, callout and mark against the model; each one that needs review is listed.",
    "dwg": "FoamCAD writes the DXF and tells you the converter command; it never starts other programs itself.",
    "delete": "Deletes the named drawing objects and whatever cannot live without them. The model is never touched.",
}


def panel_prompt(key):
    """PLAN-034 E0: the one line a panel of ``open_panel`` shows; its ``INSTRUCTIONS`` text is the hover tip."""
    return {
        "make": tr("Pick the solids, then Done makes the sheet."),
        "broken": tr("Pick the view, set where it breaks, then Done."),
        "auxiliary": tr("Pick a view and its slanted edge, then where to place the new view."),
        "crop": tr("Pick the views, set the window, then Done."),
        "rename": tr("Choose the sheet, type its new label, then Done."),
        "delete": tr("Pick the drawing objects to delete, then Done."),
        "refresh": tr("Done checks the drawing against the model."),
        "resolve": tr("Pick the edge the dimension should follow, then Done."),
        "callout": tr("Pick the hole or chamfer edge, then where the callout goes."),
        "series": tr("Pick the vertices in order, set the side, then Done."),  # M7 D-B073-2: the row goes by Side
        "auto": tr("Pick the view, then Done."),
        "import": tr("Pick the view and the sketch, then Done."),
        "annotate": tr("Choose the kind, pick its edge, then where it goes."),
        "hatch": tr("Pick the view face, choose the pattern, then Done."),
        "svg": tr("Choose the sheet and the SVG file, then Done."),
        "print": tr("Choose the sheet, paper and scale, then Done."),
        "dwg": tr("Choose the sheet and the DWG file, then Done."),
    }.get(key, tr("Set the options, then Done."))


# ------------------------------------------------------------------ GUI

def _doc_values(document):  # pragma: no cover - GUI
    """The sources a field default or choice list can name."""
    import json  # noqa: PLC0415

    try:
        from .drawing_panels import _selected_edge, _selected_solids  # noqa: PLC0415
    except ImportError:
        from drawing_panels import _selected_edge, _selected_solids  # type: ignore  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    objs = list(document.Objects)
    sheets = [o.Name for o in objs if o.TypeId == "TechDraw::DrawPage"]
    views = [o.Name for o in objs if o.TypeId.startswith("TechDraw::DrawView") and hasattr(o, "Source")
             and o.TypeId in ("TechDraw::DrawViewPart", "TechDraw::DrawViewSection", "TechDraw::DrawViewDetail",
                              "TechDraw::DrawProjGroupItem", "TechDraw::DrawViewMulti")]
    reviews = [o.Name for o in objs if getattr(o, "FcStatus", "") == M.STATUS_REVIEW and "FcKind" in o.PropertiesList]
    candidate = ""
    if reviews:
        try:
            raw = json.loads(document.getObject(reviews[0]).FcCandidates or "[]")
            item = raw[0] if raw else ""
            candidate = ("%s.%s" % (item["source"], item["name"])) if isinstance(item, dict) else str(item)
            if candidate and "." not in candidate:
                # Review candidates are bare "EdgeN" names of the dimension's own model object; the
                # RESOLVE op needs an "Object.EdgeN" reference.
                dim = document.getObject(reviews[0])
                refs = json.loads(getattr(dim, "FcRefs", "") or "[]")
                source = refs[0]["source"] if refs else getattr(dim, "FcSource", "")
                if source:
                    candidate = "%s.%s" % (source, candidate)
        except Exception:  # noqa: BLE001
            candidate = ""
    def page_of(view):
        obj = document.getObject(view)
        return next((p.Name for p in getattr(obj, "InList", ()) if p.TypeId == "TechDraw::DrawPage"), None)

    def direction_of(view):
        return getattr(document.getObject(view), "Direction", None)

    picked_edges, picked_vertices, picked_objects = [], [], []
    for item in FoamGui.Selection.getSelectionEx():
        picked_objects.append(item.Object.Name)
        for sub in item.SubElementNames:
            if sub.startswith("Vertex") and sub[6:].isdigit():
                picked_vertices.append("%s.%s" % (item.Object.Name, sub))
            elif sub.startswith("Edge") and sub[4:].isdigit():
                picked_edges.append("%s.%s" % (item.Object.Name, sub))
    return {
        "sheets": sheets, "views": views, "reviews": reviews, "candidate": candidate,
        "hatches": [o.Name for o in objs if o.TypeId == "TechDraw::DrawGeomHatch"],
        "solids": [o.Name for o in objs if hasattr(o, "Shape") and o.Shape.Solids and not o.TypeId.startswith("TechDraw")],
        "edge": picked_edges[0] if picked_edges else _selected_edge(),
        "edge2": picked_edges[1] if len(picked_edges) > 1 else "",
        "vertices": ", ".join(picked_vertices), "selection": ", ".join(picked_objects),
        "sources": _selected_solids(document),
        "fonts": _font_families(),
        **selection_targets(picked_objects, views, sheets, page_of, _active_page(), direction_of),
        "view_default": _newest_sheet_default(views, page_of, direction_of),
    }


def _newest_sheet_default(views, page_of, direction_of):
    """M7 D-B072-5 / D-B073-4 / D-B074-4: a view box with nothing found opens on the first view that looks along an
    axis (the front view) of the newest sheet (BUG-4237: not a view of an older sheet), not on its newest view."""
    if not views:
        return ""
    try:
        from .drawing_panels import default_view  # noqa: PLC0415
    except ImportError:
        from drawing_panels import default_view  # type: ignore  # noqa: PLC0415
    newest = page_of(views[-1])
    return default_view([v for v in views if page_of(v) == newest] or views, direction_of)


def _font_families():  # pragma: no cover - GUI
    """BUG-4706: the installed font families, for an annotation's Font box."""
    try:
        from PySide6 import QtGui  # noqa: PLC0415

        return sorted(set(QtGui.QFontDatabase.families()))
    except Exception:  # noqa: BLE001 - no font list: the box offers (none), the standard font
        return []


def _active_page():  # pragma: no cover - GUI
    """The name of the drawing page shown in the active window, or None."""
    import FoamGui  # noqa: PLC0415

    try:
        page = FoamGui.activeView().getPage()
        return page.Name if page is not None else None
    except Exception:  # noqa: BLE001 - no window, or not a drawing page
        return None


def selection_targets(selected, views, sheets, page_of, active=None, direction_of=None):
    """BUG-2802 / BUG-2989: the view and sheet a panel opens on (pure). ``selected`` are the selected object names in
    order (a sheet pick ``View.Edge3`` counts as its view); the first selected view, the first selected sheet or else
    the sheet that holds the view. Nothing selected: the only view / the only sheet of the document, if there is
    one. ``page_of(view)`` names the sheet a view is on. BUG-4237: else the sheet shown in the active window
    (``active``) and its newest view, not the first view of another sheet."""
    names = [str(n).split(".")[0] for n in selected]
    view = next((n for n in names if n in views), None)
    if view is None and len(views) == 1 and not any(n in sheets for n in names):
        view = views[0]
    if view is None and not names and active in sheets:
        on_sheet = [v for v in views if page_of(v) == active]
        if not on_sheet:
            return {"view": "", "sheet": active}
        if direction_of is None:
            view = on_sheet[-1]
        else:  # M7 D-B073-4: the sheet's first axis view (front), not its newest (the isometric one)
            try:
                from .drawing_panels import default_view  # noqa: PLC0415
            except ImportError:
                from drawing_panels import default_view  # type: ignore  # noqa: PLC0415
            view = default_view(on_sheet, direction_of)
    sheet = next((n for n in names if n in sheets), None)
    if sheet is None and view is not None:
        sheet = page_of(view)
    if sheet is None and len(sheets) == 1:
        sheet = sheets[0]
    return {"view": view or "", "sheet": sheet or ""}


def click_places(key, fields):
    """PLAN-021 A5-26: whether a click on the sheet places what this panel makes (its sheet X/Y) and commits it
    (annotations; BUG-2792: callouts)."""
    names = {field["name"] if isinstance(field, dict) else field.name for field in fields}
    return key in ("annotate", "callout") and {"x", "y"} <= names


def context_default(ref, ctx, kind="choice", limit=1):
    """The default of a field whose spec default is ``"@" + ref`` (pure). ``ctx`` is ``_doc_values``.

    BUG-4237 (R12-B): with nothing selected and no sheet in the active window (the 3D view had come forward), the
    view was "" and the choice box fell back to its first entry, the first view of the oldest sheet. A view field
    with no "(none)" entry now opens on the newest view, as Section View's From view does (``views[-1]``)."""
    ref, _, option = ref.partition("+")
    value = ctx.get(ref, "")
    if isinstance(value, list) and kind == "pick" and not limit:
        return tuple(value)  # BUG-3393: a many-pick box opens holding every one
    if isinstance(value, list):
        value = value[-1] if value else ""
    if not value and ref == "view" and option != "none" and ctx.get("views"):
        value = ctx.get("view_default") or ctx["views"][-1]  # M7 D-B073-4: the front view of the newest sheet
    return value or (NO_PICK if option == "none" else "")


def _resolve_fields(key, kind, document):  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    ctx = _doc_values(document)
    fields = []
    for spec in panel_fields(key, kind):
        choices, default = spec["choices"], spec["default"]
        if isinstance(choices, str):
            name, _, option = choices[1:].partition("+")
            items = list(ctx.get(name, []))
            choices = tuple(([NO_PICK] if option == "none" else []) + items)
        if isinstance(default, str) and default.startswith("@"):
            ref = default[1:]
            if ref.startswith("file"):
                try:
                    from .drawing_panels import export_stem  # noqa: PLC0415
                except ImportError:
                    from drawing_panels import export_stem  # type: ignore  # noqa: PLC0415
                default = export_stem(document) + ref[4:]  # BUG-3001
            else:
                default = context_default(ref, ctx, spec["kind"], spec["limit"])
        if spec["kind"] == "choice" and choices and str(default) not in choices:
            default = choices[0]
        fields.append(OptionField(spec["name"], spec["label"], spec["kind"], default, tuple(choices),
                                  minimum=spec["minimum"], maximum=spec["maximum"], help=spec["help"],
                                  kinds=spec["kinds"], limit=spec["limit"], remember=spec.get("remember", True)))
    return fields, ctx


def open_panel(key, kind=None):  # pragma: no cover - GUI
    """Show the options panel of ``key`` (``kind`` presets an annotation or callout kind)."""
    from types import SimpleNamespace  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415
    from .options_host import show_options  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    try:
        from .drawing_panels import _document, report_invalid, save_header  # noqa: PLC0415
    except ImportError:
        from drawing_panels import _document, report_invalid, save_header  # type: ignore  # noqa: PLC0415
    title = tr(TITLES[key])
    document = _document(title)
    if document is None:
        return None
    fields, ctx = _resolve_fields(key, kind, document)
    needs_sheet = key in ("svg", "print", "dwg", "rename")
    needs_view = key in ("broken", "auxiliary", "callout", "series", "auto", "import")
    if (needs_sheet and not ctx["sheets"]) or (needs_view and not ctx["views"]):
        user_error(tr("[FoamCAD] %s: there is no drawing %s in this document yet\n")
                   % (title, tr("sheet") if needs_sheet else tr("view")))
        return None

    def apply(values):
        try:
            params = build_params(key, values, ctx["sources"])
        except ValueError as exc:
            report_invalid(title, exc)
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc), artifacts=())

        def done(result):
            if key == "make" and getattr(result, "succeeded", False):
                show_made_sheet(document, result)  # BUG-3703: the new sheet opens in its tab
                select_drawing_tab()
            if getattr(result, "succeeded", False) and click_places(key, fields):  # the next one is placed anew
                from .options_host import _set_raw  # noqa: PLC0415

                try:
                    for field in fields:
                        if field.name in ("x", "y"):
                            _set_raw(field, dock._foamcad_fields[field.name], (0.0, "mm"))
                except (RuntimeError, NameError, AttributeError):  # the form closed
                    pass

        return call(invoke, OPS[key], done, **params)

    if key == "print":
        register_printer()
    exports = {"svg": ".svg", "print": ".pdf", "dwg": ".dwg"}  # A5-24: the output file from a Save dialog
    dock = show_options("Drawing_" + key, title, tuple(fields), apply,
                        instructions=tr(INSTRUCTIONS.get(key, "Done adds one undo step, Esc cancels.")),
                        prompt=panel_prompt(key),
                        header=save_header(exports[key]) if key in exports else None)
    if dock is not None:
        dock._foamcad_own_target = True  # as drawing_panels._panel: the fields name the sheet and view
    if dock is not None and key == "broken":
        _follow_break_span(dock, fields, document)
    if dock is not None and key == "annotate":
        _follow_kind(dock, fields)
    if dock is not None and key == "hatch":
        _follow_hatch(dock, fields, document)
        _follow_face(dock, fields)
    if dock is not None and key == "resolve":
        _follow_review(dock, fields, document)
    if dock is not None and click_places(key, fields):  # A5-26: a click on the sheet places it and commits
        from .drawing_sheet_pick import SheetClicks  # noqa: PLC0415
        from .options_host import _set_raw  # noqa: PLC0415

        by_name = {field.name: field for field in fields}

        try:
            from .drawing_panels import _apply_when_free  # noqa: PLC0415
        except ImportError:
            from drawing_panels import _apply_when_free  # type: ignore  # noqa: PLC0415

        def on_place(point):
            try:
                live = dock.isVisible()
            except RuntimeError:  # deleted with the panel
                live = False
            if not live:
                clicks.stop()
                return

            def prepare():
                for name, value in zip(("x", "y"), point):
                    _set_raw(by_name[name], dock._foamcad_fields[name], (float(value), "mm"))
            _apply_when_free(dock, prepare)

        clicks = SheetClicks(on_place)
        clicks.start()
        dock.destroyed.connect(lambda *_a: clicks.stop())
        dock._foamcad_status.setText(tr("Click on the sheet where it goes; the click places it (one undo step)."))
    return dock


# ------------------------------------------------------------------ weld symbol: edit after placing

#: What the weld panel changes on a placed symbol (the DRAWING.ANNOTATE parameters ``edit`` takes).
WELD_EDIT = ("weld_type", "side", "size", "text", "all_around", "field")  # i18n-ok: facade parameter names
WELD_TYPE_ID = "TechDraw::DrawWeldSymbol"


def weld_symbol_of(obj):
    """The weld symbol a double-clicked sheet item stands for: the symbol itself, the one on a weld leader, or the
    one a weld tile belongs to; None for anything else (pure over the objects' attributes)."""
    type_id = str(getattr(obj, "TypeId", ""))
    if type_id == WELD_TYPE_ID:
        return obj
    if type_id == "TechDraw::DrawTileWeld":
        return getattr(obj, "TileParent", None)
    if type_id == "TechDraw::DrawLeaderLine":
        return next((o for o in getattr(obj, "InList", ()) if str(getattr(o, "TypeId", "")) == WELD_TYPE_ID), None)
    return None


def weld_edit_fields(now):
    """The weld panel's own fields (no view, edge or place: the symbol stays where it is), opening on ``now``."""
    return [dict(spec, default=now[spec["name"]], remember=False)
            for spec in annotate_fields("weld") if spec["name"] in WELD_EDIT]


def weld_edit_params(name, values) -> dict:
    """DRAWING.ANNOTATE parameters that change the placed weld symbol ``name`` to the form ``values`` (pure)."""
    return dict({key: values[key] for key in WELD_EDIT if key in values}, kind="weld", edit=name)


def open_weld_edit(obj, _stored=None):  # pragma: no cover - GUI
    """BUG-4702 follow-up: the weld panel on a placed weld symbol (double-click, Edit Feature), opened on what the
    symbol shows. Done changes it where it stands through DRAWING.ANNOTATE (one undo step); Esc keeps it."""
    from foamcad.drawing.notes import weld_values  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415
    from .options_host import OptionField, show_options  # noqa: PLC0415

    name, label = obj.Name, obj.Label
    fields = tuple(OptionField(spec["name"], spec["label"], spec["kind"], spec["default"], tuple(spec["choices"]),
                               help=spec["help"], remember=False) for spec in weld_edit_fields(weld_values(obj)))

    def apply(values):
        return call(invoke, OPS["annotate"], lambda _result: None, **weld_edit_params(name, values))

    dock = show_options("FeatureEdit", tr("Edit {Label}").format(Label=label), fields, apply,
                        instructions=tr("The %s %s: Done commits the changed values as one undo step, Esc keeps "
                                     "them.") % (tr("weld symbol"), label),
                        prompt=tr("Change the values, then Done."))
    if dock is not None:
        dock._foamcad_own_target = True
    return dock


_SHEET_EDIT = [None]


def watch_sheet_double_click():  # pragma: no cover - GUI
    """A double-click on a weld symbol (its picture, tile or leader) on the sheet opens the weld panel on it, as
    the same double-click in the tree does (``feature_edit``); every other sheet item keeps its own."""
    from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

    from . import event_dispatch  # noqa: PLC0415
    from .drawing_sheet_pick import PAGE_VIEW_CLASS  # noqa: PLC0415

    app = QtWidgets.QApplication.instance()
    if app is None or _SHEET_EDIT[0] is not None:
        return

    class _SheetEdit(QtCore.QObject):
        def eventFilter(self, watched, event, kind=None):  # noqa: N802 - Qt API
            import FoamGui  # noqa: PLC0415

            page = watched.parent() if isinstance(watched, QtWidgets.QWidget) else None
            if page is None or page.metaObject().className() != PAGE_VIEW_CLASS:
                return False
            picked = FoamGui.Selection.getSelection()
            symbol = weld_symbol_of(picked[0]) if len(picked) == 1 else None
            if symbol is None:
                return False
            from .feature_edit import open_feature_edit  # noqa: PLC0415

            QtCore.QTimer.singleShot(0, lambda: open_feature_edit(symbol))
            return True  # the stock task dialog of the symbol does not open as well

    _SHEET_EDIT[0] = _SheetEdit(app)
    event_dispatch.install(app, _SHEET_EDIT[0], (QtCore.QEvent.MouseButtonDblClick,))


def _follow_break_span(dock, fields, document):  # pragma: no cover - GUI
    """BUG-3392: Span starts / ends open at 30 % / 70 % of the chosen view's length along the break, and follow a
    change of view or axis (the fixed 30 / 70 mm lay outside a 50 mm part, so Done on the opening values failed)."""
    from .options_host import _set_raw  # noqa: PLC0415

    try:
        from .drawing_panels import _view_geometry  # noqa: PLC0415
    except ImportError:
        from drawing_panels import _view_geometry  # type: ignore  # noqa: PLC0415
    by_name = {field.name: field for field in fields}
    widgets = dock._foamcad_fields

    def update(*_):
        try:
            base, axis = widgets["base"][0].currentText(), widgets["axis"][0].currentText()
            span = broken_span(break_length(_view_geometry(document, base), axis))
            if span:
                for name, value in zip(("start", "end"), span):
                    _set_raw(by_name[name], widgets[name], (value, "mm"))
        except (RuntimeError, KeyError, AttributeError):  # the form closed, or the view has no geometry
            pass

    widgets["base"][0].currentTextChanged.connect(update)
    widgets["axis"][0].currentTextChanged.connect(update)
    update()


#: The Annotate button of each kind: its command opens that kind's panel.
KIND_COMMANDS = {  # i18n-ok: command names
    "note": "FoamCAD_DrawingNote", "surface_finish": "FoamCAD_DrawingSurfaceFinish", "weld": "FoamCAD_DrawingWeld",
    "centre_mark": "FoamCAD_DrawingCentreMark", "centre_line": "FoamCAD_DrawingCentreLine",
    "cosmetic_thread": "FoamCAD_DrawingCosmeticThread", "revision": "FoamCAD_DrawingRevision",
    "gdt_frame": "FoamCAD_DrawingGdt", "datum": "FoamCAD_DrawingDatum",
}


def _follow_kind(dock, fields):  # pragma: no cover - GUI
    """BUG-4792: another Kind opens that kind's own panel, with what the user set in the fields both have."""
    from PySide6 import QtCore  # noqa: PLC0415

    from . import options_host as OH  # noqa: PLC0415

    old = {field.name: field for field in fields}
    opened = {name: OH._raw(old[name], pair) for name, pair in dock._foamcad_fields.items()}
    combo = dock._foamcad_fields["kind"][0]

    def reopen():
        if OH._find() is not dock:
            return
        now = {name: OH._raw(old[name], pair) for name, pair in dock._foamcad_fields.items()}
        kind = now.pop("kind")
        if kind == opened["kind"]:
            return
        OH._run_opening(KIND_COMMANDS[kind])
        new = OH._find()
        if new is None or new is dock:
            return
        for field in panel_fields("annotate", kind):
            name = field["name"]
            if name in now and now[name] != opened[name] and field["kind"] == old[name].kind:
                OH._set_raw(old[name], new._foamcad_fields[name], now[name])

    combo.currentIndexChanged.connect(lambda *_: QtCore.QTimer.singleShot(0, reopen))


def _follow_hatch(dock, fields, document):  # pragma: no cover - GUI
    """BUG-4759: to edit a hatch the form shows that hatch's own values, so Done changes only what is changed here."""
    from .options_host import _set_raw  # noqa: PLC0415

    by_name = {field.name: field for field in fields}
    widgets = dock._foamcad_fields

    def update(*_):
        hatch = document.getObject(widgets["hatch"][0].currentText())
        if widgets["action"][0].currentText() != "edit" or hatch is None:
            return
        for name, value in hatch_values(hatch).items():
            _set_raw(by_name[name], widgets[name], value)

    widgets["action"][0].currentIndexChanged.connect(update)
    widgets["hatch"][0].currentIndexChanged.connect(update)


def _follow_face(dock, fields):  # pragma: no cover - GUI
    """F-31-3: View and Face take the face clicked on the sheet, also the one picked before the panel opened."""
    from .drawing_sheet_pick import SheetClicks, picked_face  # noqa: PLC0415
    from .options_host import _set_raw  # noqa: PLC0415

    by_name = {field.name: field for field in fields}

    def take(picked):
        if picked is None:
            return
        try:
            for name, value in zip(("view", "face"), picked):
                _set_raw(by_name[name], dock._foamcad_fields[name], value)
        except RuntimeError:  # deleted with the panel
            clicks.stop()

    clicks = SheetClicks(lambda _point: take(clicks.face), picks=True)
    take(picked_face())
    clicks.start()
    dock.destroyed.connect(lambda *_a: clicks.stop())


def hatch_values(hatch):
    """The Hatch panel's values of a placed hatch (pure over its attributes). Face stays empty (kept as it is) when
    the area it filled is gone."""
    from foamcad.drawing.notes import LOST_FACE  # noqa: PLC0415

    faces = list(hatch.Source[1])
    out = {"face": "" if LOST_FACE in faces else ", ".join(faces), "scale": (float(hatch.ScalePattern), None),
           "rotation": (float(hatch.PatternRotation), "deg")}
    pattern = next((key for key, name in X.HATCH_PATTERNS.items() if name == hatch.NamePattern), None)
    if pattern is not None:
        out["pattern"] = pattern
    return out


def _follow_review(dock, fields, document):  # pragma: no cover - GUI
    """BUG-4795: Reference shows which reference of the chosen dimension is under review, so 0 and 1 are both sent."""
    from foamcad.drawing import handlers as HD  # noqa: PLC0415

    from .options_host import _set_raw  # noqa: PLC0415

    by_name = {field.name: field for field in fields}
    widgets = dock._foamcad_fields

    def update(*_):
        dim = document.getObject(widgets["dimension"][0].currentText())
        if dim is not None:
            states = [HD._resolve_record(document, record)["state"] for record in HD._records(dim)]
            _set_raw(by_name["reference"], widgets["reference"], states.index("review") if "review" in states else 0)

    widgets["dimension"][0].currentIndexChanged.connect(update)
    update()


def printer_plan(content):
    """(paper_mm, transform) for printing a sheet: a sheet point (x, y) in mm, y up from the lower left, lands at
    ``(offset_x + factor * x, paper_h - (offset_y + factor * y))`` in mm from the paper's top left. Pure."""
    paper_w, paper_h = content["paper_mm"]
    factor = float(content["factor"])
    ox, oy = content["offset_mm"]

    def to_paper(x, y):
        return (ox + factor * x, paper_h - (oy + factor * y))

    return (paper_w, paper_h), to_paper


def print_sheet_on_printer(content, parent=None, on_done=None):  # pragma: no cover - GUI
    """Draw a sheet's lines and texts (the same content the PDF holds) on a printer picked in FoamCAD's print form.

    BUG-3271 (BUG-3158): on Windows the system print dialog is the OS-modal PrintDlgEx, which blocks the GUI thread
    even when opened with ``open()`` (BUG-1075) and which an agent cannot answer. The print form
    (`commands_views.print_form`: a stock printer combo and a file field) does not block and is answered through the
    MCP input tools. ``on_done(ok, reason)`` hears each Done: True after printing, False for a refusal or a printer
    that will not start. Returns whether the form was opened (False: no printer is installed)."""
    from PySide6 import QtCore, QtGui  # noqa: PLC0415
    try:
        from .commands_views import print_form, print_on  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands_views import print_form, print_on  # type: ignore[no-redef]  # noqa: PLC0415

    (paper_w, paper_h), to_paper = printer_plan(content)

    def prepare(printer):
        printer.setPageSize(QtGui.QPageSize(QtCore.QSizeF(paper_w, paper_h), QtGui.QPageSize.Millimeter))
        printer.setDocName(str(content.get("title") or "FoamCAD drawing"))

    def paint(printer):
        try:
            return _paint_sheet(printer, content, to_paper, QtCore, QtGui)
        except Exception as exc:  # noqa: BLE001 - a printer error is reported on the form, never raised into Qt
            raise ValueError(tr("printing failed: {error}").format(error=exc)) from exc

    def job(name, output):
        print_on(name, output, paint, prepare)

    return print_form(job, tr("the sheet"), on_done) is not None


def _paint_sheet(printer, content, to_paper, QtCore, QtGui):  # pragma: no cover - GUI
    painter = QtGui.QPainter()
    if not painter.begin(printer):
        return False
    try:
        per_mm = printer.resolution() / 25.4
        painter.scale(per_mm, per_mm)  # one painter unit is one millimetre from here on
        widths = {"solid": (0.5 * content["factor"], False), "thin": (0.25 * content["factor"], False),
                  "hidden": (0.25 * content["factor"], True)}
        for points, style in content["lines"]:
            width, dashed = widths.get(style, widths["solid"])
            pen = QtGui.QPen(QtGui.QColor(0, 0, 0), max(width, 0.1))
            if dashed:
                pen.setStyle(QtCore.Qt.DashLine)
            painter.setPen(pen)
            path = [QtCore.QPointF(*to_paper(x, y)) for x, y in points]
            if len(path) > 1:
                painter.drawPolyline(QtGui.QPolygonF(path))
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0)))
        for x, y, string, size, *turn in content["texts"]:
            font = QtGui.QFont("Helvetica")
            font.setPixelSize(max(1, int(round(size * content["factor"] * 10))))  # tenths of a mm: smooth glyphs
            painter.save()
            painter.scale(0.1, 0.1)
            painter.setFont(font)
            px, py = to_paper(x, y)
            painter.translate(px * 10, py * 10)
            painter.rotate(-turn[0] if turn else 0.0)
            painter.drawText(QtCore.QPointF(0, 0), str(string))
            painter.restore()
    finally:
        painter.end()
    return True


def register_printer():  # pragma: no cover - GUI
    """BUG-892: let DRAWING.PRINT's send_to_printer reach the print form (BUG-3271). The facade may run the handler on
    a worker thread, so the form is queued onto the GUI thread."""
    from PySide6 import QtCore  # noqa: PLC0415

    from foamcad.drawing import export_ext  # noqa: PLC0415

    class Relay(QtCore.QObject):
        requested = QtCore.Signal(object)

    relay = Relay()
    relay.requested.connect(lambda content: print_sheet_on_printer(content, _main_window()),
                            QtCore.Qt.QueuedConnection)
    export_ext.PRINTER[0] = relay.requested.emit
    export_ext._FOAMCAD_PRINT_RELAY = relay  # keeps the relay alive
    return True


def _main_window():  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    return FoamGui.getMainWindow()


def show_made_sheet(document, result):
    """BUG-3703: open the sheet DRAWING.MAKE made in its own tab, as Show Drawing does; it stayed closed until the
    tree item was double-clicked, which also added an 'Edit' undo step. ``ViewObject.show()`` opens the page
    (ViewProviderPage::show) outside any transaction, so no undo step is added. Returns the sheet name or None."""
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", None) in ("drawing_make", "drawing_sheet"):  # D-B072-2: New Drawing Sheet too
            page = document.getObject(artifact.payload.get("sheet", ""))
            view = getattr(page, "ViewObject", None)
            if view is not None:
                view.show()
                return page.Name
    return None


def select_drawing_tab():  # pragma: no cover - GUI
    """Bring the contextual Drawing ribbon tab forward (it stays hidden in the compact preset until a sheet exists)."""
    import FoamGui  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    if window is None:
        return False
    from PySide import QtWidgets  # noqa: PLC0415

    from .i18n import tab_key  # noqa: PLC0415 - tab text is translated

    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    if tabs is None:
        return False
    for index in range(tabs.count()):
        if tab_key(tabs, index) == "Drawing":
            tabs.setTabVisible(index, True)
            tabs.setCurrentIndex(index)
            return True
    return False
