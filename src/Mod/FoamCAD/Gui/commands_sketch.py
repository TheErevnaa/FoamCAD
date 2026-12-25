# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-5: Extrude Region, straight from the sketch being drawn.

One click leaves the sketch (the draw session's region hand-over is skipped so
the sketch itself stays selected) and starts the Pull tool in its "Sketch
region" mode. Pull shows its options (distance, direction, both sides, add or
cut, draft) with a live preview; Enter commits one ``DIRECT.PULL.SKETCH_REGION``
command, which is one undo step; Esc cancels and leaves the sketch as drawn.
"""

from __future__ import annotations

import FoamGui

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def target_sketch():
    """The sketch in edit, else the first selected sketch, else None."""
    gui = FoamGui.activeDocument()
    obj = getattr(gui.getInEdit() if gui is not None else None, "Object", None)
    if obj is not None and str(getattr(obj, "TypeId", "")).startswith("Sketcher::"):
        return obj
    for picked in FoamGui.Selection.getSelection():
        if str(getattr(picked, "TypeId", "")).startswith("Sketcher::"):
            return picked
    return None


def region_sketch(picked):
    """BUG-4711: the sketch a selected sketch region comes from, else None (pure). Leave Sketch and Close select the
    face of the sketch's surface (`Sketch_Surface`, which links its sketch as SourceSketch), not the sketch; an
    imprint on a solid is a face of that solid, not a region to extrude."""
    source = getattr(picked, "SourceSketch", None)
    if not str(getattr(source, "TypeId", "")).startswith("Sketcher::"):
        return None
    return None if getattr(getattr(picked, "Shape", None), "Solids", None) else source


def extrude_target():
    """`target_sketch`, else the sketch of the first selected sketch region (BUG-4711), else None."""
    sketch = target_sketch()
    if sketch is not None:
        return sketch
    return next(filter(None, map(region_sketch, FoamGui.Selection.getSelection())), None)


#: |cos| between the sketch normal and the view direction above which the Pull arrow points at the camera (the
#: manipulator's end_on test).
FACING = 0.92


def facing(normal, view_direction):
    """BUG-3485: the view looks along the sketch normal, so the Pull distance handle is a dot a drag cannot move
    (pure; 3-tuples, any length)."""
    n = sum(float(a) * float(a) for a in normal) ** 0.5
    v = sum(float(a) * float(a) for a in view_direction) ** 0.5
    if n < 1e-9 or v < 1e-9:
        return False
    return abs(sum(float(a) * float(b) for a, b in zip(normal, view_direction))) / (n * v) > FACING


def _oblique_if_facing(sketch, gui):  # pragma: no cover - GUI
    """BUG-3485: a sketch is drawn looking straight at it, and leaving the edit keeps that view, so the Pull arrow
    pointed at the camera and dragging the handle left the distance unchanged. Turn to the isometric view first,
    as an extrude from a sketch does in SolidWorks."""
    import FoamApp  # noqa: PLC0415

    try:
        view = gui.activeView()
        normal = sketch.getGlobalPlacement().Rotation.multVec(FoamApp.Vector(0, 0, 1))
    except Exception:  # noqa: BLE001 - no 3D view, sketch gone
        return
    if hasattr(view, "getViewDirection") and facing(tuple(normal), tuple(view.getViewDirection())):
        view.viewIsometric()


class SketchExtrudeRegion(_FoamCADCommand):
    operation_id = "DIRECT.PULL.SKETCH_REGION"
    menu_text = "Extrude Region"
    tool_tip = ("Leave the sketch and pull its closed profile into a solid: type the distance, press Enter. "
                "An open profile makes a surface.")

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        return extrude_target() is not None and super().IsActive()

    def Activated(self):  # pragma: no cover - GUI
        sketch = extrude_target()
        if sketch is None:
            from .statusbar import user_error

            user_error(tr("[FoamCAD] Extrude Region: draw or select a sketch first\n"))
            return
        name, document = sketch.Name, sketch.Document
        gui = FoamGui.getDocument(document.Name)

        def pull():
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(document.Name, name)
            _oblique_if_facing(document.getObject(name), gui)
            FoamGui.runCommand("FoamCAD_Pull")

        if gui.getInEdit() is None:
            pull()
            return
        from PySide import QtCore

        from . import draw_session

        draw_session.skip_region_sync(name)

        def leave_and_pull():
            # BUG-2770: runs once this command has returned. Inside it, the sketch's "Sketch recompute" transaction
            # stayed open under the command's guard and recorded the view restore of leaving the edit, an undo
            # step before the Pull's own. Rebuilt first (DOC.RECOMPUTE records no undo step), leaving records nothing.
            if document.getObject(name) is None:
                return
            left = [False]

            def leave(_result=None):
                if left[0] or document.getObject(name) is None:
                    return
                left[0] = True
                if gui.getInEdit() is not None:
                    gui.resetEdit()
                pull()

            from .native_tasks import recompute_scheduled

            if recompute_scheduled(document, then=leave, label="Extrude Region") is None:
                leave()  # no facade rebuild ran (no document to activate): leave as before

        QtCore.QTimer.singleShot(0, leave_and_pull)


class _SketchEditCommand(_FoamCADCommand):
    """A command that only makes sense while a sketch is in edit (the native tools are ForEdit too)."""

    def GetResources(self):
        resources = super().GetResources()
        resources["CmdType"] = "ForEdit"
        return resources

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        from .sketch_fillet import sketch_in_edit

        return sketch_in_edit() is not None and super().IsActive()


class SketchChamfer(_SketchEditCommand):
    """BUG-510: CAD.SKETCH.CHAMFER with typed distances; the native Sketcher has no chamfer tool."""

    operation_id = "CAD.SKETCH.CHAMFER"
    menu_text = "Sketch Chamfer"
    tool_tip = ("Cut sketch corners with exact distances: type the distance (and a second one if the cut is not "
                "symmetric), pick a corner or two lines, press Enter")
    icon_key = "skchamfer"

    def Activated(self):  # pragma: no cover - GUI
        from .sketch_chamfer import show
        from .sketch_fillet import sketch_in_edit

        sketch = sketch_in_edit()
        if sketch is not None:
            show(sketch)


class SketchOffsetEntities(_SketchEditCommand):
    """D7 (R1-m9): CAD.SKETCH.OFFSET with both sides, round end caps and open chains."""

    operation_id = "CAD.SKETCH.OFFSET"
    menu_text = "Offset Entities"
    tool_tip = ("Offset picked lines, circles and arcs (or a joined chain) by a typed or dragged distance, to "
                "one or both sides, with round end caps for a slot")
    icon_key = "skoffsetopts"

    def Activated(self):  # pragma: no cover - GUI
        from .sketch_fillet import sketch_in_edit
        from .sketch_tools import show_offset

        sketch = sketch_in_edit()
        if sketch is not None:
            show_offset(sketch)


class SketchCornerTrim(_SketchEditCommand):
    """D7 (R1-m8): CAD.SKETCH.CORNER_TRIM; two lines meet at their corner."""

    operation_id = "CAD.SKETCH.CORNER_TRIM"
    menu_text = "Corner Trim"
    tool_tip = ("Pick two lines (click each on the part to keep) and run: both end exactly at the corner "
                "where they meet, extended or cut back, and joined")
    icon_key = "skcornertrim"

    def Activated(self):  # pragma: no cover - GUI
        from .sketch_fillet import sketch_in_edit
        from .sketch_tools import corner_trim

        sketch = sketch_in_edit()
        if sketch is None:
            return
        from .statusbar import user_error, user_message

        def ended(result, text):
            # BUG-2843: a join that succeeded is a message, not an error
            report = user_message if result is not None and getattr(result, "succeeded", False) else user_error
            report(f"[FoamCAD] {text}\n")

        corner_trim(sketch, ended)


class SketchConvertEntities(_SketchEditCommand):
    """D7 (R1-m10): CAD.SKETCH.CONVERT; project, intersect or link model edges into the sketch."""

    operation_id = "CAD.SKETCH.CONVERT"
    menu_text = "Convert Entities"
    tool_tip = ("Bring picked faces, edges or bodies into the sketch: project them onto its plane, cut a body "
                "with the plane (Intersection Curve), or keep them linked as external geometry")
    icon_key = "skconvert"

    def Activated(self):  # pragma: no cover - GUI
        from .sketch_fillet import sketch_in_edit
        from .sketch_tools import show_convert

        sketch = sketch_in_edit()
        if sketch is not None:
            show_convert(sketch)


class SketchEditDimension(_SketchEditCommand):
    """D7 (R1-B39, R5-m8): CAD.SKETCH.CONSTRAINT.SET; type or drag a sketch dimension's value."""

    operation_id = "CAD.SKETCH.CONSTRAINT.SET"
    menu_text = "Edit Dimension"
    tool_tip = ("Change a sketch dimension: pick it, type the new value or drag the arrow on the sketch, press "
                "Enter; the geometry follows")
    icon_key = "skeditdim"

    def Activated(self):  # pragma: no cover - GUI
        from .sketch_fillet import sketch_in_edit
        from .sketch_tools import show_dimension

        sketch = sketch_in_edit()
        if sketch is not None:
            show_dimension(sketch)


