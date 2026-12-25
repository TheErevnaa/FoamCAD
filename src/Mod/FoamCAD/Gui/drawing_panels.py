# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-1/2/3/5: the Drawing option panels (New Drawing Sheet, Base View, Projected View, Dimension, Export PDF).

Each panel is the stock options dock (``show_options``): Enter or Done runs one ``DRAWING.*`` operation through
``commands.invoke`` (one undo step), Esc cancels and changes nothing. The pure helpers build the facade
parameters from plain values so the unit tests run without Qt.
"""

from __future__ import annotations

from types import SimpleNamespace

from foamcad.cad.number_text import list_number
from foamcad.drawing import model as M
try:  # BUG-2459: display text follows the interface language
    from .i18n import inline, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import inline, tr  # type: ignore[no-redef]

OP_SHEET = "DRAWING.NEW_SHEET"
OP_BASE = "DRAWING.VIEW.BASE"
OP_PROJECTED = "DRAWING.VIEW.PROJECTED"
OP_DIMENSION = "DRAWING.DIMENSION"
OP_PDF = "DRAWING.EXPORT.PDF"
OP_SECTION = "DRAWING.VIEW.SECTION"
OP_DETAIL = "DRAWING.VIEW.DETAIL"
OP_BOM = "DRAWING.BOM"
OP_BALLOON = "DRAWING.BALLOON"
OP_DXF = "DRAWING.EXPORT.DXF"
OP_TITLEBLOCK = "DRAWING.TITLEBLOCK.SET"
ASSEMBLY_TYPE = "Assembly::AssemblyObject"
NO_SCALE = "auto"
PAGE_TYPE = "TechDraw::DrawPage"
VIEW_TYPE = "TechDraw::DrawViewPart"


# ------------------------------------------------------------------ pure helpers


def select_ribbon_tab(tabs, label):
    """BUG-892: make the ribbon tab whose English label is ``label`` the current one. False when there is no
    ribbon or no such tab; tab text is translated, so the label is read through ``i18n.tab_key``."""
    if tabs is None:
        return False
    try:
        from . import i18n  # noqa: PLC0415
    except ImportError:
        import i18n  # type: ignore[no-redef]  # noqa: PLC0415
    for index in range(tabs.count()):
        if i18n.tab_key(tabs, index) == label:
            if tabs.currentIndex() != index:
                tabs.setTabVisible(index, True)
                tabs.setCurrentIndex(index)
            return True
    return False


def sheet_default(key):
    """Default of a sheet form's ``template`` or ``projection``: the title-block template and the projection the
    template implies. M7 D-B047-1: the last choice is remembered as every other option is (the form's options
    memory, PLAN-021 A5-29), so Reset puts these back too; it used to be the default itself."""
    return {"template": M.FORM_TEMPLATE, "projection": M.BY_TEMPLATE}[key]


def sheet_params(values):
    params = {"template": values["template"]}
    if values["projection"] != M.BY_TEMPLATE:
        params["projection"] = values["projection"]
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    return params


def title_block_rows(editable):
    """PLAN-021 A5-30: ``(field, text, linked property or None)`` per editable field of a sheet template, sorted."""
    from foamcad.drawing import titleblock as TB  # noqa: PLC0415

    return [(field, str(text), TB.linked(field)) for field, text in sorted(dict(editable or {}).items())]


def title_block_params(sheet, values, editable):
    """DRAWING.TITLEBLOCK.SET parameters: the typed (not part-linked) fields whose text changed."""
    from foamcad.drawing import titleblock as TB  # noqa: PLC0415

    current = dict(editable or {})
    fields = {field: str(values[field]) for field in current
              if field in values and TB.linked(field) is None and str(values[field]) != str(current[field])}
    if not fields:
        raise ValueError(tr("no title-block field was changed"))
    return {"sheet": sheet, "fields": fields}


def title_block_done_text(label, params, result):
    """BUG-3659: what Done says once the title block is written, or '' when it was not."""
    if not getattr(result, "succeeded", False):
        return ""
    count = len((params or {}).get("fields", {}))
    return (tr("[FoamCAD] Title block of %s: %d field written.\n") if count == 1
            else tr("[FoamCAD] Title block of %s: %d fields written.\n")) % (label, count)


def _say_title_block_done(label, params, result):  # pragma: no cover - GUI
    text = title_block_done_text(label, params, result)
    if text:
        from .statusbar import user_message  # noqa: PLC0415

        user_message(text)


def base_params(values, sheet, sources, assembly=None, at=None):
    """Facade parameters of a Base View. An ``assembly`` is passed as ``assembly=`` (the view then follows it: BUG-1820).
    ``at`` is the sheet point (mm) a click placed the view at (PLAN-021 A5-21); absent centres the view set."""
    if not sheet:
        raise ValueError(tr("create a drawing sheet first"))
    if assembly:
        if sources:
            raise ValueError(tr("an assembly and %s are both selected; select the assembly alone (the view then "
                             "follows the assembly) or the solids alone") % ", ".join(sources))
        params = {"sheet": sheet, "assembly": assembly, "direction": values["direction"],
                  "hidden_lines": bool(values.get("hidden_lines", False))}
    elif not sources:
        raise ValueError(tr("select the solids to draw (or have a solid in the document)"))
    else:
        params = {"sheet": sheet, "source": list(sources), "direction": values["direction"],
                  "hidden_lines": bool(values.get("hidden_lines", False))}
    if str(values.get("scale", NO_SCALE)) != NO_SCALE:
        params["scale"] = float(values["scale"])
    return with_place(params, values, at)


def _length(value):
    """A length field value as a Quantity in mm (the panel gives a Quantity; tests give a number)."""
    from foamcad.cad.units import Quantity  # noqa: PLC0415

    if isinstance(value, Quantity):
        return value
    return Quantity(float(value), "mm")


def typed_xy(values):
    """BUG-2865 / BUG-2791: the sheet point (mm) typed in a panel's X / Y fields, None when both are 0 (the operation
    places the item itself). One without the other is refused."""
    x, y = (float(getattr(values.get(k), "value", values.get(k)) or 0.0) for k in ("x", "y"))
    if x == 0.0 and y == 0.0:
        return None
    if x <= 0.0 or y <= 0.0:
        raise ValueError(tr("give both X and Y on the sheet (mm from the lower left corner), or neither (0 = placed "
                            "automatically)"))
    return (x, y)


def with_place(params, values, at=None):
    """``params`` with the clicked sheet point ``at`` (else the typed X / Y) and a typed name (BUG-2865)."""
    at = at if at is not None else typed_xy(values)
    if at is not None:
        params["x"], params["y"] = _length(at[0]), _length(at[1])
    return with_name(params, values)


def with_name(params, values):
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    return params


def projected_params(values, base):
    if not base:
        raise ValueError(tr("create a base view first"))
    params = {"base": base, "direction": values["direction"]}
    gap = values.get("gap")
    if gap is not None:  # BUG-4795: a typed 0 is a gap of 0
        params["gap"] = _length(gap)
    return with_name(params, values)


def dimension_params(values, view, edge):
    if not view:
        raise ValueError(tr("create a drawing view first"))
    edge = (edge or "").strip()
    if not edge:
        raise ValueError(tr("click a model edge in the view"))  # D4: the Edge box is a pick box, not typed
    params = {"view": view, "edge": edge, "kind": values["kind"]}
    params.update(_ext().dimension_extras(values))
    return with_name(params, values)


def dimension_font(values, default_font, default_size):
    """PLAN-034 item 11: the view properties the Drawing Dimension panel's Font and Size set on the new dimension
    (pure): ``{"Font": ..., "Fontsize": ...}`` with only what differs from what a new dimension gets anyway."""
    out = {}
    font = str(values.get("font") or "").strip()
    if font and font != str(default_font or ""):
        out["Font"] = font
    size = float(getattr(values.get("font_size"), "value", values.get("font_size")) or 0.0)
    if size > 0.0 and abs(size - float(default_size or 0.0)) > 1e-9:
        out["Fontsize"] = size
    return out


def font_choices(families, default_font):
    """The Font choices (pure): the installed families, with the default first when it is not among them."""
    families = tuple(dict.fromkeys(str(f) for f in families if str(f).strip()))
    return families if default_font in families else (str(default_font),) + families


def created_dimension(result):
    """The name of the dimension a DRAWING.DIMENSION result made, or None (pure)."""
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", None) == "drawing_dimension":
            return (getattr(artifact, "payload", None) or {}).get("dimension") or None
    return None


def _dimension_font_defaults():  # pragma: no cover - GUI
    """(font, size in mm) a new dimension gets: the drawing preferences ``ViewProviderDimension`` reads."""
    import FoamApp  # noqa: PLC0415

    group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/TechDraw")
    return (group.GetGroup("Labels").GetString("LabelFont", "osifont"),
            group.GetGroup("Dimensions").GetFloat("FontSize", 5.0))


def _ext():
    try:
        from . import drawing_panels_ext
    except ImportError:
        import drawing_panels_ext  # type: ignore[no-redef]
    return drawing_panels_ext


def open_panel(key, kind=None):  # pragma: no cover - GUI
    return _ext().open_panel(key, kind)


def pdf_params(values, sheet):
    if not sheet:
        raise ValueError(tr("create a drawing sheet first"))
    path = str(values.get("path") or "").strip()
    if not path:
        raise ValueError(tr("choose an output file"))
    if not path.lower().endswith(".pdf"):
        path += ".pdf"
    return {"sheet": sheet, "path": path, "overwrite": bool(values.get("overwrite", False))}


def section_params(values, base):
    if not base:
        raise ValueError(tr("create a drawing view first"))
    params = {"base": base, "axis": values["axis"], "side": values["side"]}
    kind = values.get("kind", "planar")
    if kind != "planar":
        params["kind"] = kind
    if kind == "half":
        params["half"] = values.get("half", "right")
    if kind in ("offset", "aligned"):
        points = section_point_texts(values.get("points"))
        if len(points) < 2:
            raise ValueError(tr("a %s section needs the cutting-line points: type model points as x:y:z such as "
                                "10:0:5, 10:30:5, 40:30:5") % kind)
        if any(len(point.split(":")) != 3 for point in points):
            raise ValueError(tr("write each cutting-line point as x:y:z in model mm, for example 10:0:5"))
        try:
            params["points"] = [[_length(list_number(n)) for n in point.split(":")] for point in points]
        except ValueError:
            raise ValueError(tr("write each cutting-line point as x:y:z in model mm, for example 10:0:5")) from None
    if values.get("use_offset"):
        params["offset"] = _length(values["offset"])
    gap = values.get("gap")
    if gap is not None:
        params["gap"] = _length(gap)
    return with_name(params, values)


def section_point_texts(text):
    """The x:y:z of each cutting-line point. A comma between two points separates them; after a semicolon has done so,
    it is the decimal sign: 10,5:0:5; 10,5:30:5 (F-14-1)."""
    chunks = [chunk.strip() for chunk in str(text or "").split(";")]
    points = [p for c in chunks for p in ([c] if len(chunks) > 1 and c.count(":") == 2 else c.split(","))]
    return [p.strip() for p in points if p.strip()]


def section_point_text(point):
    """A cutting-line point picked on the sheet as the panel writes it: model x:y:z in mm (BUG-2793)."""
    return ":".join("%g" % round(float(c), 3) for c in point)


def detail_params(values, base, at=None):
    if not base:
        raise ValueError(tr("create a drawing view first"))
    radius = _length(values["radius"])
    if not radius.value > 0:
        raise ValueError(tr("the detail radius must be greater than zero"))
    centre = [_length(values[k]) for k in ("at_x", "at_y", "at_z")]
    params = {"base": base, "at": centre, "radius": radius, "magnification": float(values["magnification"])}
    return with_place(params, values, at)


def bom_params(values, sheet, assembly, at=None):
    """``at``: the sheet point (mm) a click placed the table at (PLAN-021 A5-25); absent: bottom right."""
    if not sheet:
        raise ValueError(tr("create a drawing sheet first"))
    if not assembly:
        raise ValueError(tr("create an assembly first"))
    params = {"sheet": sheet, "assembly": assembly}
    return with_place(params, values, at)


def picked_part(selected, parts):
    """The first selected object that is a BOM part, else "" (pure; A5-25: the balloon's part from a pick)."""
    return next((name for name in selected if name in parts), "")


def auto_balloon_params(values):
    """(operation, params) of the balloon form's "Balloon all parts" button (PLAN-021 A5-25; pure)."""
    return "DRAWING.BALLOON.AUTO", {"view": values["view"], "bom": values["bom"]}


def balloon_params(values, bom, view, at=None):
    """``at``: the sheet point (mm) a click placed the balloon at (PLAN-021 A5-25); absent: beside the part."""
    if not bom:
        raise ValueError(tr("add a bill of materials first"))
    if not view:
        raise ValueError(tr("create a drawing view first"))
    part = str(values.get("part") or "").strip()
    item = int(values.get("item") or 0)
    if not part and item <= 0:
        raise ValueError(tr("type the part, or an item number from the table"))
    params = {"bom": bom, "view": view}
    if part:
        params["part"] = part
    else:
        params["item"] = item
    return with_place(params, values, at)


def dxf_params(values, sheet):
    if not sheet:
        raise ValueError(tr("create a drawing sheet first"))
    path = str(values.get("path") or "").strip()
    if not path:
        raise ValueError(tr("choose an output file"))
    if not path.lower().endswith(".dxf"):
        path += ".dxf"
    return {"sheet": sheet, "path": path, "overwrite": bool(values.get("overwrite", False))}


def scale_choices():
    return (NO_SCALE,) + tuple(M.scale_text(s) for s in M.STANDARD_SCALES)


def scale_value(text):
    """'1:2' -> 0.5, '2:1' -> 2.0, 'auto' -> 'auto'."""
    text = str(text)
    if text == NO_SCALE:
        return NO_SCALE
    left, _, right = text.partition(":")
    return float(left) / float(right)


# ------------------------------------------------------------------ document queries (GUI)


def _objects(document, type_id):  # pragma: no cover - GUI
    return [o.Name for o in document.Objects if o.TypeId == type_id]


def _selected_solids(document):  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    picked = [o.Name for o in FoamGui.Selection.getSelection()
              if hasattr(o, "Shape") and getattr(o.Shape, "Solids", None)]
    if picked:
        return picked
    return drawable_solids(document.Objects)


def drawable_solids(objects) -> list[str]:
    """With nothing picked, the top-level solids: those no other model object uses. A drawing view that already
    shows a solid does not count as a user (BUG-3388: a second Make Drawing found no solid once a view existed)."""
    def model_users(o):
        return [p for p in o.InList if not getattr(p, "TypeId", "").startswith("TechDraw")]

    return [o.Name for o in objects
            if hasattr(o, "Shape") and o.Shape.Solids and not o.TypeId.startswith("TechDraw") and not model_users(o)]


def picked_sources(picks) -> list[str]:
    """BUG-3393: the object names of a Draw / Source pick box ("Obj" or "Obj.Sub"), in order, once each."""
    picks = (picks,) if isinstance(picks, str) else tuple(picks or ())
    out = []
    for ref in picks:
        name = str(ref).strip().partition(".")[0]
        if name and name not in out:
            out.append(name)
    return out


def split_assemblies(document, names):  # pragma: no cover - GUI
    """BUG-1820: (assembly names, other names) of picked objects; an assembly is drawn through ``assembly=``."""
    from foamcad.cad.assembly_export import is_assembly  # noqa: PLC0415

    assemblies = [n for n in names if is_assembly(document.getObject(n))]
    return assemblies, [n for n in names if n not in assemblies]


def _selected_edge():  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    for item in FoamGui.Selection.getSelectionEx():
        for sub in item.SubElementNames:
            if sub.startswith("Edge") and sub[4:].isdigit():
                return "%s.%s" % (item.Object.Name, sub)
    return ""


def _selected_view(views):  # pragma: no cover - GUI
    """A5-21: the drawing view picked on the sheet (or in the tree), if one of *views* is selected."""
    import FoamGui  # noqa: PLC0415

    for item in FoamGui.Selection.getSelectionEx("", 0):
        if item.ObjectName in views:
            return item.ObjectName
    return None


def _view_of(document, ref):  # pragma: no cover - GUI
    """The drawing view a sheet pick (``View001.Edge3``) was made in; None for a model reference."""
    from foamcad.drawing.sheet_refs import parse_sheet_ref  # noqa: PLC0415

    parsed = parse_sheet_ref(ref)
    obj = document.getObject(parsed[0]) if parsed else None
    return obj.Name if obj is not None and str(obj.TypeId).startswith("TechDraw::DrawView") else None


def _document(name):  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    from .statusbar import user_error  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    if document is None:
        user_error(tr("[FoamCAD] %s: open or create a document first\n") % name)
    return document


def report_invalid(title, exc):  # pragma: no cover - GUI
    """C2-host: a panel's own validation failure is explained beside the form and blocks Done until a value changes.

    Falls back to the console + status bar notice when no Options form is open.
    """
    text = "%s: %s" % (title, exc)
    import FoamGui  # noqa: PLC0415
    from PySide import QtWidgets  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions") if window is not None else None
    invalid = getattr(dock, "_foamcad_set_invalid", None) if dock is not None and dock.isVisible() else None
    if invalid is not None:
        invalid(text)
        return
    from .statusbar import user_error  # noqa: PLC0415

    user_error("[FoamCAD] %s\n" % text)


def save_filter(ext):
    """The Save dialog filter of an export extension (``.pdf`` -> ``PDF (*.pdf)``)."""
    return "%s (*%s)" % (ext[1:].upper(), ext)


def save_header(ext, field="path"):  # pragma: no cover - GUI
    """PLAN-021 A5-24: a "Save as…" button above an export form; it writes the chosen file into ``field``."""

    def header(body):
        import os  # noqa: PLC0415

        from PySide6 import QtWidgets  # noqa: PLC0415

        from .options_host import file_dialog  # noqa: PLC0415

        button = QtWidgets.QPushButton(tr("Save as…"), body)
        button.setObjectName("FoamCADDrawingSaveAs")
        button.setToolTip(tr("Choose the output file in a Save dialog"))

        def browse():
            dock = button.parent()
            while dock is not None and not hasattr(dock, "_foamcad_fields"):
                dock = dock.parent()
            if dock is None:
                return
            widget = dock._foamcad_fields[field][0]
            path = file_dialog("save", dock, tr("Export drawing"), save_filter(ext), key="drawing",
                               name=widget.text())  # M7 D-B076-3: the File box's folder, not the last one
            if path:
                widget.setText(path)

        button.clicked.connect(browse)
        return button

    return header


def _panel(tool_id, title, fields, op, build, instructions, after=None, header=None, prompt=""):  # pragma: no cover - GUI
    from .commands import invoke  # noqa: PLC0415
    from .options_host import show_options  # noqa: PLC0415

    def apply(values):
        try:
            params = build(values)
        except ValueError as exc:
            report_invalid(title, exc)
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())
        # PLAN-019 P7-DRW: hidden-line removal needs a pool worker in the GUI process (it never waits here), so
        # the apply is scheduled; the options dock keeps the tool open until the worker has finished.
        return invoke(op, then=after or (lambda _result: None), **params)

    dock = show_options(tool_id, title, fields, apply, instructions=instructions, header=header, prompt=prompt)
    if dock is not None:
        dock._foamcad_reread = reread_command(tool_id)  # BUG-4705: Done after an Undo reads the sheet again
        dock._foamcad_own_target = True  # Sheet / View fields are the target: a view picked on the sheet is not
    return dock


