# SPDX-License-Identifier: LGPL-2.1-or-later
"""Display > Scene: the dynamic grid and the live turntable (PLAN-028 A5).

Dynamic Grid opens its options panel: every CAD.SCENE.GRID.SET field, previewed live in the view (the grid moves
and redraws as values are typed; nothing is stored), Done or Enter stores them as one undo step, Esc or closing
puts the view back. Fit to model sizes the grid from the visible model; Remove grid deletes it. A document may
hold several grids (PLAN-028 PC, GR25): Add grid opens the panel for a new one, the picker switches between them.
Turntable (live) turns the active view about the vertical axis through the scene centre until Esc or the button
again.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import FoamApp
import FoamGui

from foamcad.cad.units import mm as length_mm
from foamcad.scene import grid as g
from foamcad.scene import model as m
from foamcad.scene import objects as so

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - flat import path
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:
    from .i18n import tr
    from .icon_map import icon_path
    from .statusbar import user_message
except ImportError:  # pragma: no cover - flat import path
    from i18n import tr  # type: ignore[no-redef]
    from icon_map import icon_path  # type: ignore[no-redef]
    from statusbar import user_message  # type: ignore[no-redef]

GRID_OP = m.OP_GRID_SET
#: panel field -> CAD.SCENE.GRID.SET key, for the fields whose value is a length
_LENGTHS = ("size", "spacing", "z_offset")
_COLOURS = ("color", "ground_color")


def hex_colour(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(float(c) * 255)))) for c in tuple(rgb)[:3])


def rgb_of(text, default) -> tuple:
    """(r, g, b) 0..1 of "#rrggbb" (what the panel shows); ``default`` when it is not one yet (typing)."""
    text = str(text or "").strip()
    if len(text) == 7 and text.startswith("#"):
        try:
            return tuple(int(text[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
        except ValueError:
            pass
    return tuple(default)


def fmt_len(value) -> str:
    """A length for the panel's chips, as upstream: mm under a metre, else metres."""
    return ("%.1f mm" % value) if abs(value) < 1000 else ("%.2f m" % (value / 1000.0))  # i18n-ok: number + unit


def model_chips(box) -> list:
    """GR29: [(label, text)] of the panel's info chips for the scene box (upstream 'Model bottom', 'Model size':
    the box's lowest z and its diagonal); none over an empty scene."""
    if box is None:
        return []
    size = math.dist(box[:3], box[3:])
    if not size > 0:
        return []
    return [(tr("Model bottom"), fmt_len(box[2])), (tr("Model size"), fmt_len(size))]


def grid_values(doc, grid=None, box=None) -> dict:
    """{key: value} of the grid named ``grid`` (the first grid when None; "" for a new one), the field defaults
    where there is none (or a field is missing), plus ``height`` (its Placement z, GR02). A new grid starts
    fitted to ``box`` as upstream fits it after creation (GR24)."""
    if grid == "":
        obj = None
    elif grid is not None:
        obj = so.find_grid(doc, grid) if doc is not None else None
    else:
        obj = so.grid_of(doc) if doc is not None else None
    values = {f.key: f.default for f in m.GRID_FIELDS}
    stored = so.read_fields(obj, m.GRID_FIELDS) if obj is not None else {}
    values.update(stored)
    if obj is None:
        fitted = g.fit(box, values["style"])
        if fitted is not None:
            values["size"], values["spacing"] = fitted
    if "placement" in stored or obj is None:
        values["height"] = float(values["placement"][0][2])
    else:  # saved before grids had a Placement: a fixed one sat at the origin raised by ZOffset
        values["height"] = 0.0
    return values


def panel_fields(values: dict, mm=float, placement=None) -> dict:
    """The panel's values as grid field values ({key: value}: mm floats, rgb tuples) for the preview;
    ``placement`` is the grid's stored one (None: the origin), its height taken from the panel."""
    out = {}
    defaults = {f.key: f.default for f in m.GRID_FIELDS}
    for field in m.GRID_FIELDS:
        value = values.get(field.key, defaults[field.key])
        if field.key in _LENGTHS:
            value = mm(value)
        elif field.key in _COLOURS:
            value = rgb_of(value, defaults[field.key])
        out[field.key] = value
    if "height" in values or placement is not None:
        base, turn = placement if placement is not None else defaults["placement"]
        height = mm(values["height"]) if "height" in values else float(base[2])
        out["placement"] = ((float(base[0]), float(base[1]), height), tuple(turn))
    else:
        out.pop("placement", None)
    return out