class SketchText(_FoamCADCommand):
    """SK-2: CAD.SKETCH.TEXT; glyph outlines become sketch geometry."""

    operation_id = "CAD.SKETCH.TEXT"
    menu_text = "Text"
    tool_tip = ("Add text to the sketch: type the string, height, font and position; the letters become sketch "
                "outlines you can extrude or cut")
    icon_key = "sktext"

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        return target_sketch() is not None and super().IsActive()

    def Activated(self):  # pragma: no cover - GUI
        sketch = target_sketch()
        if sketch is None:
            from .statusbar import user_error

            user_error(tr("[FoamCAD] Text: draw or select a sketch first\n"))
            return
        from .sketch_text_dialog import open_dialog

        open_dialog(sketch)


#: Construction-method indices of the native rectangle tool's first combo box (Sketcher
#: ConstructionMethods::RectangleConstructionMethod): Diagonal, CenterAndCorner, ThreePoints, CenterAnd3Points.
_RECTANGLE_THREE_POINTS, _RECTANGLE_CENTER_THREE_POINTS = 2, 3


def select_rectangle_method(index, tries=40):  # pragma: no cover - GUI
    """Set the native rectangle tool's construction method once its tool-settings widget exists."""
    from PySide import QtCore, QtWidgets

    def attempt(left):
        for box in FoamGui.getMainWindow().findChildren(QtWidgets.QComboBox):
            if box.isVisible() and box.objectName() == "comboBox1" and box.count() == 4:
                box.setCurrentIndex(index)
                return
        if left > 0:
            QtCore.QTimer.singleShot(50, lambda: attempt(left - 1))

    QtCore.QTimer.singleShot(0, lambda: attempt(tries))