def reread_command(tool_id) -> str:
    """BUG-4705: the command that opens a drawing panel again (each only opens its panel), or "" when the panel
    has none of its own (New Drawing Sheet's tool id is not its command's name)."""
    from .commands_drawing import COMMANDS  # noqa: PLC0415

    name = "FoamCAD_" + str(tool_id or "")
    return name if name in COMMANDS else ""


def _need(names, what, title):  # pragma: no cover - GUI
    from .statusbar import user_error  # noqa: PLC0415

    if not names:
        user_error(tr("[FoamCAD] %s: there is no %s in this document yet\n") % (title, what))
        return False
    return True


# ------------------------------------------------------------------ panels (GUI)


def _name_field():  # pragma: no cover - GUI
    """BUG-2865: the object name every drawing panel that makes a named item offers (empty: automatic)."""
    from .options_host import OptionField  # noqa: PLC0415

    return OptionField("name", "Name", "text", "", group="Advanced", remember=False,
                       help="Name of the new drawing object; empty gives an automatic name")


def _xy_fields():  # pragma: no cover - GUI
    """BUG-2865 / BUG-2791 / BUG-2792: where the item goes on the sheet; a click on empty sheet fills them and places
    it. Both 0: the operation places it."""
    from .options_host import OptionField  # noqa: PLC0415

    return (OptionField("x", "Position X on sheet (0 = automatic)", "length", 0.0, minimum=0.0, maximum=10000.0,
                        remember=False, help="Sheet mm from the left edge; a click on the sheet fills X and Y and "
                                             "places it there"),
            OptionField("y", "Position Y on sheet (0 = automatic)", "length", 0.0, minimum=0.0, maximum=10000.0,
                        remember=False, help="Sheet mm from the bottom edge"))


