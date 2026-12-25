# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-2: the Sketch Text dialog (Sketch tab, Modify group).

Type the string, its capital-letter height, the font, where it starts, the letter spacing and a turn;
OK runs ``CAD.SKETCH.TEXT`` through ``commands.invoke``: one command, one undo step, the glyph outlines
become sketch geometry (closed letters are closed profiles you can extrude). Enter commits, Esc cancels.

BUG-800: the outlines are drawn live in the 3D view (on the sketch's plane) as the fields change, and the
"Text" chooser picks an existing text of the sketch to edit: its settings fill the fields and OK rewrites it
in place (``edit`` = N, one undo step).

The pure helpers (``text_params``, ``font_choices``) take plain values so the unit tests run without Qt.
"""

from __future__ import annotations

import os
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

OP = "CAD.SKETCH.TEXT"
BUNDLED = "Bundled (osifont)"  # i18n-ok: the value; the font box shows tr(BUNDLED)
DEFAULT_HEIGHT = 10.0


def font_choices():
    """The bundled font first, then the .ttf/.otf files in the Windows Fonts folder (names only)."""
    names = [BUNDLED]
    folder = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts")
    try:
        names += sorted(n for n in os.listdir(folder) if n.lower().endswith((".ttf", ".otf")))
    except OSError:
        pass
    return names


NEW_TEXT = "New text"


def edit_choices(groups):
    """The text chooser's entries: a new text, then each existing text as 'N: string'."""
    return [tr(NEW_TEXT)] + ["%d: %s" % (i, g.get("text", "")) for i, g in enumerate(groups, 1)]


def group_values(group):
    """The dialog values of an existing text (as ``text_groups`` records it)."""
    font = group.get("font_arg") or BUNDLED
    x, y = (list(group.get("position", (0.0, 0.0))) + [0.0, 0.0])[:2]
    return {"text": group.get("text", ""), "height": float(group.get("height", DEFAULT_HEIGHT)), "font": font,
            "x": float(x), "y": float(y), "tracking": float(group.get("tracking", 0.0)),
            "angle": float(group.get("angle", 0.0))}


def preview_points(values, placement=None):
    """Polylines [[(x, y, z), ...], ...] of the outlines the values make, placed by *placement* (the sketch's)."""
    import FoamApp  # noqa: PLC0415

    from foamcad.cad.sketch_transform import glyph_wires, resolve_font  # noqa: PLC0415

    font = str(values["font"]).strip()
    directory, name = resolve_font(None if not font or font == BUNDLED else font)
    wires = glyph_wires(str(values["text"]), directory, name, float(values["height"]), float(values["tracking"]))
    turn = FoamApp.Placement(FoamApp.Vector(float(values["x"]), float(values["y"]), 0),
                             FoamApp.Rotation(FoamApp.Vector(0, 0, 1), float(values["angle"])))
    place = placement.multiply(turn) if placement is not None else turn
    out = []
    for wire in wires:
        for edge in wire.Edges:
            out.append([tuple(place.multVec(p)) for p in edge.discretize(Number=12 if edge.Curve.TypeId != "Part::GeomLine" else 2)])
    return out


def text_params(values, sketch_name, edit=None):
    """Facade parameters for the dialog's values (``edit``: rewrite that 1-based text)."""
    from foamcad.facade import Quantity  # noqa: PLC0415

    text = str(values["text"])
    if not text.strip():
        raise ValueError(tr("Type the text."))
    height = float(values["height"])
    if not height > 0:
        raise ValueError(tr("The text height must be greater than zero."))
    params = {"sketch": sketch_name, "text": text, "height": Quantity(height, "mm"),
              "position": [Quantity(float(values["x"]), "mm"), Quantity(float(values["y"]), "mm")]}
    font = str(values["font"]).strip()
    if font and font != BUNDLED:
        params["font"] = font
    if float(values["tracking"]):
        params["tracking"] = Quantity(float(values["tracking"]), "mm")
    if float(values["angle"]) or edit:
        params["angle"] = Quantity(float(values["angle"]), "deg")
    if edit:
        params["edit"] = int(edit)
        params["tracking"] = Quantity(float(values["tracking"]), "mm")
        if font == BUNDLED:
            params["font"] = ""  # resolve_font: empty is the bundled font
    return params


class PendingCommit:
    """BUG-3497: the dialog's OK while its command runs in a worker (2D.2: the undo step lands when it ends).

    ``started`` takes the pending Receipt ``invoke`` returned; ``running`` is True until it ends (OK stays
    disabled, so one OK is one command); ``close`` (Esc, Cancel, the title-bar X) cancels a running command, so a
    text the user cancelled is never added later, and marks the dialog closed, so the result is not shown in it."""

    def __init__(self):
        self.receipt = None
        self.closed = False

    def started(self, receipt):
        self.receipt = receipt

    def running(self):
        return self.receipt is not None and not self.receipt.done

    def close(self):
        self.closed = True
        if self.running():
            self.receipt.cancel()


def open_dialog(sketch):  # pragma: no cover - GUI
    """Show the dialog for ``sketch``; the controls are found by object name."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from PySide import QtCore, QtWidgets  # noqa: PLC0415

    from .commands import invoke, pending  # noqa: PLC0415
    from .native_tasks import in_command  # noqa: PLC0415
    from .options_host import _event_filter, _expression_spin_box, set_exact  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    document_name, sketch_name = sketch.Document.Name, sketch.Name
    dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADSketchTextDialog")
    dialog.setWindowTitle(tr("Sketch Text"))
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.addWidget(QtWidgets.QLabel(tr("<b>Add text to sketch %s</b>") % sketch.Label, dialog))
    form = QtWidgets.QFormLayout()
    from foamcad.cad.sketch_transform import text_groups, text_now  # noqa: PLC0415

    groups = text_groups(sketch)
    chooser = QtWidgets.QComboBox(dialog)
    chooser.setObjectName("FoamCADSketchTextEdit")
    chooser.addItems(edit_choices(groups))
    form.addRow(tr("Text to edit"), chooser)
    text = QtWidgets.QLineEdit(dialog)
    text.setObjectName("FoamCADSketchTextString")
    form.addRow(tr("Text"), text)
    height = _expression_spin_box("length")(dialog)  # BUG-4863: "20/4", "1 in", "wall/2"
    height.setObjectName("FoamCADSketchTextHeight")
    height.setDecimals(4)
    height.setRange(0.001, 100000.0)  # no suffix: the typed text is evaluated whole (A3-10)
    height.setValue(DEFAULT_HEIGHT)
    form.addRow("%s, mm" % tr("Height (capital letters)"), height)  # i18n-ok: a translated label and its unit
    font = QtWidgets.QComboBox(dialog)
    font.setObjectName("FoamCADSketchTextFont")
    font.setEditable(True)
    font.addItems([tr(BUNDLED)] + font_choices()[1:])  # BUG-2459: shown translated, read back as BUNDLED
    form.addRow(tr("Font"), font)
    spins = {}
    for key, label, low, high in (("x", "Position X", -1e6, 1e6), ("y", "Position Y", -1e6, 1e6),
                                  ("tracking", "Letter spacing", -1000.0, 1000.0), ("angle", "Angle", -360.0, 360.0)):
        box = _expression_spin_box("angle" if key == "angle" else "length")(dialog)
        box.setObjectName("FoamCADSketchText" + key.capitalize())
        box.setDecimals(4)
        box.setRange(low, high)
        spins[key] = box
        form.addRow(tr(label) + (", deg" if key == "angle" else ", mm"), box)  # i18n-ok: a translated label, its unit
    layout.addLayout(form)
    status = QtWidgets.QLabel("", dialog)
    status.setObjectName("FoamCADSketchTextStatus")
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    buttons.setObjectName("FoamCADSketchTextButtons")
    layout.addWidget(buttons)

    from pivy import coin  # noqa: PLC0415

    view = None
    try:
        view = FoamGui.activeDocument().activeView()
        graph = view.getSceneGraph()
    except Exception:  # noqa: BLE001 - no 3D view: no preview
        graph = None
    root = coin.SoAnnotation()
    root.setName("FoamCADSketchTextPreview")
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    colour = coin.SoBaseColor()
    colour.rgb = (0.1, 0.6, 1.0)
    shapes = coin.SoSeparator()
    for child in (pick, colour, shapes):
        root.addChild(child)
    if graph is not None:
        graph.ref()  # BUG-4825: the view may be closed before the dialog takes its preview out
        graph.addChild(root)
    dialog._foamcad_preview = {"root": root, "lines": 0}

    def font_value():
        chosen = font.currentText()
        return BUNDLED if chosen == tr(BUNDLED) else chosen

    def values():
        return {"text": text.text(), "height": height.value(), "font": font_value(),
                "x": spins["x"].value(), "y": spins["y"].value(),
                "tracking": spins["tracking"].value(), "angle": spins["angle"].value()}

    def preview(*_args):
        shapes.removeAllChildren()
        dialog._foamcad_preview["lines"] = 0
        if not text.text().strip():
            return
        try:
            lines = preview_points(values(), sketch.getGlobalPlacement())
        except Exception as exc:  # noqa: BLE001 - the status line says why
            status.setText(str(exc))
            return
        status.setText("")
        coords = coin.SoCoordinate3()
        flat = [p for line in lines for p in line]
        coords.point.setValues(0, len(flat), flat)
        strip = coin.SoLineSet()
        strip.numVertices.setValues(0, len(lines), [len(line) for line in lines])
        shapes.addChild(coords)
        shapes.addChild(strip)
        dialog._foamcad_preview["lines"] = len(lines)

    def chosen(index):
        note = ""
        if index > 0:
            now, note = text_now(sketch, groups[index - 1])  # F-4-3: where the letters stand
            v = group_values(now)
            text.setText(v["text"])
            set_exact(height, v["height"])
            font.setEditText(tr(BUNDLED) if v["font"] == BUNDLED else v["font"])
            for key in ("x", "y", "tracking", "angle"):
                set_exact(spins[key], v[key])
        refused.clear()
        preview()
        if note:
            status.setText(kernel_words(note))

    def drop():
        if graph is not None:
            graph.removeChild(root)
            graph.unref()

    refused = {}  # BUG-4863: box -> why its typed text is no value

    def watch_typed(box, event):
        """Said here: on Enter and on leaving the box Qt puts the old number back without a signal."""
        enter = event.type() == QtCore.QEvent.KeyPress and event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)
        if enter or event.type() == QtCore.QEvent.FocusOut:
            problem = box._foamcad_problem()
            if problem:
                status.setText(tr(problem))
                if not enter:
                    refused[box] = problem
            return enter and bool(problem)  # the text stays in the box to be put right
        return False

    chooser.currentIndexChanged.connect(chosen)
    text.textChanged.connect(preview)
    height.valueChanged.connect(preview)
    font.currentTextChanged.connect(preview)
    for box in spins.values():
        box.valueChanged.connect(preview)
    typed_filter = _event_filter(watch_typed, dialog)
    for box in (height, *spins.values()):
        box.installEventFilter(typed_filter)
        box.valueChanged.connect(lambda _value, box=box: refused.pop(box, None))
    dialog.finished.connect(lambda _r: drop())
    job = PendingCommit()
    dialog.finished.connect(lambda _r: job.close())

    def in_front():
        document = FoamApp.ActiveDocument
        return document is not None and document.Name == document_name

    def leave():
        if not job.closed and not in_front() and not in_command():  # BUG-4927: not for an agent's view call
            dialog.reject()

    class Watch:
        """BUG-4825: the dialog closes when another document comes to the front or its own is closed. Looked at
        once the change is over, so a document that is only activated in passing does not count."""

        def slotActivateDocument(self, _document):  # noqa: N802 - FoamCAD API
            QtCore.QTimer.singleShot(0, leave)

        slotDeletedDocument = slotActivateDocument  # noqa: N815 - FoamCAD API

    watch = Watch()
    FoamGui.addDocumentObserver(watch)
    dialog.finished.connect(lambda _r: FoamGui.removeDocumentObserver(watch))
    ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)

    def commit():
        if refused:
            status.setText(tr("%s. The value before it is kept.") % "; ".join(refused.values()))
            refused.clear()
            return
        if not in_front() or FoamApp.ActiveDocument.getObject(sketch_name) is None:
            status.setText(tr("The sketch of this text is not in the document in front any more."))
            return
        try:
            params = text_params({"text": text.text(), "height": height.value(), "font": font_value(),
                                  "x": spins["x"].value(), "y": spins["y"].value(),
                                  "tracking": spins["tracking"].value(), "angle": spins["angle"].value()},
                                 sketch_name, edit=chooser.currentIndex() or None)
        except ValueError as exc:
            status.setText(str(exc))
            return
        def done(result):   # 2D.2: once its worker ends
            if job.closed:
                return  # BUG-3497: closed while it ran; the closing cancelled it
            ok.setEnabled(True)
            if result.succeeded:
                dialog.accept()
            else:
                status.setText(kernel_words(result.message))
                user_error(tr("[FoamCAD] Sketch Text: %s\n") % kernel_words(result.message))

        value = invoke(OP, then=done, **params)
        if value is None:
            status.setText(tr("no active document"))
            return
        if pending(value):
            job.started(value)
            ok.setEnabled(False)
            status.setText(tr("Working in the background…"))
            return

    buttons.accepted.connect(commit)
    buttons.rejected.connect(dialog.reject)
    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    dialog.show()
    text.setFocus()
    return dialog