class _SketchRectangleMethod(_SketchEditCommand):
    """Start the native rectangle tool in one of its other construction methods."""

    method = 0

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        from .sketch_fillet import sketch_in_edit

        return sketch_in_edit() is not None  # a native tool: no facade operation to certify

    def Activated(self):  # pragma: no cover - GUI
        FoamGui.runCommand("Sketcher_CreateRectangle")
        select_rectangle_method(self.method)


class SketchRectangle3(_SketchRectangleMethod):
    menu_text = "3-Point Rectangle"
    tool_tip = "Draw a rectangle from two points on one side and a third for its width (the rectangle may be turned)"
    icon_key = "skrect3"
    method = _RECTANGLE_THREE_POINTS


class SketchRectangle3Center(_SketchRectangleMethod):
    menu_text = "Center 3-Point Rectangle"
    tool_tip = "Draw a rectangle from its centre, a corner, then a point towards the next corner (the rectangle may be turned)"
    icon_key = "skrect3center"
    method = _RECTANGLE_CENTER_THREE_POINTS


def preset_copies(copies, tries=40):  # pragma: no cover - GUI
    """PLAN-021 A3-14: raise "Copies" in the native Move/Rotate tool settings once the widget exists. The stock
    tool widget holds it in its first parameter box (`parameterOne`); BUG-4842: its label is translated, so the box
    is told by the running tool instead.
    BUG-2771: the value is typed into the box's line edit and confirmed, as a user would, because a programmatic
    setValue does not emit valueChanged and so never reaches the tool."""
    import SketcherGui
    from PySide import QtCore, QtWidgets

    def attempt(left):
        if SketcherGui.activeTool() not in ("DSH_Translate", "DSH_Rotate"):
            return  # not started, or already ended
        for box in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox, "parameterOne"):
            edit = box.findChild(QtWidgets.QLineEdit)
            if box.isVisible() and edit is not None:
                edit.setText(str(int(copies)))
                box.editingFinished.emit()
                return
        if left > 0:
            QtCore.QTimer.singleShot(50, lambda: attempt(left - 1))
        else:
            from .statusbar import user_warning  # noqa: PLC0415

            user_warning("[FoamCAD] " + tr("The number of copies could not be set; type it in the tool settings.")
                         + "\n")

    QtCore.QTimer.singleShot(0, lambda: attempt(tries))