def _set_fields(dock, fields, values):  # pragma: no cover - GUI
    """Show ``values`` ({field: raw}) in the open form; False when the form is gone."""
    from .options_host import _set_raw  # noqa: PLC0415

    by_name = {f.name: f for f in fields}
    try:
        for name, raw in values.items():
            _set_raw(by_name[name], dock._foamcad_fields[name], raw)
    except (RuntimeError, AttributeError, KeyError):  # the form closed
        return False
    return True


def _alive(dock):  # pragma: no cover - GUI
    try:
        return dock is not None and dock.isVisible()
    except RuntimeError:  # deleted with the panel
        return False


def _apply_when_free(dock, prepare=None, tries=40):  # pragma: no cover - GUI
    """BUG-3151: a sheet click that commits while the previous commit is still running was dropped by the form
    (it refuses a second apply until the first has finished); it now waits for that commit, then runs
    ``prepare()`` (the click's place goes into the form) and applies."""
    from PySide6 import QtCore  # noqa: PLC0415

    if not _alive(dock):
        return
    receipt = getattr(dock, "_foamcad_receipt", lambda: None)()
    if receipt is not None and not receipt.done and tries > 0:
        receipt.add_done_callback(lambda _r: QtCore.QTimer.singleShot(
            50, lambda: _apply_when_free(dock, prepare, tries - 1)))
        return
    if prepare is not None:
        prepare()
    dock._foamcad_apply()


def _view_geometry(document, name):  # pragma: no cover - GUI
    """Where part view *name* is on its sheet and how it maps the model: rect (sheet mm), centre, scale, the sources'
    box, view frame and rotation; None for a view with no part sources."""
    from foamcad.drawing import assembly_handlers as AH  # noqa: PLC0415
    from foamcad.drawing import handlers as HD  # noqa: PLC0415

    view = document.getObject(name) if name else None
    sources = [o for o in getattr(view, "Source", ()) or () if hasattr(o, "Shape") and not o.Shape.isNull()]
    if view is None or not sources:
        return None

    def num(v):
        return float(getattr(v, "Value", v))
    # a view shown through a crop window (DRAWING.VIEW.CROP) is drawn at the window's centre plus its own X / Y
    clip = next((o for o in getattr(view, "InList", ()) or () if o.TypeId == "TechDraw::DrawViewClip"), None)
    dx, dy = (num(clip.X), num(clip.Y)) if clip is not None else (0.0, 0.0)
    rect = AH._rect(view)
    return {"rect": (rect[0] + dx, rect[1] + dy, rect[2] + dx, rect[3] + dy),
            "xy": (num(view.X) + dx, num(view.Y) + dy), "scale": num(view.Scale),
            "box": HD._union_box(sources), "direction": HD._vec(view.Direction),
            "xdirection": HD._vec(view.XDirection), "rotation": num(getattr(view, "Rotation", 0.0))}


def _raise_drawing_tab():  # pragma: no cover - GUI
    """The sheet is made on the Drawing tab, so New Drawing Sheet brings that tab forward from any other."""
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtWidgets  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs") if window is not None else None
    select_ribbon_tab(tabs, "Drawing")


def open_new_sheet():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("New Drawing Sheet"))
    if document is None:
        return None
    _raise_drawing_tab()
    fields = (
        OptionField("template", "Template", "choice", sheet_default("template"), tuple(M.TEMPLATES),
                    help="Stock TechDraw sheet: paper size and border (a *_titleblock template adds the title block)"),
        OptionField("projection", "Projection", "choice", sheet_default("projection"),
                    (M.BY_TEMPLATE,) + tuple(M.PROJECTIONS),
                    help="by template: third angle on an ASME sheet, first angle (ISO) otherwise"),
        OptionField("name", "Name", "text", "Drawing"),
    )
    def after(result):  # D-B072-2: the new sheet opens in its tab, as Make Drawing's does (BUG-3703)
        if getattr(result, "succeeded", False):
            _ext().show_made_sheet(document, result)

    return _panel("DrawingSheet", tr("New Drawing Sheet"), fields, OP_SHEET, sheet_params,
                  tr("Adds a drawing sheet. Done adds one undo step, Esc cancels."),
                  prompt=tr("Choose the template, then Done."), after=after)