def grid_params(values: dict, mm=float, placement=None, start_height=None) -> dict:
    """CAD.SCENE.GRID.SET params from the panel's values: every field, lengths with their unit (BUG-2300); the
    Placement (x, y and turn as stored, the panel's height) when the height was changed or the grid has one."""
    params = {}
    for field in m.GRID_FIELDS:
        if field.key not in values or field.kind == "placement":
            continue
        value = values[field.key]
        if field.key in _LENGTHS:
            value = length_mm(mm(value))
        elif field.key in _COLOURS:
            value = str(value).strip()
        elif field.kind == "bool":
            value = bool(value)
        params[field.key] = value
    if "height" in values:
        height = mm(values["height"])
        if placement is not None or start_height is None or abs(height - start_height) > 1e-9:
            base, turn = placement if placement is not None else ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0))
            params["placement"] = {"base": [float(base[0]), float(base[1]), height],
                                   "rotation": [float(q) for q in turn]}
    return params


class _SceneDisplayCommand(_FoamCADCommand):
    icon_key = "whatsthis"

    def GetResources(self):  # noqa: N802 - FoamCAD API
        resources = super().GetResources()
        resources["Pixmap"] = icon_path(self.icon_key)
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        doc = FoamGui.ActiveDocument
        return doc is not None and getattr(doc, "ActiveView", None) is not None and hasattr(
            doc.ActiveView, "getCameraNode")

    def unavailable_reason(self):
        return "" if self.IsActive() else "open a document with a 3D view first"


class DynamicGrid(_SceneDisplayCommand):
    menu_text = "Dynamic Grid"
    tool_tip = ("A reference grid at the lowest point of the visible model, with an optional ground plane that "
                "receives the shadows; kept with the document")
    icon_key = "scenegrid"  # PLAN-028 PI (GR27)
    operation_id = "CAD.SCENE.GRID.SET"

    def Activated(self):  # noqa: N802 - FoamCAD API
        grid_panel(self, FoamApp.ActiveDocument)