class _SketchPattern(_SketchEditCommand):
    """PLAN-021 A3-14: a named pattern entry: the native Move/Rotate tool (live preview, on-view values) started
    with Copies raised, instead of the modal Array dialog."""

    native = ""
    copies = 1

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        from .sketch_fillet import sketch_in_edit

        return sketch_in_edit() is not None  # a native tool: no facade operation to certify

    def Activated(self):  # pragma: no cover - GUI
        from .native_tasks import run_command  # noqa: PLC0415 - stock Sketcher tool, ledger NF-038

        run_command(self.native)
        preset_copies(self.copies)


class SketchLinearPattern(_SketchPattern):
    menu_text = "Sketch Linear Pattern"
    tool_tip = ("Copy the selected sketch geometry along a direction: pick the base point and the step; "
                "Copies and Rows are in the tool settings (U/J, R/F)")
    icon_key = "sklinpattern"
    native = "Sketcher_Translate"
    copies = 2


class SketchCircularPattern(_SketchPattern):
    menu_text = "Sketch Circular Pattern"
    tool_tip = ("Copy the selected sketch geometry around a centre: pick the centre and the angle; "
                "Copies is in the tool settings (U/J)")
    icon_key = "skcircpattern"
    native = "Sketcher_Rotate"
    copies = 3


#: PLAN-021 A3-11: Shift held while drawing suppresses them for the point (SketcherGui DrawSketchHandler.cpp).
SUPPRESS_HINT = "Hold Shift while placing a point to place it with no automatic constraint."


def toggle_auto_constraints(view_provider) -> bool:
    """Flip the sketch view's Autoconstraints (GUI-only state, no model change); returns the new value."""
    view_provider.Autoconstraints = not bool(view_provider.Autoconstraints)
    return bool(view_provider.Autoconstraints)


class SketchAutoConstraints(_SketchEditCommand):
    """PLAN-021 A3-11: the auto-constraint switch, which the Sketcher keeps in a collapsed task box's menu."""

    menu_text = "Auto Constraints"
    tool_tip = ("Switch automatic constraints on or off while drawing (coincident, horizontal, vertical, "
                "tangent, point on object). Hold Shift while placing a point to place it with no "
                "automatic constraint.")
    icon_key = "skautoconstraints"

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        from .sketch_fillet import sketch_in_edit

        return sketch_in_edit() is not None  # view state only: no facade operation to certify

    def Activated(self):  # pragma: no cover - GUI
        from .sketch_fillet import sketch_in_edit
        from .statusbar import user_message

        sketch = sketch_in_edit()
        if sketch is None:
            return
        on = toggle_auto_constraints(sketch.ViewObject)
        user_message(tr("[FoamCAD] Auto constraints %s\n") % (tr("on. {SUPPRESS_HINT}").format(
                                                              SUPPRESS_HINT=tr(SUPPRESS_HINT)) if on else tr("off")))


COMMANDS = {"FoamCAD_SketchExtrudeRegion": SketchExtrudeRegion, "FoamCAD_SketchChamfer": SketchChamfer,
            "FoamCAD_SketchText": SketchText, "FoamCAD_SketchRectangle3": SketchRectangle3,
            "FoamCAD_SketchRectangle3Center": SketchRectangle3Center,
            "FoamCAD_SketchOffsetEntities": SketchOffsetEntities, "FoamCAD_SketchCornerTrim": SketchCornerTrim,
            "FoamCAD_SketchConvertEntities": SketchConvertEntities,
            "FoamCAD_SketchEditDimension": SketchEditDimension,
            "FoamCAD_SketchLinearPattern": SketchLinearPattern, "FoamCAD_SketchCircularPattern": SketchCircularPattern,
            "FoamCAD_SketchAutoConstraints": SketchAutoConstraints}