#: BUG-3393: the Title Block panel's sheet chooser (a key no template field uses: they are upper case)
TITLE_BLOCK_SHEET = "sheet"


def open_title_block(sheet=None):  # pragma: no cover - GUI
    """A5-30: one text field per editable field of the sheet template; part-linked ones are shown, not typed.
    BUG-3393: a Sheet chooser heads the form; choosing another sheet reopens the form on that sheet's fields."""
    import FoamGui  # noqa: PLC0415

    from .options_host import OptionField  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    document = _document(tr("Title Block"))
    if document is None:
        return None
    sheets = _objects(document, PAGE_TYPE)
    if not _need(sheets, tr("drawing sheet"), tr("Title Block")):
        return None
    if sheet not in sheets:
        sheet = sheets[-1]
        for obj in FoamGui.Selection.getSelection():
            pages = [obj] + list(getattr(obj, "InList", ()) or ())
            hit = [p.Name for p in pages if p.Name in sheets]
            if hit:
                sheet = hit[0]
                break
    page = document.getObject(sheet)
    editable = dict(getattr(getattr(page, "Template", None), "EditableTexts", None) or {})
    if not editable:
        user_error(tr("[FoamCAD] Title Block: the template of %s has no editable fields; make the sheet with a "
                   "*_titleblock template\n") % page.Label)
        return None
    fields = (OptionField(TITLE_BLOCK_SHEET, "Sheet", "choice", sheet, tuple(sheets), remember=False,
                          help="The sheet whose title block is filled; another sheet reopens the form on its "
                               "fields"),) + tuple(
        OptionField(field, field.replace("_", " ").capitalize(), "text", text, enabled=linked is None,
                    help=tr("filled from the part's %s on Refresh Drawing") % inline(
                        linked.replace("_", " ").capitalize()) if linked else tr("typed text"))
        for field, text, linked in title_block_rows(editable) if field != TITLE_BLOCK_SHEET)
    sent = {}

    def build(values):
        sent.clear()
        sent.update(title_block_params(sheet, values, editable))
        return dict(sent)

    dock = _panel("DrawingTitleBlock", tr("Title Block: {Label}").format(Label=page.Label), fields, OP_TITLEBLOCK,
                  build,
                  tr("Fields filled from the part (part number, revision, description, material) change on Refresh "
                  "Drawing. Done writes the typed fields in one undo step, Esc cancels."),
                  prompt=tr("Type the title-block fields, then Done."),
                  after=lambda result: _say_title_block_done(page.Label, sent, result))  # BUG-3659
    if dock is not None:
        from PySide6 import QtCore  # noqa: PLC0415

        chooser = dock._foamcad_fields[TITLE_BLOCK_SHEET][0]
        chooser.currentTextChanged.connect(
            lambda text: text != sheet and QtCore.QTimer.singleShot(0, lambda: open_title_block(text)))
    return dock


def open_base_view():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("Base View"))
    if document is None:
        return None
    sheets = _objects(document, PAGE_TYPE)
    if not _need(sheets, tr("drawing sheet"), tr("Base View")):
        return None
    assemblies, sources = split_assemblies(document, _selected_solids(document))
    if len(assemblies) > 1:
        from .statusbar import user_error  # noqa: PLC0415

        user_error(tr("[FoamCAD] Base View: %d assemblies are selected (%s); select one assembly, or the solids, "
                   "to draw\n") % (len(assemblies), ", ".join(assemblies)))
        return None
    assembly = assemblies[0] if assemblies else None
    fields = (
        OptionField("sheet", "Sheet", "choice", sheets[-1], tuple(sheets), remember=False),
        # BUG-3393: what is drawn, re-pickable while the panel is open (an assembly alone follows the assembly)
        OptionField("source", "Draw", "pick", tuple([assembly] if assembly else sources), kinds=("Body",),
                    remember=False, help="The solids, or one assembly, to draw: pick in the view or the tree; "
                                         "click a listed one to leave it out"),
        OptionField("direction", "View", "choice", "front", tuple(M.BASE_VIEWS), remember=False),
        OptionField("scale", "Scale", "choice", NO_SCALE, scale_choices(),
                    help="auto picks the largest standard scale that fits the sheet"),
        OptionField("hidden_lines", "Hidden lines", "bool", False, help="Draw hidden edges dashed"),
    ) + _xy_fields() + (_name_field(),)

    from .drawing_sheet_pick import SheetClicks, SheetGhost, ghost_frame  # noqa: PLC0415

    state = {"dock": None, "at": None}

    def frame():  # A5-23: where the view lands at the form's current values; None hides the ghost
        page = document.getObject(state["dock"]._foamcad_values()["sheet"]) if state["dock"] else None
        values = state["dock"]._foamcad_values() if page is not None else {}
        box = _sources_box(document, picked_sources(values.get("source"))) if page is not None else None
        if box is None or page is None or page.Template is None:
            return None
        sheet = tuple(float(getattr(v, "Value", v)) for v in (page.Template.Width, page.Template.Height))
        third = str(getattr(page, "ProjectionType", "")).lower().startswith("third")
        centre, size = ghost_frame(box, values["direction"], scale_value(values["scale"]), sheet,
                                   "third" if third else "first")
        try:
            centre = typed_xy(values) or centre  # BUG-2865: typed X / Y move the ghost there
        except ValueError:
            pass
        return centre, size

    def build(values):
        values = dict(values, scale=scale_value(values["scale"]))
        picked_assemblies, picked = split_assemblies(document, picked_sources(values.get("source")))
        if len(picked_assemblies) > 1:
            raise ValueError(tr("Draw: %d assemblies are picked (%s); keep one assembly, or the solids")
                             % (len(picked_assemblies), ", ".join(picked_assemblies)))
        return base_params(values, values["sheet"], picked, picked_assemblies[0] if picked_assemblies else None,
                           at=state["at"])

    def after(_result):  # the commit ended (2D.2); the next Done centres again unless the sheet is clicked
        state["at"] = None
        if _alive(state["dock"]):
            _set_fields(state["dock"], fields, {"x": (0.0, "mm"), "y": (0.0, "mm")})

    def on_place(point):  # PLAN-021 A5-21: a click on empty sheet puts the view's centre there and commits
        if not _alive(state["dock"]):
            clicks.stop()
            return

        def prepare():
            state["at"] = point
            _set_fields(state["dock"], fields, {"x": (float(point[0]), "mm"), "y": (float(point[1]), "mm")})
        _apply_when_free(state["dock"], prepare)

    if assembly:
        note = (tr("Draws assembly %s and follows it: configurations, replaced parts and added or removed "
                "occurrences update the view. ") % assembly)
    else:
        note = tr("Draws the selected solids (all solids when none selected). ")
    note += tr("Click on the sheet to place the view there, or Done to centre it. Each view is one undo step.")
    clicks = SheetClicks(on_place, whole=True)
    dock = _panel("DrawingBaseView", tr("Base View"), fields, OP_BASE, build, note,
                  prompt=tr("Choose the view, then click on the sheet to place it."), after=after)
    state["dock"] = dock
    if dock is not None:
        clicks.start()
        ghost = SheetGhost(frame)
        ghost.start()
        dock._foamcad_ghost = ghost  # the live check reads it
        dock.destroyed.connect(lambda *_a: (clicks.stop(), ghost.stop()))
    return dock


def _sources_box(document, names):  # pragma: no cover - GUI
    """(xmin, ymin, zmin, xmax, ymax, zmax) of the named objects' shapes, or None (A5-23: the ghost's size only)."""
    boxes = [document.getObject(n).Shape.BoundBox for n in names
             if document.getObject(n) is not None and hasattr(document.getObject(n), "Shape")
             and not document.getObject(n).Shape.isNull()]
    if not boxes:
        return None
    return (min(b.XMin for b in boxes), min(b.YMin for b in boxes), min(b.ZMin for b in boxes),
            max(b.XMax for b in boxes), max(b.YMax for b in boxes), max(b.ZMax for b in boxes))