def grid_panel(command, doc, target=None):  # pragma: no cover - GUI (Test/p28_pc_grid_gui_check.py)
    """The grid's options panel for the grid named ``target`` (None: the first grid, or a new one; "": a new one
    beside the others, GR25)."""
    from foamcad.cad.units import to_mm

    from .commands import invoke, when_done
    from .options_host import OptionField, _event_filter, _set_raw, show_options
    from .scene_fx import grid_view, scene_box

    if target is None:
        first = so.grid_of(doc)
        target = first.Name if first is not None else ""
    obj = so.find_grid(doc, target) if target else None
    if target and obj is None:
        target = ""
    box = scene_box.box(doc)
    start = grid_values(doc, target, box)
    stored = so.read_fields(obj, m.GRID_FIELDS) if obj is not None else {}
    placement = stored.get("placement")
    others = so.grids_of(doc)
    lowest = -1.0e6
    fields = (
        OptionField("size", "Size", "length", start["size"], minimum=1.0, maximum=1.0e6,
                    help="Length of the side of the grid"),
        OptionField("spacing", "Spacing", "length", start["spacing"], minimum=0.01, maximum=1.0e6,
                    help="Distance between the grid lines"),
        OptionField("style", "Style", "choice", start["style"], m.GRID_STYLES,
                    help="Square grid, or a compass rose (north = +Y, like the sun compass of the lights); a "
                         "change of style fits the grid to the model again"),
        OptionField("dynamic", "Follow the bottom of the model", "bool", bool(start["dynamic"]),
                    help="Keep the grid at the lowest point of the visible model (bodies in Parts, Bodies and "
                         "Links where they really are; hidden ones left out)"),
        OptionField("z_offset", "Gap below the model", "length", start["z_offset"], minimum=lowest, maximum=1.0e6,
                    help="Distance from the lowest point (negative: below it); added to Height when the grid "
                         "does not follow the model"),
        OptionField("center_on_scene", "Centered under the model", "bool", bool(start["center_on_scene"]),
                    help="Keep the grid centred under the visible model (with Follow the bottom of the model)"),
        OptionField("height", "Height", "length", start["height"], minimum=lowest, maximum=1.0e6,
                    help="Height of the grid when it does not follow the model (its Placement)"),
        OptionField("ground_plane", "Solid ground (receives shadows)", "bool", bool(start["ground_plane"]),
                    help="A solid plane under the grid; it receives the shadows when shadows are on"),
        OptionField("color", "Line colour", "text", hex_colour(start["color"]), group="Colours",
                    help="Colour of the grid lines, #rrggbb (or a preset above)"),
        OptionField("ground_color", "Ground colour", "text", hex_colour(start["ground_color"]), group="Colours",
                    help="Colour of the ground plane, #rrggbb (or a preset above)"),
    )
    by_name = {f.name: f for f in fields}
    done = [False]
    state = {"dock": None, "style": start["style"]}

    def mine(params):
        if target:
            params[m.GRID_REF_KEY] = target
        elif others:
            params[m.GRID_ADD_KEY] = True
        return params

    def refit(style):
        """Upstream fits the grid again when its style changes (the rose sits just around the model)."""
        dock = state["dock"]
        fitted = g.fit(scene_box.box(doc), style)
        if dock is None or fitted is None:
            return
        for name, value in zip(("size", "spacing"), fitted):
            _set_raw(by_name[name], dock._foamcad_fields[name], (value, "mm"))
            dock._foamcad_note_edit(name)

    def show(values):
        style = values.get("style", state["style"])
        if style != state["style"]:
            state["style"] = style
            refit(style)
            if state["dock"] is not None:
                values = {**values, **state["dock"]._foamcad_values()}
        grid_view.preview(doc, panel_fields(values, to_mm, placement), target or None)
        return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, artifacts=(),
                               message=tr("The view shows the grid; Enter or Done stores it."))  # M7 D-B066-6: Enter stores too

    def apply(values):
        done[0] = True
        params = mine(grid_params(values, to_mm, placement, None if placement is not None else start["height"]))
        result = invoke(GRID_OP, **params)
        when_done(result, lambda _ended: grid_view.end_preview(doc))
        return result

    def reopen(next_target=None):
        dock = state["dock"]
        if dock is not None:
            done[0] = True  # the stored grid stays: no preview to take back
            dock.close()
        grid_view.end_preview(doc)
        grid_panel(command, doc, target if next_target is None else next_target)

    def use_preset(name, colour):
        dock = state["dock"]
        if dock is None:
            return
        _set_raw(by_name[name], dock._foamcad_fields[name], colour)
        dock._foamcad_note_edit(name)
        if dock._foamcad_preview is not None:
            dock._foamcad_preview()

    def header(_body):
        from PySide import QtWidgets

        holder = QtWidgets.QWidget()
        holder.setObjectName("FoamCADGridHeader")
        column = QtWidgets.QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        if len(others) > 1 or (others and not target):
            pick = QtWidgets.QComboBox(holder)
            pick.setObjectName("FoamCADGridPick")
            pick.setToolTip(tr("The grid this panel edits"))
            for grid in others:
                pick.addItem(grid.Label, grid.Name)
            if not target:
                pick.addItem(tr("New grid"), "")
            pick.setCurrentIndex(max(0, pick.findData(target)))
            pick.currentIndexChanged.connect(lambda i: reopen(pick.itemData(i)))
            column.addWidget(pick)
        row = QtWidgets.QWidget(holder)
        row.setObjectName("FoamCADGridButtons")
        layout = QtWidgets.QGridLayout(row)  # BUG-4639: three in one row were wider than the Options panel
        layout.setContentsMargins(0, 0, 0, 0)
        fit = QtWidgets.QPushButton(tr("Fit to model"), row)
        fit.setObjectName("FoamCADGridFit")
        fit.setToolTip(tr("Size and spacing from the visible model: the grid reaches well beyond it, the compass "
                          "rose sits just around it"))
        add = QtWidgets.QPushButton(tr("Add grid"), row)
        add.setObjectName("FoamCADGridAdd")
        add.setToolTip(tr("Make another grid; each grid is kept with the document"))
        add.setEnabled(bool(target))
        remove = QtWidgets.QPushButton(tr("Remove grid"), row)
        remove.setObjectName("FoamCADGridRemove")
        remove.setEnabled(bool(target))

        def fit_now():
            if not target:  # a new grid: fitted in the panel, stored with Done
                state["style"] = state["dock"]._foamcad_values().get("style", state["style"])
                refit(state["style"])
                if state["dock"]._foamcad_preview is not None:
                    state["dock"]._foamcad_preview()
                return
            params = {"fit": True, m.GRID_REF_KEY: target}
            found = scene_box.box(doc)
            if found is not None:
                params["scene_box"] = [float(v) for v in found]
            when_done(invoke(GRID_OP, **params),
                      lambda ended: reopen() if getattr(ended, "succeeded", False) else None)

        def remove_now():
            done[0] = True
            grid_view.end_preview(doc)
            when_done(invoke(GRID_OP, remove=True, **{m.GRID_REF_KEY: target}),
                      lambda _ended: state["dock"] is not None and state["dock"].close())

        fit.clicked.connect(fit_now)
        add.clicked.connect(lambda: reopen(""))
        remove.clicked.connect(remove_now)
        for index, button in enumerate((fit, add, remove)):
            layout.addWidget(button, *divmod(index, 2))
        column.addWidget(row)
        # GR29: colour presets (upstream GRID_COLORS / GROUND_COLORS) and the model chips
        for name, presets, label in (("color", m.GRID_COLOR_PRESETS, tr("Lines")),  # i18n-ok: preset values
                                     ("ground_color", m.GROUND_COLOR_PRESETS, tr("Ground"))):
            swatches = QtWidgets.QWidget(holder)
            swatches.setObjectName("FoamCADGridPresets_" + name)
            line = QtWidgets.QHBoxLayout(swatches)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(QtWidgets.QLabel(label, swatches))
            for colour in presets:
                swatch = QtWidgets.QToolButton(swatches)
                swatch.setObjectName("FoamCADGridPreset_%s_%s" % (name, colour[1:]))
                swatch.setToolTip(colour)
                swatch.setAutoRaise(True)
                swatch.setStyleSheet("QToolButton { background: %s; min-width: 18px; min-height: 18px; "
                                     "border: 1px solid palette(mid); }" % colour)
                swatch.clicked.connect(lambda _checked=False, n=name, c=colour: use_preset(n, c))
                line.addWidget(swatch)
            line.addStretch(1)
            column.addWidget(swatches)
        chips = model_chips(box)
        if chips:
            info = QtWidgets.QLabel("   ".join("%s: %s" % (tr(k), v) for k, v in chips), holder)
            info.setObjectName("FoamCADGridChips")
            column.addWidget(info)
        hint = QtWidgets.QLabel(tr("The grid cannot be picked in the 3D view: select it in the tree."), holder)
        hint.setObjectName("FoamCADGridHint")
        hint.setWordWrap(True)
        column.addWidget(hint)
        return holder

    title = tr("Dynamic Grid") if target or not others else tr("Dynamic Grid (new)")
    from .sketch_fillet import anything_in_edit  # noqa: PLC0415

    dock = show_options(command.__class__.__name__, title, fields, apply, preview=show, header=header,
                        allow_edit=anything_in_edit(),
                        instructions=tr("Edits show in the view at once. Done stores the grid with the document "
                                     "(one undo step); Esc or closing puts the view back."),
                        prompt=tr("Edit the grid; Done stores it, Esc puts the view back."))
    if dock is None:
        return None
    state["dock"] = dock
    from PySide import QtCore

    def on_close(_watched, event):
        if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide) and not done[0]:
            grid_view.end_preview(doc)
        return False

    dock._foamcad_grid_restore = _event_filter(on_close, dock)
    dock.installEventFilter(dock._foamcad_grid_restore)
    return dock


class TurntableLive(_SceneDisplayCommand):
    menu_text = "Turntable (live)"
    tool_tip = ("Turn the view about the vertical axis through the scene centre with the display effects on, one "
                "turn per the scene's Turntable period; Esc or this button again stops it")
    icon_key = "turntablelive"

    def Activated(self):  # noqa: N802 - FoamCAD API
        from .scene_fx import turntable_live

        view = FoamGui.ActiveDocument.ActiveView
        if turntable_live.toggle(view, FoamApp.ActiveDocument):
            user_message(tr("Turntable: one turn every %g s. Esc stops it.")
                         % abs(turntable_live.period_of(FoamApp.ActiveDocument)))
        else:
            user_message(tr("Turntable stopped."))


COMMANDS = {
    "FoamCAD_DynamicGrid": DynamicGrid,
    "FoamCAD_TurntableLive": TurntableLive,
}