def _mirror_axis():  # pragma: no cover - GUI
    """The stock Mirror Sketch dialog's question: x_axis, y_axis or origin, None on Cancel."""
    from PySide6 import QtWidgets  # noqa: PLC0415

    word = lambda text: tr(text, "SketcherGui::SketchMirrorDialog")  # noqa: E731 - the stock dialog's translations
    dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName("SketcherGui::SketchMirrorDialog")
    dialog.setWindowTitle(word("Select Mirror Axis or Point"))
    group = QtWidgets.QGroupBox(word("Select Mirror Axis or Point"))
    inside = QtWidgets.QVBoxLayout(group)
    radios = {}
    for about, name, text in (("x_axis", "XAxisRadioButton", "X-axis"), ("y_axis", "YAxisRadioButton", "Y-axis"),
                              ("origin", "OriginRadioButton", "Origin")):
        radios[about] = QtWidgets.QRadioButton(word(text))
        radios[about].setObjectName(name)
        inside.addWidget(radios[about])
    radios["x_axis"].setChecked(True)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel | QtWidgets.QDialogButtonBox.Ok)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.addWidget(group)
    layout.addStretch(1)
    layout.addWidget(buttons)
    dialog.resize(220, 171)
    accepted = dialog.exec() == QtWidgets.QDialog.Accepted
    about = next(name for name, radio in radios.items() if radio.isChecked())
    dialog.deleteLater()
    return about if accepted else None


def mirror_selected_sketches() -> bool:  # pragma: no cover - GUI
    """F-4-4: the ribbon's Mirror Sketch through CAD.SKETCH.MIRROR_SKETCH, one undo step for all selected sketches.
    False with no sketch selected: the stock command says what to select."""
    try:
        from Gui.commands import invoke_each  # noqa: PLC0415
    except ImportError:  # FoamCAD's flat module path
        from commands import invoke_each  # type: ignore[no-redef]  # noqa: PLC0415

    names = [o.Name for o in FoamGui.Selection.getSelection()
             if str(getattr(o, "TypeId", "")).startswith("Sketcher::")]
    if not names:
        return False
    about = _mirror_axis()
    if about is not None:
        invoke_each([("CAD.SKETCH.MIRROR_SKETCH", {"sketch": name, "about": about}) for name in names])
    return True


def join_picked_curves() -> bool:  # pragma: no cover - GUI
    """F-4-7: say it when the two picked curves or ends do not meet (True); else the stock Join Curves runs (False)."""
    from foamcad.cad.sketch_native import _join_ends, ends_apart  # noqa: PLC0415
    try:
        from .i18n import kernel_words  # noqa: PLC0415
        from .statusbar import user_warning  # noqa: PLC0415
    except ImportError:  # FoamCAD's flat module path
        from i18n import kernel_words  # type: ignore[no-redef]  # noqa: PLC0415
        from statusbar import user_warning  # type: ignore[no-redef]  # noqa: PLC0415

    picked = [p for p in FoamGui.Selection.getSelectionEx() if p.Object.TypeId.startswith("Sketcher::")]
    if len(picked) != 1 or len(picked[0].SubElementNames) != 2:
        return False
    sketch, ends = picked[0].Object, []
    for name in picked[0].SubElementNames:
        if name.startswith("Edge") and name[4:].isdigit():
            ends.append((int(name[4:]) - 1, 0))
        elif name.startswith("Vertex") and name[6:].isdigit():
            ends.append(tuple(sketch.getGeoVertexIndex(int(name[6:]) - 1)))
        else:
            return False
    (first, pos1), (second, pos2) = ends
    if first == second or min(first, second) < 0:
        return False
    if pos1 == pos2 == 0:
        if any(type(sketch.Geometry[i]).__name__ in ("Circle", "Ellipse", "Point") for i in (first, second)):
            return False  # no ends
        pos1, pos2 = _join_ends(sketch, first, second)
    if pos1 not in (1, 2) or pos2 not in (1, 2):
        return False
    apart = ends_apart(sketch, first, pos1, second, pos2)
    if apart:
        user_warning(kernel_words(apart))
    return bool(apart)