def open_projected_view():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("Projected View"))
    if document is None:
        return None
    views = _objects(document, VIEW_TYPE)
    if not _need(views, tr("drawing view"), tr("Projected View")):
        return None
    fields = (
        OptionField("base", "From view", "choice", _default_view(document, views), tuple(views),
                    remember=False),  # A5-21
        OptionField("direction", "Direction", "choice", M.PROJECTED_VIEWS[0], tuple(M.PROJECTED_VIEWS),
                    help="Which neighbour; the sheet projection angle decides the side it is drawn on", remember=False),
        OptionField("gap", "Gap", "length", float(M.VIEW_GAP_MM), minimum=0.0, maximum=1000.0),
        _name_field(),
    )
    return _panel("DrawingProjectedView", tr("Projected View"), fields, OP_PROJECTED,
                  lambda v: projected_params(v, v["base"]),
                  tr("Adds a view projected from an existing view. Done adds one undo step."),
                  prompt=tr("Choose the view and the direction, then Done."))


def dimension_next_step(succeeded, alive):
    """BUG-4213: what the Dimension panel does after a commit: the picks of a panel that stays open are cleared, so
    the next dimension does not start from the old edge; a closed panel stays closed, after a sheet click too (OD-1:
    a single click places one); a failed commit changes nothing."""
    return "clear" if succeeded and alive else None


def sheet_window_to_raise(sheet_window, current, open_windows):
    """BUG-4315: the window to bring back after a Drawing Dimension commit (pure): the sheet window that was in front
    when the commit started, if another window came forward meanwhile and the sheet window is still open."""
    if sheet_window is None or sheet_window is current or sheet_window not in open_windows:
        return None
    return sheet_window


def _sheet_window():  # pragma: no cover - GUI
    """The MDI sub-window in front when it shows a drawing sheet, else None."""
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtWidgets  # noqa: PLC0415

    try:
        if FoamGui.activeView().getPage() is None:
            return None
    except Exception:  # noqa: BLE001 - no window, or not a drawing page
        return None
    from .input_context import current_tab  # noqa: PLC0415

    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    return current_tab(area) if area is not None else None


def _raise_sheet_window(sheet_window):  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtWidgets  # noqa: PLC0415

    from .input_context import current_tab  # noqa: PLC0415

    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    if area is None:
        return
    try:
        window = sheet_window_to_raise(sheet_window, current_tab(area), area.subWindowList())
        if window is not None:
            area.setActiveSubWindow(window)
    except RuntimeError:  # the sheet window closed meanwhile
        pass


def default_view(views, direction_of):
    """The view a drawing panel opens on when none is selected. BUG-4214: one that looks along an axis, not the
    isometric view (foreshortened edges, holes as ellipses). M7 D-B072-5 / D-B073-4 / D-B074-4: the first such
    view, the front view of a Make Drawing sheet, in every panel (it was the newest: Right, or Iso where no axis was
    tried). ``direction_of(view)`` gives its (x, y, z) view direction, None when unknown; unknown: the first view."""
    for view in views:
        d = direction_of(view)
        if d is not None and sum(1 for c in d if abs(float(c)) > 1e-9) == 1:
            return view
    return views[0]


def opening_measure(kind, direction):
    """F-8-7: what "default" measures for a distance in a view that looks along no axis of the model (an isometric
    view): the real distance; None: as the operation (what the view shows)."""
    turned = direction is not None and sum(1 for c in direction if abs(float(c)) > 1e-9) > 1
    return "true" if kind == "distance" and turned else None


def _default_view(document, views):  # pragma: no cover - GUI
    return _selected_view(views) or default_view(views, lambda v: getattr(document.getObject(v), "Direction", None))


def open_dimension():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("Drawing Dimension"))
    if document is None:
        return None
    views = _objects(document, VIEW_TYPE)
    if not _need(views, tr("drawing view"), tr("Drawing Dimension")):
        return None
    # PLAN-021 A5-20: the edges are picked (on the sheet or in the model); a click on the sheet that picks
    # nothing places the dimension there and commits it; the tool stays armed for the next one.
    from PySide import QtGui  # noqa: PLC0415

    from .drawing_sheet_pick import SheetClicks  # noqa: PLC0415
    from .options_host import _set_raw  # noqa: PLC0415

    default_font, default_size = _dimension_font_defaults()
    fields = (
        OptionField("view", "In view", "choice", _default_view(document, views), tuple(views),
                    help="Set by an edge picked on the sheet", remember=False),
        OptionField("edge", "Edge", "pick", _selected_edge(), kinds=("Edge",), limit=1,
                    help="Pick the edge on the sheet or in the model"),
        OptionField("edge2", "Second edge / vertex", "pick", "", kinds=("Edge", "Vertex"), limit=1,
                    help="Needed by distance and angle; also horizontal / vertical between two vertices"),
        OptionField("kind", "Kind", "choice", "auto", tuple(M.DIMENSION_KINDS),
                    help="auto: length for a line, diameter for a circle; horizontal / vertical / distance / angle"),
        OptionField("measure", "Measure", "choice", "default", ("default", "projected", "true"),
                    help="projected measures what the view shows, true the real distance or angle; default is true for "
                         "a distance in a turned view such as the isometric one, else projected"),
        OptionField("tol_plus", "Tolerance +", "length", 0.0, minimum=0.0, maximum=1000.0,
                    help="Upper deviation (0 = no tolerance); equal + and - print a symmetric tolerance"),
        OptionField("tol_minus", "Tolerance -", "length", 0.0, minimum=0.0, maximum=1000.0,
                    help="Lower deviation, a positive length"),
        # PLAN-034 item 11: until now only in Properties (the dimension's view properties Font and Fontsize)
        OptionField("font", "Font", "choice", default_font,
                    font_choices(QtGui.QFontDatabase.families(), default_font), remember=False,
                    help="Font of the dimension text"),
        OptionField("font_size", "Text size", "length", default_size, minimum=0.1, maximum=1000.0, remember=False,
                    help="Height of the dimension text on the sheet"),
    ) + _xy_fields() + (_name_field(),)
    state = {"dock": None, "xy": None, "clicked": False, "sheet": None, "font": {}}

    def alive():
        try:
            return state["dock"] is not None and state["dock"].isVisible()
        except RuntimeError:  # deleted with the panel
            return False

    def build(v):
        state["sheet"] = _sheet_window() or state["sheet"]  # BUG-4315: the sheet in front as the commit starts
        params = dimension_params(v, _view_of(document, v["edge"]) or v["view"], v["edge"])
        measure = opening_measure(params.get("kind"), getattr(document.getObject(params["view"]), "Direction", None))
        if measure and "measure" not in params:
            params["measure"] = measure
        state["font"] = dimension_font(v, default_font, default_size)
        return with_place(params, v, state["xy"])

    def after(result):  # the commit ended (2D.2); the next dimension starts empty, in this panel or a new one
        state["clicked"], state["xy"] = False, None
        if result is None or not getattr(result, "succeeded", False):
            return
        view = getattr(document.getObject(created_dimension(result) or ""), "ViewObject", None)
        for prop, value in state["font"].items() if view is not None else ():  # display only: no undo step of its own
            setattr(view, prop, value)
        from PySide6 import QtCore  # noqa: PLC0415

        # BUG-3123: decided on the next turn, once the panel has handled its own commit (with Keep tool open off it
        # closes after this callback ran, and the tool was left disarmed)
        QtCore.QTimer.singleShot(0, rearm)
        # BUG-4315: after Return the 3D view came forward over the sheet the dimension was placed on
        QtCore.QTimer.singleShot(0, lambda: _raise_sheet_window(state["sheet"]))

    def rearm():
        if dimension_next_step(True, alive()) is None:
            return
        import FoamGui  # noqa: PLC0415

        # BUG-4213: the dimensioned edge is still selected on the sheet, and the selection fed it back as the next pick
        FoamGui.Selection.clearSelection()
        state["dock"]._foamcad_drop_target()  # BUG-4424: or the form selects the dimensioned edge again
        by_name = {f.name: f for f in fields}
        for name in ("edge", "edge2"):
            _set_raw(by_name[name], state["dock"]._foamcad_fields[name], "")
        for name in ("x", "y"):
            _set_raw(by_name[name], state["dock"]._foamcad_fields[name], (0.0, "mm"))
        state["dock"]._foamcad_status.setText(tr("Dimension placed. Pick the next edge, then click to place it."))

    def on_place(point):
        if not alive():
            clicks.stop()
            return
        if not state["dock"]._foamcad_values().get("edge"):
            state["dock"]._foamcad_status.setText(tr("Pick the edge first; then click on the sheet to place it."))
            return

        def prepare():
            state["xy"], state["clicked"] = point, True
            _set_fields(state["dock"], fields, {"x": (float(point[0]), "mm"), "y": (float(point[1]), "mm")})
        _apply_when_free(state["dock"], prepare)

    clicks = SheetClicks(on_place)
    dock = _panel("DrawingDimension", tr("Drawing Dimension"), fields, OP_DIMENSION, build,
                  tr("Pick an edge on the sheet (or in the model), then click on the sheet where the dimension goes. "
                  "It follows the model; if the edge goes away it is flagged dangling. Each dimension is one "
                  "undo step."),
                  prompt=tr("Pick an edge, then click where the dimension goes."), after=after)
    state["dock"] = dock
    if dock is not None:
        clicks.start()
        dock.destroyed.connect(lambda *_a: clicks.stop())
        _follow_edge_view(dock, fields, document)
    return dock


def _follow_edge_view(dock, fields, document):  # pragma: no cover - GUI
    """M7 D-B073-6: In view shows the view of the edge picked on the sheet (the dimension goes there anyway)."""
    entry = (getattr(dock, "_foamcad_fields", None) or {}).get("edge")
    widget = entry[0] if isinstance(entry, (tuple, list)) else entry
    signal = getattr(widget, "textChanged", None)
    if signal is None:
        return

    def follow(*_args):
        try:
            values = dock._foamcad_values()
        except RuntimeError:  # the panel closed
            return
        picked = _view_of(document, values.get("edge") or "")
        if picked and picked != values.get("view"):
            _set_fields(dock, fields, {"view": picked})

    signal.connect(follow)


def _documents_folder() -> str:  # pragma: no cover - Qt
    from PySide import QtCore  # noqa: PLC0415

    return QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.DocumentsLocation)


def export_stem(document) -> str:
    """BUG-3001: the default file (without extension) for a drawing export of ``document``: beside its file; for a
    document never saved, the folder of the last file opened or saved (the core file dialog's FileOpenSavePath), else
    the Documents folder, named after the document. It was the home folder and "drawing"."""
    import os  # noqa: PLC0415
    import re  # noqa: PLC0415

    if document.FileName:
        return os.path.splitext(document.FileName)[0]
    from foamcad.support.project_files import models_folder  # noqa: PLC0415

    folder = models_folder()  # PLAN-032 E
    try:
        import FoamApp  # noqa: PLC0415

        folder = folder or FoamApp.ParamGet("User parameter:BaseApp/Preferences/General").GetString(
            "FileOpenSavePath", "")
    except Exception:  # noqa: BLE001 - no preference store
        pass
    if not folder or not os.path.isdir(folder):
        folder = _documents_folder() or os.path.expanduser("~")
    name = re.sub(r'[<>:"/\\|?*]', "_", str(getattr(document, "Label", "") or "")).strip() or "drawing"
    return os.path.join(folder, name)


def open_export_pdf():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("Export PDF"))
    if document is None:
        return None
    sheets = _objects(document, PAGE_TYPE)
    if not _need(sheets, tr("drawing sheet"), tr("Export PDF")):
        return None
    start = export_stem(document)
    fields = (
        OptionField("sheet", "Sheet", "choice", sheets[-1], tuple(sheets), remember=False),
        OptionField("path", "File", "text", start + ".pdf"),
        OptionField("overwrite", "Overwrite", "bool", False, help="Replace an existing file"),
    )
    return _panel("DrawingExportPdf", tr("Export Drawing PDF"), fields, OP_PDF,
                  lambda v: pdf_params(v, v["sheet"]),
                  tr("Writes the sheet to a one-page PDF. Done runs the export, Esc cancels."),
                  prompt=tr("Choose the sheet and the PDF file, then Done."), header=save_header(".pdf"))


def open_section():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("Section View"))
    if document is None:
        return None
    views = _objects(document, VIEW_TYPE)
    if not _need(views, tr("drawing view"), tr("Section View")):
        return None
    fields = (
        OptionField("base", "From view", "choice", _default_view(document, views), tuple(views),
                    remember=False),  # A5-21
        OptionField("kind", "Section", "choice", "planar", ("planar", "offset", "half", "aligned"),
                    help="planar: one plane; offset / aligned: a stepped cutting line (points); half: one half cut"),
        OptionField("half", "Half (half section)", "choice", "right", ("left", "right"), remember=False),
        OptionField("points", "Cutting line (offset / aligned)", "text", "",
                    help="Model points x:y:z in mm the cutting line bends through, e.g. 10:0:5, 10:30:5, 40:30:5"),
        OptionField("axis", "Cut perpendicular to", "choice", "x", ("x", "y", "z"), remember=False),  # M7 D-B073-4: as the op
        OptionField("side", "Look from", "choice", "+", ("+", "-"),
                    help="+ looks from the positive side; the material between you and the plane is removed",
                    remember=False),
        OptionField("use_offset", "Set offset", "bool", False, help="Off: cut through the middle of the model"),
        OptionField("offset", "Offset", "length", 0.0, minimum=-100000.0, maximum=100000.0,
                    help="Model coordinate of the plane along the axis"),
        OptionField("gap", "Gap", "length", float(M.VIEW_GAP_MM), minimum=0.0, maximum=1000.0),
        _name_field(),
    )
    from .drawing_sheet_pick import SheetClicks, SheetMarks, inside, model_to_sheet, sheet_to_model  # noqa: PLC0415

    state = {"dock": None}

    def points_of(values):
        out = []
        for text in section_point_texts(values.get("points")):
            try:
                xyz = [list_number(n) for n in text.split(":")]
            except ValueError:
                continue
            if len(xyz) == 3:
                out.append(xyz)
        return out

    def on_place(point):  # BUG-2793: a click on the base view adds a cutting-line point; on empty sheet commits
        if not _alive(state["dock"]):
            clicks.stop()
            marks.stop()
            return
        values = state["dock"]._foamcad_values()
        geo = _view_geometry(document, values["base"])
        if geo is not None and inside(geo["rect"], point):
            if values.get("kind") not in ("offset", "aligned"):
                return  # a planar / half section takes no points: the click only selects
            model = sheet_to_model(point, geo["xy"], geo["scale"], geo["box"], geo["direction"], geo["xdirection"],
                                   geo["rotation"])
            text = str(values.get("points") or "").strip()
            text = (text + ", " if text else "") + section_point_text(model)
            _set_fields(state["dock"], fields, {"points": text})
            state["dock"]._foamcad_status.setText(
                tr("Cutting-line point %d added. Click the next bend on the view; Done or a click on empty sheet "
                   "makes the section.") % len(points_of({"points": text})))
            return
        _apply_when_free(state["dock"])

    def lines():
        values = state["dock"]._foamcad_values()
        geo = _view_geometry(document, values["base"])
        if geo is None or values.get("kind") not in ("offset", "aligned"):
            return []
        drawn = [model_to_sheet(p, geo["xy"], geo["scale"], geo["box"], geo["direction"], geo["xdirection"],
                                geo["rotation"]) for p in points_of(values)]
        return [("line", tuple(drawn))] if len(drawn) >= 2 else [("circle", drawn[0], 1.0)] if drawn else []

    def fit_axis(*_args):
        """F-8-10: a half section bends in the plane of the view, so it is not cut across the view's own direction."""
        try:
            values = state["dock"]._foamcad_values()
            look = document.getObject(values["base"]).Direction
            if values["kind"] == "half" and abs(look["xyz".index(values["axis"])]) > 1e-9:
                axis = next((a for a, c in zip("xyz", look) if abs(c) <= 1e-9), None)
                if axis is not None:
                    _set_fields(state["dock"], fields, {"axis": axis})
        except (RuntimeError, AttributeError):  # the form closed, or the view is gone
            pass

    def after(result):  # the next section starts with a new cutting line
        if getattr(result, "succeeded", False) and _alive(state["dock"]):
            _set_fields(state["dock"], fields, {"points": ""})

    clicks = SheetClicks(on_place, picks=True)
    marks = SheetMarks(lines)
    dock = _panel("DrawingSection", tr("Section View"), fields, OP_SECTION,
                  lambda v: section_params(v, v["base"]),
                  tr("Cuts the view with a plane. For an offset or aligned section click the cutting line's bends on "
                  "the view. Done or a click on empty sheet adds one undo step, Esc cancels."),
                  prompt=tr("Set the plane; Done or an empty-sheet click adds it beside the view."),
                  after=after)  # M7 D-B073-2: the click does not set the place
    state["dock"] = dock
    if dock is not None:
        clicks.start()
        marks.start()
        dock._foamcad_marks = marks  # the live check reads it
        dock.destroyed.connect(lambda *_a: (clicks.stop(), marks.stop()))
        for name in ("kind", "base"):
            dock._foamcad_fields[name][0].currentIndexChanged.connect(fit_axis)
    return dock


def open_detail():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("Detail View"))
    if document is None:
        return None
    views = _objects(document, VIEW_TYPE)
    if not _need(views, tr("drawing view"), tr("Detail View")):
        return None
    fields = (
        OptionField("base", "From view", "choice", _default_view(document, views), tuple(views),
                    remember=False),  # A5-21
        OptionField("at_x", "Centre X", "length", 0.0, minimum=-100000.0, maximum=100000.0),
        OptionField("at_y", "Centre Y", "length", 0.0, minimum=-100000.0, maximum=100000.0),
        OptionField("at_z", "Centre Z", "length", 0.0, minimum=-100000.0, maximum=100000.0),
        OptionField("radius", "Radius", "length", 10.0, minimum=0.001, maximum=100000.0),
        OptionField("magnification", "Magnification", "number", 4.0, minimum=0.01, maximum=1000.0,
                    help="Detail scale relative to the base view"),
    ) + _xy_fields() + (_name_field(),)
    from .drawing_sheet_pick import SheetClicks, SheetMarks, inside, model_to_sheet, sheet_to_model  # noqa: PLC0415

    state = {"dock": None, "at": None}

    def number(value):
        return float(getattr(value, "value", value) or 0.0)

    def on_place(point):  # BUG-2791: a click on the base view is the centre; a click on empty sheet places it
        if not _alive(state["dock"]):
            clicks.stop()
            marks.stop()
            return
        geo = _view_geometry(document, state["dock"]._foamcad_values()["base"])
        if geo is not None and inside(geo["rect"], point):
            centre = sheet_to_model(point, geo["xy"], geo["scale"], geo["box"], geo["direction"], geo["xdirection"],
                                    geo["rotation"])
            _set_fields(state["dock"], fields, {k: (float(c), "mm") for k, c in zip(("at_x", "at_y", "at_z"), centre)})
            state["dock"]._foamcad_status.setText(
                tr("Detail centre set. Click on empty sheet where the detail goes, or Done to put it beside the view."))
            return

        def prepare():
            state["at"] = point
            _set_fields(state["dock"], fields, {"x": (float(point[0]), "mm"), "y": (float(point[1]), "mm")})
        _apply_when_free(state["dock"], prepare)

    def circle():
        values = state["dock"]._foamcad_values()
        geo = _view_geometry(document, values["base"])
        if geo is None or not number(values["radius"]) > 0:
            return []
        centre = [number(values[k]) for k in ("at_x", "at_y", "at_z")]
        at = model_to_sheet(centre, geo["xy"], geo["scale"], geo["box"], geo["direction"], geo["xdirection"],
                            geo["rotation"])
        return [("circle", at, number(values["radius"]) * geo["scale"])]

    def after(_result):  # the next detail is placed by its own click (or beside the view)
        state["at"] = None
        if _alive(state["dock"]):
            _set_fields(state["dock"], fields, {"x": (0.0, "mm"), "y": (0.0, "mm")})

    clicks = SheetClicks(on_place, picks=True)
    marks = SheetMarks(circle)
    dock = _panel("DrawingDetail", tr("Detail View"), fields, OP_DETAIL,
                  lambda v: detail_params(v, v["base"], at=state["at"]),
                  tr("Click the centre of the detail on the view (the circle shows what is magnified), then click on "
                  "empty sheet where the detail goes. Done puts it beside the view. Each detail is one undo step, "
                  "Esc cancels."),
                  prompt=tr("Click the detail's centre on the view, then where it goes."), after=after)
    state["dock"] = dock
    if dock is not None:
        clicks.start()
        marks.start()
        dock._foamcad_marks = marks  # the live check reads it
        dock.destroyed.connect(lambda *_a: (clicks.stop(), marks.stop()))
    return dock


def open_bom():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("Bill of Materials"))
    if document is None:
        return None
    sheets = _objects(document, PAGE_TYPE)
    assemblies = _objects(document, ASSEMBLY_TYPE)
    if not _need(sheets, tr("drawing sheet"), tr("Bill of Materials")) or \
            not _need(assemblies, tr("assembly"), tr("Bill of Materials")):
        return None
    fields = (
        OptionField("sheet", "Sheet", "choice", sheets[-1], tuple(sheets), remember=False),
        OptionField("assembly", "Assembly", "choice", assemblies[-1], tuple(assemblies),
                    help="One row per part with its quantity; the active configuration decides what counts",
                    remember=False),
    ) + _xy_fields() + (_name_field(),)
    return _clicked_panel("DrawingBom", tr("Bill of Materials"), fields, OP_BOM,
                          lambda v, at: bom_params(v, v["sheet"], v["assembly"], at=at),
                          tr("Adds a BOM table: click on the sheet where it goes, or Done for the bottom right corner. "
                          "Each table is one undo step, Esc cancels."),
                          prompt=tr("Click on the sheet where the table goes, or Done."))


def open_balloon():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("Balloon"))
    if document is None:
        return None
    views = _objects(document, VIEW_TYPE)
    boms = [o.Name for o in document.Objects if "FcBomRows" in o.PropertiesList]
    if not _need(views, tr("drawing view"), tr("Balloon")) or not _need(boms, tr("bill of materials"), tr("Balloon")):
        return None
    import FoamGui  # noqa: PLC0415
    from foamcad.drawing import bom as BOM  # noqa: PLC0415

    parts = {r.get("source_object") for r in BOM.rows_from_json(document.getObject(boms[-1]).FcBomRows)}
    part = picked_part([o.Name for o in FoamGui.Selection.getSelection()], parts)  # A5-25: a picked part
    fields = (
        OptionField("bom", "BOM", "choice", boms[-1], tuple(boms), remember=False),
        OptionField("view", "In view", "choice", _default_view(document, views), tuple(views), remember=False),
        OptionField("part", "Part", "text", part, help="Part name or label (the part selected in the tree when "
                                                       "the tool opened); the balloon follows the part"),
        OptionField("item", "Or item number", "int", 0, minimum=0, maximum=9999,
                    help="Used when no part is typed"),
    ) + _xy_fields() + (_name_field(),)
    return _clicked_panel("DrawingBalloon", tr("Balloon"), fields, OP_BALLOON,
                          lambda v, at: balloon_params(v, v["bom"], v["view"], at=at),
                          tr("Adds a balloon showing the part's item number: click on the sheet where it goes, or "
                          "Done to put it beside the part. Each balloon is one undo step, Esc cancels. Balloon all "
                          "parts adds one to every drawn part that has none, in one undo step."),
                          prompt=tr("Click on the sheet where the balloon goes, or Done."),
                          header=auto_balloon_header())


def auto_balloon_header():  # pragma: no cover - GUI
    """A "Balloon all parts" button above the balloon form: DRAWING.BALLOON.AUTO on the form's view and BOM."""

    def header(body):
        from PySide6 import QtWidgets  # noqa: PLC0415

        from .commands import invoke  # noqa: PLC0415

        button = QtWidgets.QPushButton(tr("Balloon all parts"), body)
        button.setObjectName("FoamCADBalloonAuto")
        button.setToolTip(tr("One balloon on every BOM part drawn in the view that has none yet (one undo step)"))

        def run():
            dock = button.parent()
            while dock is not None and not hasattr(dock, "_foamcad_fields"):
                dock = dock.parent()
            if dock is None:
                return
            op, params = auto_balloon_params(dock._foamcad_values())
            button.setEnabled(False)

            def done(result):
                try:
                    button.setEnabled(True)
                    ok = bool(getattr(result, "succeeded", False))
                    if ok and callable(getattr(dock, "_foamcad_rebase", None)):
                        dock._foamcad_rebase(own=True)  # M7 D-B075-8: its own commit is not "the model changed"
                    dock._foamcad_status.setText(tr("Balloons added (one undo step).") if ok
                                                 else getattr(result, "message", "") or tr("No balloon added."))
                except RuntimeError:  # the form closed meanwhile
                    pass

            invoke(op, then=done, **params)

        button.clicked.connect(run)
        return button

    return header


def _clicked_panel(tool_id, title, fields, op, build, instructions, header=None, prompt=""):  # pragma: no cover - GUI
    """A drawing panel whose item a click on empty sheet places and commits (PLAN-021 A5-25, as A5-21's base
    view); Done places it where the operation chooses. ``build(values, at)``, ``at`` the clicked sheet point."""
    from .drawing_sheet_pick import SheetClicks  # noqa: PLC0415

    state = {"at": None, "dock": None}

    def on_place(point):
        if not _alive(state["dock"]):
            clicks.stop()
            return

        def prepare():
            state["at"] = point
            _set_fields(state["dock"], fields, {"x": (float(point[0]), "mm"), "y": (float(point[1]), "mm")})
        _apply_when_free(state["dock"], prepare)

    def after(_result):  # the next Done uses the operation's own place again
        state["at"] = None
        if _alive(state["dock"]):
            _set_fields(state["dock"], fields, {"x": (0.0, "mm"), "y": (0.0, "mm")})

    clicks = SheetClicks(on_place, whole=True)
    dock = _panel(tool_id, title, fields, op, lambda v: build(v, state["at"]), instructions, after=after,
                  header=header, prompt=prompt)
    state["dock"] = dock
    if dock is not None:
        clicks.start()
        dock.destroyed.connect(lambda *_a: clicks.stop())
    return dock


def open_export_dxf():  # pragma: no cover - GUI
    from .options_host import OptionField  # noqa: PLC0415

    document = _document(tr("Export DXF"))
    if document is None:
        return None
    sheets = _objects(document, PAGE_TYPE)
    if not _need(sheets, tr("drawing sheet"), tr("Export DXF")):
        return None
    start = export_stem(document)
    fields = (
        OptionField("sheet", "Sheet", "choice", sheets[-1], tuple(sheets), remember=False),
        OptionField("path", "File", "text", start + ".dxf"),
        OptionField("overwrite", "Overwrite", "bool", False, help="Replace an existing file"),
    )
    return _panel("DrawingExportDxf", tr("Export Drawing DXF"), fields, OP_DXF,
                  lambda v: dxf_params(v, v["sheet"]),
                  tr("Writes the sheet to a DXF. Done runs the export, Esc cancels."),
                  prompt=tr("Choose the sheet and the DXF file, then Done."), header=save_header(".dxf"))


# ------------------------------------------------------------------ edit after creation (PLAN-021 A5-27 / A5-35)

#: Property type -> form field kind, for the types CAD.FEATURE.SET edits (a constrained float such as a view's
#: Scale is refused there when the constraint would clamp the value).
EDIT_KINDS = {"App::PropertyLength": "length", "App::PropertyDistance": "length", "App::PropertyAngle": "angle",
              "App::PropertyFloat": "number", "App::PropertyFloatConstraint": "number",
              "App::PropertyInteger": "int", "App::PropertyBool": "bool"}
#: What a drawing item's edit form offers: its place on the sheet and, for a view, its rotation.
DRAWING_EDIT = ("X", "Y", "Rotation", "Scale")  # i18n-ok: property names (model data)
#: What a BIM element's edit form offers, where the element has it.
BIM_EDIT = ("Length", "Width", "Height", "Thickness", "Offset", "Elevation")


def editable_properties(types, names):
    """[(property, field kind)] of ``names`` that ``types`` ({property: type id}) has in an editable type (pure)."""
    return [(name, EDIT_KINDS[types[name]]) for name in names if types.get(name) in EDIT_KINDS]


def drawing_editable(type_id):
    """A sheet item the drawing edit form moves (pure): views, dimensions, balloons, tables; not the page, and
    not a projection group's items (the group places them)."""
    return (type_id.startswith("TechDraw::DrawView") or type_id == "TechDraw::DrawProjGroup") \
        and type_id != "TechDraw::DrawProjGroupItem"


def open_property_edit(obj, names, what):  # pragma: no cover - GUI
    """The edit form of a committed drawing item or BIM element: its editable ``names`` with their values; Done
    commits the changed ones as one CAD.BATCH of CAD.FEATURE.SET (one undo step), Esc keeps them."""
    from . import feature_edit as FE  # noqa: PLC0415
    from .feature_edit import edit_fields  # noqa: PLC0415
    from .options_host import OptionField, show_options  # noqa: PLC0415

    types = {name: obj.getTypeIdOfProperty(name) for name in obj.PropertiesList}
    rows = editable_properties(types, names)
    if not rows:
        report_invalid(tr("Edit {Label}").format(
                           Label=obj.Label), ValueError(tr("%s has nothing this form edits") % obj.Label))
        return None

    def current(name, kind):
        value = getattr(obj, name)
        return float(getattr(value, "Value", value)) if kind in ("length", "angle", "number") else value

    fields = tuple(OptionField(name, name, kind, current(name, kind),
                               **({"minimum": -1.0e6, "maximum": 1.0e6} if kind != "bool" else {}))
                   for name, kind in rows)

    def apply(values):
        changed = [(name, FE._as_param(kind, values[name])) for name, kind in rows
                   if name in values and not FE._same(kind, current(name, kind), values[name])]
        return FE.batch_set(obj, changed)

    return show_options("FeatureEdit", tr("Edit {Label}").format(Label=obj.Label), edit_fields(fields), apply,
                        instructions=tr("The %s %s: Done commits the changed values as one undo step, Esc keeps "
                                     "them.") % (what, obj.Label),
                        prompt=tr("Change the values, then Done."))


def _is_weld(obj) -> bool:
    return str(getattr(obj, "TypeId", "")) == _ext().WELD_TYPE_ID


def register_edits():  # pragma: no cover - GUI
    """Edit Feature / Fix Feature on a sheet item opens its edit form (A2-07 contract, ``matches=``)."""
    from .feature_edit import register_editor  # noqa: PLC0415

    register_editor("DRAWING.VIEW.BASE", DRAWING_EDIT,
                    panel=lambda obj, _stored=None: open_property_edit(obj, DRAWING_EDIT, tr("sheet item")),
                    matches=lambda obj: drawing_editable(getattr(obj, "TypeId", "")))
    ext = _ext()  # BUG-4702 follow-up: a placed weld symbol opens the weld panel (tree and sheet double-click)
    register_editor(ext.OPS["annotate"], ext.WELD_EDIT, panel=ext.open_weld_edit, matches=_is_weld)
    try:
        ext.watch_sheet_double_click()
        watch_removed_sheets()
    except ImportError:  # a session without Qt (the unit tests import the commands)
        pass


#: M7 D-B047-3: the document observer that closes a removed sheet's tab.
_SHEET_CLOSER: list = []


def sheet_windows_of(page, windows, sub_windows) -> list:
    """The MDI sub-windows showing *page* (pure): *windows* are the main window's views (``getWindows()``, the MDI
    area's sub-windows in order), *sub_windows* those sub-windows (``subWindowList()`` holding a view); a pair
    counts only when the sub-window's object name is the page's Name too."""
    out = []
    for view, sub in zip(windows, sub_windows):
        try:
            shown = view.getPage()
        except Exception:  # noqa: BLE001 - not a drawing page window
            continue
        if (shown is not None and shown.Name == page.Name and shown.Document.Name == page.Document.Name
                and sub.widget().objectName() == page.Name):
            out.append(sub)
    return out


def watch_removed_sheets():  # pragma: no cover - GUI
    """M7 D-B047-3: Undo of Make Drawing / New Drawing Sheet removed the page but left its tab open (an undo keeps
    the view provider for redo, so the tab it owns never closes); a page that leaves its document closes its tab.
    (Delete closes it already, in the view provider; then no tab is left to find.)"""
    if _SHEET_CLOSER:
        return
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

    class _SheetCloser:
        def slotDeletedObject(self, obj):  # noqa: N802 - FoamCAD observer slot name
            if not obj.isDerivedFrom("TechDraw::DrawPage"):
                return
            window = FoamGui.getMainWindow()
            area = window.findChild(QtWidgets.QMdiArea)
            if area is None:
                return
            subs = [s for s in area.subWindowList() if s.widget() is not None and s.widget().inherits("Gui::MDIView")]
            for sub in sheet_windows_of(obj, window.getWindows(), subs):
                QtCore.QTimer.singleShot(0, sub.close)  # after the undo step, not inside it

    _SHEET_CLOSER.append(_SheetCloser())
    FoamApp.addDocumentObserver(_SHEET_CLOSER[0])
