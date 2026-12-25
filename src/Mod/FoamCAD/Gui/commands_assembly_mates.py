# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly mates, patterns, replace, interference, BOM, explode steps and motion (A8).

Cards are plain Qt dialogs over facade operations: nothing here edits a shape.
Every card shows all the options of its operation, previews or reports before it
commits, and a refusal stays in the card as text (the card is not closed).
"""

from __future__ import annotations

import re

import FoamApp
import FoamGui
from foamcad.facade.envelope import ExecutionMode, Quantity
from foamcad.cad import assembly_configs, assembly_mates, assembly_tools

try:
    from .commands import invoke
    from .commands_assembly import (_AssemblyCommand, _execute, _joint_assembly, _joint_picks, refusal, when_done,
                                    _owned, _selection, _user_words, insert_loose, inserted_link,
                                    resolve_assembly)
    from .assembly_context import display_name, is_assembly, is_joint, is_occurrence, loose_root
    from . import assembly_card_host as card_host
    from .options_host import stays_open
    from . import assembly_ui, occurrences_behind
except ImportError:  # pragma: no cover - standalone adapter audits
    from commands import invoke
    from commands_assembly import (_AssemblyCommand, _execute, _joint_assembly, _joint_picks, refusal, when_done,
                                   _owned, _selection, _user_words, insert_loose, inserted_link,
                                   resolve_assembly)
    from assembly_context import display_name, is_assembly, is_joint, is_occurrence, loose_root
    import assembly_card_host as card_host
    from options_host import stays_open
    import assembly_ui
    import occurrences_behind
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from .number_box import number_spin_box, plain
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    from number_box import number_spin_box, plain  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]

AXES = ("X", "Y", "Z", "-X", "-Y", "-Z")
PICKED_EDGE = "picked-edge"  # combo data of the direction set from a picked edge (its label is translated)


def _mm(value):
    return Quantity(float(value), "mm")


def _deg(value):
    return Quantity(float(value), "deg")


def _quantity_text(text, unit):
    """'12', '12 mm' or '' -> Quantity, or None when empty."""
    text = str(text).strip()
    if not text:
        return None
    if not any(c.isalpha() or c == "°" for c in text):
        text = f"{text} {unit}"
    value = FoamApp.Units.Quantity(text).getValueAs(unit)
    return Quantity(float(getattr(value, "Value", value)), unit)


def _card(object_name, title):
    QtCore, QtWidgets = assembly_ui.qt()
    main = FoamGui.getMainWindow()
    for old in main.findChildren(QtWidgets.QDialog, object_name) if main is not None else ():
        old.close()  # M7 D-B054-1: one card per tool; the new one replaces the earlier (and its old numbers)
    dialog = QtWidgets.QDialog(main)
    dialog.setObjectName(object_name)
    dialog.setWindowTitle(title)
    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    return QtCore, QtWidgets, dialog


def _spin(QtWidgets, parent, name, value=0.0, low=-1e6, high=1e6, suffix=" mm", decimals=3):
    box = number_spin_box(parent)
    box.setObjectName(name)
    box.setAccessibleName(name)
    box.setRange(low, high)
    box.setDecimals(decimals)
    if suffix:
        box.setSuffix(suffix)
    box.setValue(value)
    return box


def _count(QtWidgets, parent, name, value, low=1, high=10000):
    box = QtWidgets.QSpinBox(parent)
    box.setObjectName(name)
    box.setAccessibleName(name)
    box.setRange(low, high)
    box.setValue(value)
    return box


def _combo(QtWidgets, parent, name, items, translate=True):
    """A combo whose entries show ``tr(label)`` (BUG-2459) and carry the untranslated value as item data:
    read it with ``currentData()``, select with ``findData``. ``items``: labels, or (label, value) pairs;
    ``translate=False`` for model names (occurrences, joints, configurations), which are data."""
    box = QtWidgets.QComboBox(parent)
    box.setObjectName(name)
    box.setAccessibleName(name)
    for item in items:
        label, value = item if isinstance(item, tuple) else (item, item)
        box.addItem(tr(label) if translate else label, value)
    return box


def _buttons(QtWidgets, dialog, ok_text):
    box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    box.button(QtWidgets.QDialogButtonBox.Ok).setText(ok_text)
    box.button(QtWidgets.QDialogButtonBox.Ok).setObjectName("FoamCADCardOk")
    box.rejected.connect(dialog.reject)
    return box


def _status(QtWidgets, dialog, name, text=""):
    label = QtWidgets.QLabel(text, dialog)
    label.setObjectName(name)
    label.setWordWrap(True)
    _keep_whole(label)
    return label


def _keep_whole(label):
    """BUG-4708: a status line shows its whole text. A form layout gives a wrapped label the height of one line and
    cut a longer message off; the label now asks for the height its text needs at its width, on every setText.
    While a button of the card is held down the height waits for its release: a text that arrives then (the mate
    inference ending) moved Done from under the pointer and the release missed it, so Done did nothing (P35FIX)."""
    plain = label.setText

    def fit():
        try:
            if not label.isVisible():
                return
            if _held(label):
                assembly_ui.qt()[0].QTimer.singleShot(50, fit)
                return
            height = label.heightForWidth(label.width()) if label.text() else 0
            if height >= 0 and height != label.minimumHeight():
                label.setMinimumHeight(height)
        except (RuntimeError, AttributeError, TypeError):  # the card closed, or a test's stand-in label
            pass

    pending = []    # r116: the newest text set while a button of the card is held

    def flush():
        try:
            if _held(label):
                assembly_ui.qt()[0].QTimer.singleShot(50, flush)
                return
        except (RuntimeError, AttributeError, TypeError):  # the card closed meanwhile
            pending.clear()
            return
        if pending:
            set_text(pending.pop())

    def set_text(text):
        try:
            # r116: the text itself waits too. An empty line given its first text grew the label's own size hint and
            # moved Done by a pixel while held, though the height fit waited (the inference ending late, under load)
            if label.isVisible() and _held(label):
                if not pending:
                    assembly_ui.qt()[0].QTimer.singleShot(50, flush)
                pending[:] = [text]
                return
        except (RuntimeError, AttributeError, TypeError):
            pass
        pending.clear()  # a newer text wins over one still waiting
        plain(text)
        try:
            if label.isVisible():
                fit()
            else:  # set while the card is being built: fitted once it is on screen
                assembly_ui.qt()[0].QTimer.singleShot(0, fit)
        except (RuntimeError, AttributeError, TypeError):
            pass

    label.setText = set_text


def _held(widget):
    """Whether a button of *widget*'s card is held down (pressed, not yet released) or a list of it is open."""
    widgets, card = assembly_ui.qt()[1], widget.window()
    return (any(button.isDown() for button in card.findChildren(widgets.QAbstractButton))
            or any(combo.view().isVisible() for combo in card.findChildren(widgets.QComboBox)))


def _after_release(widget, fn):
    """r116: run *fn* now, or once no button of *widget*'s card is held. The mate inference landing between Done's
    press and release switches the type and shows or hides its rows (`adapt`): Done would move from under the
    pointer. BUG-4959: nor while the type list is open, where it took the place of the type being picked."""
    try:
        if _held(widget):
            assembly_ui.qt()[0].QTimer.singleShot(50, lambda: _after_release(widget, fn))
            return
    except (RuntimeError, AttributeError, TypeError):  # the card closed meanwhile: nothing to update
        return
    fn()


def _show(dialog, outside=False):
    assembly_ui.beside_view(dialog, outside)  # M7 D-B052-6/D-B055-1: at the side of the view, not over the model
    dialog.show()
    dialog.raise_()
    assembly_ui.front(dialog)  # opened from a drop-down: it takes the keyboard (D9 Esc / Enter)
    return dialog


# ----------------------------------------------------------------------- Mate

MATE_FIELDS = {  # which value rows each mate shows
    "Distance": ("distance",), "Angle": ("angle",), "Width": (), "Symmetric": (),
}
MATE_ROLES = {"Symmetric": ("Symmetry plane",), "Width": ("Tab face 1", "Tab face 2")}
HINGE_ROLES = ("Hinge axis on part 1", "Hinge axis on part 2")


def next_mate_slot(filled, shown):
    """Index of the first empty reference among the *shown* slots, None when all are filled (A5-01)."""
    for index in range(shown):
        if not str(filled[index]).strip():
            return index
    return None


def pick_reference(top, sub):
    """A view pick (selection object, sub-path) as the mate reference text the facade resolves."""
    sub = str(sub or "").rstrip(".")
    return top + ("." + sub if sub else "")


_ELEMENT = re.compile(r"(Face|Edge|Vertex)(\d+)")


def _reference_names(reference):
    """The dotted names of a mate reference without the mapped element name a view pick carries
    ("Body.Pad.;#14:1;:G0;XTR;:Hf89:8,F.Face6" -> Body, Pad, Face6)."""
    names = [name for name in str(reference or "").strip().split(".") if name]
    mapped = next((index for index, name in enumerate(names) if name.startswith(";")), None)
    if mapped is not None:
        names = names[:mapped] + [name for name in names[-1:] if not name.startswith(";")]
    return names


def _reference_objects(document, names):
    """The document objects the leading names of a reference are, up to the first name that is none."""
    objects = []
    for name in names:
        obj = document.getObject(name) if document is not None else None
        if obj is None:
            break
        objects.append(obj)
    return objects


def reference_label(reference, document):
    """BUG-4709: a mate reference as its field shows it, "<component label> / Face 6". The reference itself (with
    its mapped name) stays the stored value the facade gets. A text that names no object is returned as it is."""
    names = _reference_names(reference)
    element = _ELEMENT.fullmatch(names[-1]) if names else None
    objects = _reference_objects(document, names[:-1] if element else names)
    if not objects:
        return str(reference or "").strip()
    carrier = next((obj for obj in objects if not is_assembly(obj)), objects[-1])
    label = str(getattr(carrier, "Label", "") or carrier.Name)
    return "%s / %s %s" % (label, tr(element.group(1)), element.group(2)) if element else label


def held_reference(text, reference, label):
    """BUG-4709: the reference a field stands for (pure): the stored one while the field still shows its label,
    else what was typed over it."""
    text = str(text or "").strip()
    return reference if reference and text == label else text


def loose_reference(reference, document, assembly):
    """BUG-4708: the part behind a mate reference that the assembly does not hold (a body or component at the
    document root), or None. A reference that names the assembly, or no object, is left to the operation."""
    objects = _reference_objects(document, _reference_names(reference))
    if not objects or assembly in objects:
        return None
    return loose_root(objects[0])


def occurrence_reference(reference, part_name, link_name):
    """BUG-4708: a reference on the loose part ``part_name`` as the same element of its occurrence ``link_name``
    (pure): the names below the part, mapped name included, follow the occurrence."""
    names = [name for name in str(reference or "").strip().split(".") if name]
    rest = names[names.index(part_name) + 1:] if part_name in names else names
    return ".".join([link_name] + rest)


def extra_roles(mate, limits):
    """What the third and fourth reference of *mate* are, in order (pure). BUG-4756: an Angle with a limit turns about a
    hinge axis, so it takes the axis on each part."""
    if assembly_mates.is_range_angle(mate, limits):
        return HINGE_ROLES
    return MATE_ROLES.get(mate, ())


def mate_request(mate, refs, distance=None, angle=None, flip=False, keep=False, limits=None, name=""):
    """(params, problem) for CAD.ASSEMBLY.MATE.CREATE; the preview and the commit send the same request (A5-02).
    A distance or angle of None is left out: the operation then takes the one the parts stand at (BUG-4959)."""
    refs = [str(text).strip() for text in refs]
    if not refs[0] or not refs[1]:
        return None, tr("Pick two references (faces, edges, points or components).")
    params = {"mate_type": mate, "reference1": refs[0], "reference2": refs[1]}
    limits = limits or {}
    for key, reference, role in zip(("reference3", "reference4"), refs[2:], extra_roles(mate, limits)):
        if not reference:
            shown = tr(role)
            shown = shown.lower() if shown == role else shown  # a German noun keeps its capital
            return None, tr("{mate} needs the {roles} reference.").format(mate=tr(mate), roles=shown)
        params[key] = reference
    # BUG-4757: a range replaces the one value; the operation refuses both
    if mate == "Distance" and distance is not None and not assembly_mates.is_range_distance(mate, limits):
        params["distance"] = _mm(distance)
    if mate == "Angle" and angle is not None and not assembly_mates.is_range_angle(mate, limits):
        params["angle"] = _deg(angle)
    if flip:
        params["flip"] = True
    if keep:
        params["keep_position"] = True
    for key, value in limits.items():
        if key in assembly_mates.LIMITS.get(mate, ()) and value is not None:
            params[key] = value
    if str(name).strip():  # PLAN-021 A5-17: the mate's name; blank lets the operation name it after its type
        params["name"] = str(name).strip()
    return params, ""


def _quiet_selection():
    """True while a preview clears and restores the selection (toolmode.selection_quiet): not a user pick."""
    try:
        from . import toolmode
    except ImportError:  # pragma: no cover - standalone adapter audits
        try:
            import toolmode
        except ImportError:
            return False
    return bool(getattr(toolmode, "_FIRING", [False])[0])


def mate_card(assembly, references, on_apply):
    """Mate card. The type opens on what the two picks suggest, not on Fixed.

    PLAN-021 A5-01/A5-02: references are picked in the view (each row has a Pick button; with none armed a pick
    fills the first empty row), the solved result previews live, and the card of a double-clicked tool stays
    open after Mate for the next pair (OD-1). Esc stops picking first and closes the card the second time; Enter commits.
    """
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyMateCard", tr("Mate in {display_name}").format(
                                                                     display_name=display_name(assembly)))
    form = QtWidgets.QFormLayout(dialog)
    form.addRow(tr("Assembly"), QtWidgets.QLabel(display_name(assembly), dialog))
    refs, rows, picks = [], [], []
    for index in range(4):
        row = QtWidgets.QWidget(dialog)
        line = QtWidgets.QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        edit = QtWidgets.QLineEdit(row)
        edit.setObjectName(f"FoamCADMateRef{index + 1}")
        edit.setAccessibleName(f"Mate reference {index + 1}")
        edit.setPlaceholderText(tr("Pick in the view, or OccurrenceName.Face1"))
        pick = QtWidgets.QPushButton(tr("Pick"), row)
        pick.setObjectName(f"FoamCADMatePick{index + 1}")
        pick.setCheckable(True)
        pick.setToolTip(tr("The next face, edge, point or component picked in the view fills this reference"))
        line.addWidget(edit)
        line.addWidget(pick)
        refs.append(edit)
        rows.append(row)
        picks.append(pick)
    document = assembly.Document
    held = [("", "")] * 4  # BUG-4709: per field, the stored reference and the label shown for it

    def set_ref(slot, reference):
        """The field shows "<component> / Face N"; the reference itself is kept for the operation."""
        reference = str(reference or "").strip()
        held[slot] = (reference, reference_label(reference, document) if reference else "")
        refs[slot].setText(held[slot][1])

    def ref(slot):
        return held_reference(refs[slot].text(), *held[slot])

    for slot, reference in enumerate(references[:4]):
        set_ref(slot, reference)
    dialog._foamcad_references = lambda: [ref(slot) for slot in range(4)]
    form.addRow(tr("First reference"), rows[0])
    form.addRow(tr("Second reference"), rows[1])
    swap = QtWidgets.QPushButton(tr("Swap references"), dialog)
    swap.clicked.connect(lambda: (lambda a, b: (set_ref(0, b), set_ref(1, a)))(ref(0), ref(1)))
    form.addRow(tr("Orientation"), swap)
    third = QtWidgets.QLabel("", dialog)
    fourth = QtWidgets.QLabel("", dialog)
    form.addRow(third, rows[2])
    form.addRow(fourth, rows[3])
    kind = _combo(QtWidgets, dialog, "FoamCADMateType", assembly_mates.MATE_TYPES)
    form.addRow(tr("Mate type"), kind)
    inferred = _status(QtWidgets, dialog, "FoamCADMateInferred",
                       tr("Pick two faces, edges or points: the mate type is inferred."))
    form.addRow(inferred)
    distance = _spin(QtWidgets, dialog, "FoamCADMateDistance", 0.0)
    angle = _spin(QtWidgets, dialog, "FoamCADMateAngle", 0.0, -360.0, 360.0, " °")
    form.addRow(tr("Distance"), distance)
    form.addRow(tr("Angle"), angle)
    limits = {}
    for name, label, unit in (("length_min", "Travel min", "mm"), ("length_max", "Travel max", "mm"),
                              ("angle_min", "Angle min", "deg"),
                              ("angle_max", "Angle max", "deg")):  # i18n-ok: unit symbols
        edit = QtWidgets.QLineEdit(dialog)
        edit.setObjectName("FoamCADMate_" + name)
        edit.setAccessibleName(tr("Mate {label}").format(label=tr(label).lower()))
        edit.setPlaceholderText(tr("optional limit, e.g. 0 {unit}").format(unit=unit))
        limits[name] = (edit, unit)
        form.addRow(tr(label), edit)
    flip = QtWidgets.QCheckBox(tr("Flip (other side / opposite direction)"), dialog)
    flip.setObjectName("FoamCADMateFlip")
    form.addRow(tr("Orientation"), flip)
    keep = QtWidgets.QCheckBox(tr("Keep parts where they are (do not snap)"), dialog)
    keep.setObjectName("FoamCADMateKeepPosition")
    form.addRow(tr("Position"), keep)
    mate_name = QtWidgets.QLineEdit(dialog)  # A5-17
    mate_name.setObjectName("FoamCADMateName")
    mate_name.setPlaceholderText(tr("named after its type"))
    form.addRow(tr("Name"), mate_name)
    error = _status(QtWidgets, dialog, "FoamCADMateStatus")
    form.addRow(error)
    insert = QtWidgets.QPushButton("", dialog)  # BUG-4708: shown for a reference on a part the assembly does not hold
    insert.setObjectName("FoamCADMateInsertLoose")
    insert.setToolTip(tr("Adds the part to the assembly as a component where it stands, and keeps the picked "
                         "reference on it"))
    insert.setVisible(False)
    form.addRow(insert)
    buttons = _buttons(QtWidgets, dialog, tr("Mate"))
    form.addRow(buttons)
    state = {"manual": False, "suggested": None, "armed": None, "observer": None, "made": 0}
    values = {"distance_mm": distance, "angle_deg": angle}
    typed = set()  # BUG-4959: the values the user gave

    def value(key):
        """The value the user gave; None for a measured one: the operation measures it, with its side (F-6-34)."""
        return values[key].value() if key in typed else None

    def roles_shown():
        typed = {name: edit.text().strip() or None for name, (edit, _unit) in limits.items()}
        return extra_roles(kind.currentData(), typed)

    def shown_slots():
        return 2 + len(roles_shown())

    def arm(index):
        state["armed"] = index
        for slot, button in enumerate(picks):
            button.blockSignals(True)
            button.setChecked(slot == index)
            button.blockSignals(False)

    def arm_next():
        arm(next_mate_slot([edit.text() for edit in refs], shown_slots()))

    for slot, button in enumerate(picks):
        button.toggled.connect(lambda on, slot=slot: arm(slot if on else None))

    def take_pick(top, sub):
        """A view pick fills the armed row, else the first empty one; then the next empty row is armed."""
        if _quiet_selection():
            return
        reference = pick_reference(top, sub)
        texts = [ref(slot) for slot in range(4)]
        if reference in texts[:shown_slots()]:
            return  # the same entity again (or a preview restoring the selection)
        slot = state["armed"] if state["armed"] is not None else next_mate_slot(texts, shown_slots())
        if slot is None:
            return
        set_ref(slot, reference)
        arm_next()

    class _Picks:  # card-local: framework pick fields live in options docks; this card shows/hides role rows per mate
        def addSelection(self, _doc, obj, sub, _point=None):  # noqa: N802 - selection observer API
            try:
                take_pick(obj, sub)
            except RuntimeError:  # the card closed under the event
                pass

    def adapt():
        mate = kind.currentData()
        roles = roles_shown()
        for slot, (label, row) in enumerate(((third, rows[2]), (fourth, rows[3]))):
            shown = slot < len(roles)
            label.setText(tr(roles[slot]) if shown else "")
            label.setVisible(shown)
            row.setVisible(shown)
        wanted = MATE_FIELDS.get(mate, ())
        for name, widget in (("distance", distance), ("angle", angle)):
            widget.setVisible(name in wanted)
            row_label = form.labelForField(widget)
            if row_label is not None:
                row_label.setVisible(name in wanted)
        allowed = assembly_mates.LIMITS.get(mate, ())
        for name, (edit, _unit) in limits.items():
            edit.setVisible(name in allowed)
            row_label = form.labelForField(edit)
            if row_label is not None:
                row_label.setVisible(name in allowed)

    def infer():
        first, second = ref(0), ref(1)
        if not first or not second or state.get("loose"):
            return
        try:
            invoke("CAD.ASSEMBLY.MATE.INFER", then=inferred_done, assembly=assembly.Name,
                   reference1=first, reference2=second)
        except Exception as exc:
            inferred.setText(tr("Cannot infer a mate yet: {exc}").format(exc=_user_words(exc)))

    def inferred_done(result):
        # 2D.2: the inference runs in a worker; the dialog updates when it ends (and not at all once it is closed).
        # r116: never while a card button is held (Done would move from under the pointer)
        _after_release(inferred, lambda: _inferred_now(result))

    def _inferred_now(result):
        try:
            if result is None or not result.succeeded:
                inferred.setText(tr("Cannot infer a mate yet: {message}").format(
                                     message=_user_words(getattr(result, "message", "inference failed"))))
                return
            show_inferred(result.artifacts[-1].payload)
        except RuntimeError:   # the dialog's widgets were deleted while the worker ran
            pass

    def show_inferred(payload):
        state["suggested"] = payload["mate"]
        flag = "" if payload["supported"] else tr(" (not supported natively)")
        inferred.setText(tr("Inferred: {mate}{flag}. {reason}").format(
                             mate=payload['mate'], flag=flag, reason=payload['reason']))
        if not state["manual"] and payload["mate"] in assembly_mates.MATE_TYPES:
            kind.blockSignals(True)
            kind.setCurrentIndex(assembly_mates.MATE_TYPES.index(payload["mate"]))
            kind.blockSignals(False)
            adapt()
            preview_timer.start()  # the preview follows the inferred type
        for key, box in values.items():
            # the measured value, whichever type is shown, unless the user has given one: a late answer or a swap
            # never replaces it (BUG-4935)
            if payload.get(key) is not None and key not in typed:
                box.setValue(payload[key])
                typed.discard(key)

    for key, box in values.items():
        box.valueChanged.connect(lambda _v, key=key: typed.add(key))
        box.lineEdit().textEdited.connect(lambda _t, key=key: typed.add(key))  # the shown number typed again

    timer = QtCore.QTimer(dialog)
    timer.setSingleShot(True)
    timer.setInterval(100)
    timer.timeout.connect(infer)
    for edit in refs[:2]:  # BUG-3690: a type the user chose stays; the inference is then only the hint shown
        edit.textChanged.connect(lambda _t: timer.start())
    kind.activated.connect(lambda _i: (state.update(manual=True), adapt(), arm_next()))

    def request():
        """(params, problem) from the card; a bad limit is a problem, not an exception."""
        values = {}
        for name in assembly_mates.LIMITS.get(kind.currentData(), ()):
            edit, unit = limits[name]
            try:
                values[name] = _quantity_text(plain(edit, edit.text()), unit)
            except Exception as exc:  # noqa: BLE001 - shown in the card
                return None, f"{name}: {exc}"
        return mate_request(kind.currentData(), [ref(slot) for slot in range(4)], value("distance_mm"), value("angle_deg"),
                            flip.isChecked(), keep.isChecked(), values, mate_name.text())

    def clear_preview():
        state["asked"] = None  # an answer still on its way is not shown any more
        try:
            from .preview import clear
        except ImportError:  # pragma: no cover - standalone adapter audits
            try:
                from preview import clear
            except ImportError:
                return
        clear()

    def show_preview():
        """A5-02: the solved mate on a private copy of the assembly; the model is unchanged until Mate."""
        params, problem = request()
        clear_preview()
        if state.get("loose"):
            return  # BUG-4708: said in the card with the Insert button; the operation's refusal is not shown
        if state.pop("preview_refused", False):
            error.setText("")  # BUG-3022: a refusal is about the references it was given, not these
        if problem:
            return
        try:
            from .commands import preview as solve_preview
            from .preview_jobs import asynchronous
        except ImportError:  # pragma: no cover - standalone adapter audits
            from commands import preview as solve_preview
            from preview_jobs import asynchronous
        asked = state["asked"] = object()

        def answered(result):
            """BUG-4777: now, or from the background lane; only the newest request speaks."""
            if state["asked"] is asked and getattr(getattr(result, "status", None), "value", "") in (
                    "FAILED", "CANCELLED", "ROLLED_BACK"):
                error.setText(tr("The mate does not solve: {message}").format(
                    message=_user_words(getattr(result, "message", "") or "")))
                state["preview_refused"] = True

        try:
            with asynchronous(answered):
                result = solve_preview("CAD.ASSEMBLY.MATE.CREATE", assembly=assembly.Name, **params)
        except Exception as exc:  # noqa: BLE001 - the card reports it; Mate still decides
            error.setText(tr("No preview: {exc}").format(exc=_user_words(exc)))
            state["preview_refused"] = True
            return
        answered(result)  # RUNNING: the answer comes later

    preview_timer = QtCore.QTimer(dialog)
    preview_timer.setSingleShot(True)
    preview_timer.setInterval(250)
    preview_timer.timeout.connect(show_preview)
    def show_loose():
        """BUG-4708: a reference on a body the assembly does not hold is said in the user's words, whole, with
        the way on (Insert); the operation's own refusal named its id and internal object names. True when one
        of the shown references is such a body."""
        found = next((part for part in (loose_reference(ref(slot), document, assembly)
                                        for slot in range(shown_slots())) if part is not None), None)
        was, state["loose"] = state.get("loose"), found.Name if found is not None else None
        insert.setVisible(found is not None)
        if found is not None:
            state.pop("preview_refused", None)
            label = str(found.Label)
            error.setText(tr("{label} is not in the assembly: insert it first.").format(label=label))
            insert.setText(tr("Insert {label}").format(label=label))
        elif was:
            error.setText("")
        return found is not None

    def insert_clicked():
        name = state.get("loose")
        part = document.getObject(name) if name else None
        if part is None:
            return
        label = str(part.Label)
        try:
            result = insert_loose(assembly, part)
        except Exception as exc:  # noqa: BLE001 - shown in the card
            error.setText(_user_words(exc))
            return
        insert.setEnabled(False)
        error.setText(tr("Inserting {label}…").format(label=label))

        def inserted(done):  # now, or when the worker ends; None = refused (already reported)
            try:
                insert.setEnabled(True)
                link = inserted_link(done)
                if not link:
                    error.setText(tr("{label} was not inserted (see the report).").format(label=label))
                    return
                for slot in range(4):  # the picked element, now on the occurrence
                    reference = ref(slot)
                    if reference and loose_reference(reference, document, assembly) is part:
                        set_ref(slot, occurrence_reference(reference, name, link))
                show_loose()
            except RuntimeError:  # the card was closed while the worker ran
                pass

        when_done(result, inserted)

    insert.clicked.connect(insert_clicked)

    def reference_changed(_text):
        # P24-W6C3: a reference filled by a view pick is new input as a typed one is. An empty canvas click before
        # the picks was refused ("Pick two references") and left OK disabled; only typed edits cleared that.
        clear = getattr(dialog, "_foamcad_clear_invalid", None)
        if clear is not None:
            clear()
        show_loose()
        preview_timer.start()

    for edit in refs:
        edit.textChanged.connect(reference_changed)

    def limit_changed(_text):
        before = shown_slots(), rows[2].isVisible()
        adapt()  # BUG-4756: an Angle range shows the rows of its hinge axes
        if before != (shown_slots(), rows[2].isVisible()):
            arm_next()
        preview_timer.start()

    for widget in [edit for edit, _unit in limits.values()]:
        widget.textChanged.connect(limit_changed)
    for signal in (kind.currentIndexChanged, distance.valueChanged, angle.valueChanged, flip.toggled, keep.toggled):
        signal.connect(lambda *_a: preview_timer.start())

    def apply():
        params, problem = request()
        if not problem and show_loose():
            problem = error.text()
        if problem:
            dialog._foamcad_set_invalid(problem)
            return
        preview_timer.stop()
        clear_preview()
        try:
            result = on_apply(params)
        except Exception as exc:
            dialog._foamcad_set_invalid(tr("Mate could not be created: {exc}").format(exc=_user_words(exc)))
            return
        error.setText(tr("Creating the mate…"))

        def made(done):  # now, or when the worker ends (Receipt rule); None = refused (already reported)
            try:
                if done is None and hasattr(result, "add_done_callback"):
                    dialog._foamcad_set_invalid(  # BUG-4979: the reason, as a refusal without a worker shows it
                        tr("Mate could not be created: {exc}").format(exc=refusal(result)))
                    return
                if not stays_open():  # OD-1: a single click makes one mate
                    dialog.accept()
                    return
                state["made"] += 1
                mate_name.clear()  # the next mate of the loop is named afresh
                for edit in refs:
                    edit.blockSignals(True)
                    edit.clear()
                    edit.blockSignals(False)
                held[:] = [("", "")] * 4
                state["manual"] = False
                typed.clear()
                arm(0)
                error.setText(tr("Mate {made} created ({mate_type}). Pick the next two references, or Close.").format(
                                  made=state['made'], mate_type=params['mate_type']))
                buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr("Close"))
            except RuntimeError:  # the card was closed while the worker ran
                pass

        when_done(result, made)

    # BUG-3188 / D9: one Esc closes the card while it is picking too (picking is part of the tool, contract C10)

    def finished(_result=None):
        timer.stop()
        preview_timer.stop()
        clear_preview()
        observer, state["observer"] = state["observer"], None
        if observer is not None:
            try:
                FoamGui.Selection.removeObserver(observer)
            except Exception:  # noqa: BLE001 - already gone with the document
                pass

    buttons.accepted.connect(lambda: dialog._foamcad_commit(apply))
    adapt()
    show_loose()
    arm_next()
    timer.start()
    preview_timer.start()
    card_host.adopt(dialog, error, buttons.button(QtWidgets.QDialogButtonBox.Ok))
    try:
        state["observer"] = _Picks()
        FoamGui.Selection.addObserver(state["observer"], 0)  # BUG-3465: unresolved, as the joint card
    except Exception:  # noqa: BLE001 - no selection service (adapter audits): typed references only
        state["observer"] = None
    dialog.finished.connect(finished)
    return _show(dialog)


class AssemblyMate(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.MATE.CREATE"
    menu_text = "Mate…"
    tool_tip = ("Pick two faces, edges or points and mate them. The mate type is inferred "
                "(Coincident, Concentric, Tangent, Parallel, Perpendicular, Angle...); Distance, "
                "Angle, Symmetric, Width and limits are options of the card")
    icon_key = "jplanar"

    def Activated(self):
        try:
            rows = FoamGui.Selection.getSelectionEx("", 0)
        except TypeError:
            rows = FoamGui.Selection.getSelectionEx()
        # A selected assembly names where the mate goes; it is not a mate reference (A5-01).
        picks = [pick for pick in _joint_picks(rows)
                 if pick[2] or not is_assembly(pick[0].getObject(pick[1]) if pick[0] is not None else None)][:4]
        refs = tuple(pick_reference(top, sub) for _doc, top, sub in picks)
        assembly = _joint_assembly(picks[:2]) or resolve_assembly()
        if assembly is None:
            return
        mate_card(assembly, refs,
                  lambda params: _execute(self.operation_id, assembly=assembly.Name, **params))


# -------------------------------------------------------------------- Pattern

def _occurrence_names(assembly):
    return [obj.Name for obj in getattr(assembly, "Group", ()) if is_occurrence(obj)]


def _num(value):
    return float(value)  # a Quantity in mm / deg whatever unit it was typed in (BUG-2427)


def edge_direction(start, end):
    """The unit vector of a straight edge from ``start`` to ``end`` (pure; a picked edge sets a direction)."""
    vec = [b - a for a, b in zip(start, end)]
    length = sum(v * v for v in vec) ** 0.5
    if length < 1e-12:
        raise ValueError(tr("the picked edge has no length"))
    return tuple(round(v / length, 9) for v in vec)


def pattern_moves(params):
    """PLAN-021 A5-07: the instance moves a pattern request makes, in the assembly frame, from the same
    ``assembly_tools.pattern_placements`` the operation uses (pure): ("t", translation) for linear,
    ("r", axis, angle_deg, centre) for circular; mirror shows no ghost ([])."""
    kind = params.get("kind")
    count = int(params.get("count", 2))
    if kind == "linear":
        second = params.get("direction2")
        rows = assembly_tools.pattern_placements(
            "linear", count, direction=assembly_tools.parse_direction(params.get("direction", "X")),
            spacing=_num(params["spacing"]),
            direction2=assembly_tools.parse_direction(second, "direction2") if second is not None else None,
            spacing2=_num(params.get("spacing2", 0.0)), count2=int(params.get("count2", 1)))
        return [("t", tuple(row["translation"])) for row in rows]
    if kind == "circular":
        axis = assembly_tools.parse_direction(params.get("axis", "Z"), "axis")
        centre = tuple(_num(v) for v in params.get("center", (0.0, 0.0, 0.0)))
        rows = assembly_tools.pattern_placements("circular", count, axis=axis, centre=centre,
                                                 angle_deg=_num(params.get("angle", 360.0)))
        return [("r", axis, row["angle_deg"], centre) for row in rows]
    return []


def _picked_edge():  # pragma: no cover - GUI
    """The edge picked in the view, world frame: ("line", (start, end)) or ("circle", (axis, centre)); else None."""
    for row in FoamGui.Selection.getSelectionEx():
        for sub in getattr(row, "SubObjects", ()):
            if getattr(sub, "ShapeType", "") != "Edge":
                continue
            curve = sub.Curve
            if hasattr(curve, "Radius") and hasattr(curve, "Axis"):
                return "circle", (tuple(curve.Axis), tuple(curve.Center))  # i18n-ok: edge kind
            points = [tuple(v.Point) for v in sub.Vertexes]
            if len(points) == 2:
                return "line", (points[0], points[1])  # i18n-ok: edge kind
    return None


def pattern_card(assembly, targets, on_apply):
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyPatternCard", tr("Component pattern in {display_name}").format(
                                                                        display_name=display_name(assembly)))
    form = QtWidgets.QFormLayout(dialog)
    kind = _combo(QtWidgets, dialog, "FoamCADPatternKind", (("Linear", "linear"), ("Circular", "circular"), ("Mirror", "mirror")))
    form.addRow(tr("Pattern"), kind)
    target = QtWidgets.QLineEdit(dialog)
    target.setObjectName("FoamCADPatternTargets")
    target.setAccessibleName("Pattern components")
    target.setPlaceholderText(tr("Occurrence names, comma separated"))
    target.setText(", ".join(targets))
    use = QtWidgets.QPushButton(tr("Use selection"), dialog)  # A5-07: the card is not modal; pick, then take them
    use.setObjectName("FoamCADPatternUseSelection")
    use.setToolTip(tr("Take the components selected in the view or the tree"))
    target_row = QtWidgets.QHBoxLayout()
    target_row.addWidget(target, 1)
    target_row.addWidget(use)
    form.addRow(tr("Components"), target_row)
    pages = QtWidgets.QStackedWidget(dialog)
    # linear
    linear = QtWidgets.QWidget()
    lf = QtWidgets.QFormLayout(linear)
    lin_count = _count(QtWidgets, linear, "FoamCADPatternCount", 3, 2)
    lin_dir = _combo(QtWidgets, linear, "FoamCADPatternDirection", AXES)
    lin_space = _spin(QtWidgets, linear, "FoamCADPatternSpacing", 20.0, 0.001)
    grid = QtWidgets.QCheckBox(tr("Second direction (grid)"), linear)
    grid.setObjectName("FoamCADPatternGrid")
    lin_dir2 = _combo(QtWidgets, linear, "FoamCADPatternDirection2", AXES)
    lin_dir2.setCurrentIndex(lin_dir2.findData("Y"))
    lin_space2 = _spin(QtWidgets, linear, "FoamCADPatternSpacing2", 20.0, 0.001)
    lin_count2 = _count(QtWidgets, linear, "FoamCADPatternCount2", 2, 1)
    for label, widget in (("Count (with original)", lin_count), ("Direction", lin_dir),
                          ("Spacing", lin_space), ("", grid), ("Direction 2", lin_dir2),
                          ("Spacing 2", lin_space2), ("Count 2", lin_count2)):
        lf.addRow(tr(label), widget)
    for widget in (lin_dir2, lin_space2, lin_count2):
        widget.setEnabled(False)
        grid.toggled.connect(widget.setEnabled)
    pages.addWidget(linear)
    # circular
    circular = QtWidgets.QWidget()
    cf = QtWidgets.QFormLayout(circular)
    cir_count = _count(QtWidgets, circular, "FoamCADPatternCircularCount", 4, 2)
    cir_axis = _combo(QtWidgets, circular, "FoamCADPatternAxis", AXES)
    cir_axis.setCurrentIndex(cir_axis.findData("Z"))
    centre = [_spin(QtWidgets, circular, "FoamCADPatternCenter" + axis, 0.0) for axis in "XYZ"]  # i18n-ok: axes
    cir_angle = _spin(QtWidgets, circular, "FoamCADPatternAngle", 360.0, -360.0, 360.0, " °")
    cf.addRow(tr("Count (with original)"), cir_count)
    cf.addRow(tr("Axis"), cir_axis)
    for axis, box in zip("XYZ", centre):
        cf.addRow(tr("Centre {axis}").format(axis=axis), box)
    cf.addRow(tr("Total angle"), cir_angle)
    pages.addWidget(circular)
    # mirror
    mirror = QtWidgets.QWidget()
    mf = QtWidgets.QFormLayout(mirror)
    plane = _combo(QtWidgets, mirror, "FoamCADPatternPlane", ("YZ", "XZ", "XY"))  # i18n-ok: tr in _combo
    offset = _spin(QtWidgets, mirror, "FoamCADPatternOffset", 0.0)
    face = QtWidgets.QLineEdit(mirror)
    face.setObjectName("FoamCADPatternPlaneFace")
    face.setPlaceholderText(tr("or a planar face, e.g. Body.Face3"))
    mf.addRow(tr("Mirror plane"), plane)
    mf.addRow(tr("Offset"), offset)
    mf.addRow(tr("Planar face"), face)
    pages.addWidget(mirror)
    form.addRow(pages)
    from_edge = QtWidgets.QPushButton(tr("Direction / axis from picked edge"), dialog)
    from_edge.setObjectName("FoamCADPatternFromEdge")
    from_edge.setToolTip(tr("Linear: a straight edge sets the direction. Circular: a circular edge sets the axis "
                         "and the centre."))
    form.addRow(from_edge)
    error = _status(QtWidgets, dialog, "FoamCADPatternStatus",
                    tr("Instances are links to the same definition; undo removes them in one step."))
    form.addRow(error)
    buttons = _buttons(QtWidgets, dialog, tr("Create pattern"))
    form.addRow(buttons)
    kind.currentIndexChanged.connect(pages.setCurrentIndex)
    picked_dir = {"linear": None, "circular": None}  # a vector set from a picked edge, listed as "Picked edge"
    frame = assembly.getGlobalPlacement() if hasattr(assembly, "getGlobalPlacement") else FoamApp.Placement()

    def direction_of(combo, key):
        return picked_dir[key] if combo.currentData() == PICKED_EDGE else combo.currentData()

    def request():
        names = [n.strip() for n in target.text().split(",") if n.strip()]
        mode = kind.currentData()
        params = {"kind": mode, "targets": names}
        if mode == "linear":
            params.update(count=lin_count.value(), direction=direction_of(lin_dir, "linear"),
                          spacing=_mm(lin_space.value()))
            if grid.isChecked():
                params.update(direction2=lin_dir2.currentData(), spacing2=_mm(lin_space2.value()),
                              count2=lin_count2.value())
        elif mode == "circular":
            params.update(count=cir_count.value(), axis=direction_of(cir_axis, "circular"),
                          center=[_mm(b.value()) for b in centre], angle=_deg(cir_angle.value()))
        else:
            params.update(plane=face.text().strip() or plane.currentData(), offset=_mm(offset.value()))
        return params

    overlay = assembly_ui.GuideOverlay()
    preview_timer = QtCore.QTimer(dialog)
    preview_timer.setSingleShot(True)
    preview_timer.setInterval(250)

    def update_preview():  # A5-07: ghosts of the instances, from the same placements the operation makes
        params = request()
        try:
            moves = pattern_moves(params)
            items = []
            for name in params["targets"]:
                seed = assembly.Document.getObject(name)
                if seed is None or not hasattr(seed, "Shape") or seed.Shape.isNull():
                    continue
                shape = seed.Shape  # meshed as posed (its own placement); the ghost adds frame x step
                poses = []
                for move in moves:
                    if move[0] == "t":
                        step = FoamApp.Placement(FoamApp.Vector(*move[1]), FoamApp.Rotation())
                    else:
                        step = FoamApp.Placement(FoamApp.Vector(),
                                                 FoamApp.Rotation(FoamApp.Vector(*move[1]), move[2]),
                                                 FoamApp.Vector(*move[3]))
                    poses.append(frame.multiply(step))
                items.append((shape, poses))
            if items and moves:
                overlay.show_ghosts(assembly.Document, items)
            else:
                overlay.clear()
        except Exception as exc:  # noqa: BLE001 - a half-typed card shows no ghost and says why
            overlay.clear()
            error.setText(tr("Preview: %s") % kernel_words(exc))

    def use_selection():
        names = [o.Name for o in _owned(FoamGui.Selection.getSelection(), assembly) if is_occurrence(o)]
        if names:
            target.setText(", ".join(names))
        else:
            dialog._foamcad_set_invalid(tr("Select components of %s in the view or the tree first.")
                                        % display_name(assembly))

    def edge_to_direction():
        picked = _picked_edge()
        if picked is None:
            dialog._foamcad_set_invalid(tr("Pick a straight edge (linear) or a circular edge (circular) first."))
            return
        inverse = frame.inverse()
        shape_kind, data = picked
        if shape_kind == "line":
            start, end = (tuple(inverse.multVec(FoamApp.Vector(*p))) for p in data)
            picked_dir["linear"] = edge_direction(start, end)
            if lin_dir.findData(PICKED_EDGE) < 0:
                lin_dir.addItem(tr("Picked edge"), PICKED_EDGE)
            lin_dir.setCurrentIndex(lin_dir.findData(PICKED_EDGE))
            kind.setCurrentIndex(0)
        else:
            axis, middle = data
            picked_dir["circular"] = tuple(inverse.Rotation.multVec(FoamApp.Vector(*axis)))
            if cir_axis.findData(PICKED_EDGE) < 0:
                cir_axis.addItem(tr("Picked edge"), PICKED_EDGE)
            cir_axis.setCurrentIndex(cir_axis.findData(PICKED_EDGE))
            for box, value in zip(centre, inverse.multVec(FoamApp.Vector(*middle))):
                box.setValue(value)
            kind.setCurrentIndex(1)
        preview_timer.start()

    use.clicked.connect(lambda: (use_selection(), preview_timer.start()))
    from_edge.clicked.connect(edge_to_direction)
    preview_timer.timeout.connect(update_preview)
    target.textChanged.connect(lambda _t: preview_timer.start())
    kind.currentIndexChanged.connect(lambda _i: preview_timer.start())
    for spin in (lin_count, lin_space, lin_space2, lin_count2, cir_count, cir_angle, offset, *centre):
        spin.valueChanged.connect(lambda _v: preview_timer.start())
    for combo in (lin_dir, lin_dir2, cir_axis):
        combo.currentIndexChanged.connect(lambda _i: preview_timer.start())
    grid.toggled.connect(lambda _on: preview_timer.start())

    def finished(_result=None):
        preview_timer.stop()
        overlay.clear()

    dialog.finished.connect(finished)
    preview_timer.start()

    def apply():
        params = request()
        if not params["targets"]:
            dialog._foamcad_set_invalid(tr("Select the component(s) to pattern."))
            return
        try:
            on_apply(params)
        except Exception as exc:
            dialog._foamcad_set_invalid(tr("Pattern could not be created: {exc}").format(exc=kernel_words(exc)))
            return
        dialog.accept()

    buttons.accepted.connect(lambda: dialog._foamcad_commit(apply))
    card_host.adopt(dialog, error, buttons.button(QtWidgets.QDialogButtonBox.Ok))
    return _show(dialog)


class AssemblyPattern(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.PATTERN"
    menu_text = "Component pattern…"
    tool_tip = "Linear, circular or mirror copies of components, linked to the same definition"
    icon_key = "asmpattern"  # PLAN-035 A3: its own icon

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Pattern in"))
        if assembly is None:
            return
        picked = [o.Name for o in _owned(_selection(), assembly) if is_occurrence(o)]
        pattern_card(assembly, picked or [],
                     lambda params: _execute(self.operation_id, assembly=assembly.Name, **params))


# -------------------------------------------------------------------- Replace

#: BUG-2459: a Replace preview's line for an unmatched connector, whole per action (translated where shown)
_UNMAPPED_AMBIGUOUS = {
    "suspend": "{joint} connector {connector} ({element}) fits several faces ({names}); it would be suspended until "
               "you pick one with Repair joint.",
    "remove": "{joint} connector {connector} ({element}) fits several faces ({names}); it would be removed until "
              "you pick one with Repair joint.",
    "refuse": "{joint} connector {connector} ({element}) fits several faces ({names}); it would be refused until "
              "you pick one with Repair joint."}
_UNMAPPED_NONE = {
    "suspend": "{joint} connector {connector} ({element}) has no match on the new part; it would be suspended.",
    "remove": "{joint} connector {connector} ({element}) has no match on the new part; it would be removed.",
    "refuse": "{joint} connector {connector} ({element}) has no match on the new part; it would be refused."}


def replace_preview_lines(payload, action="suspend"):
    """Plain-language lines for a Replace preview: what stays, what moves, what would be suspended."""
    lines = [tr("Nothing is changed yet. {count} joint connector(s) stay, {count2} would be re-attached to "
                "another face.").format(
                 count=len(payload.get('kept', ())), count2=len(payload.get('remapped', ())))]
    action = action if action in _UNMAPPED_NONE else "suspend"
    for row in payload.get("remapped", ()):
        lines.append(tr("{joint} connector {connector} moves from {start} to {end}.").format(
            joint=row['joint'], connector=row['connector'], start=row['from'], end=row['to']))
    for row in payload.get("unmapped", ()):
        if row.get("ambiguous"):
            names = ", ".join(c["element"] for c in row["candidates"])
            lines.append(tr(_UNMAPPED_AMBIGUOUS[action]).format(
                joint=row['joint'], connector=row['connector'], element=row['element'], names=names))
        else:
            lines.append(tr(_UNMAPPED_NONE[action]).format(
                joint=row['joint'], connector=row['connector'], element=row['element']))
    return lines


def _preview_payload(result):
    """(assembly_operation payload or None, failure text) of a PREVIEW_ONLY result."""
    if result is None:
        return None, tr("the preview did not run")
    metrics = next((a.payload for a in result.artifacts if a.kind == "preview_metrics"), {})
    if metrics and not metrics.get("would_succeed", True):
        return None, metrics.get("message") or kernel_words(result.message)
    payload = next((a.payload for a in result.artifacts if a.kind == "assembly_operation"), None)
    if payload is None:
        return None, kernel_words(result.message) or tr("the preview returned no association report")
    return payload, ""


def source_index(items, names, opened_doc):
    """Which ``(document, object)`` source a file just opened names (pure): an imported STEP's first created
    object, else the first source of the document opened; -1 when nothing matches."""
    for index, (doc, obj) in enumerate(items):
        if names and obj == names[0]:
            return index
    if not names:
        for index, (doc, _obj) in enumerate(items):
            if doc == opened_doc:
                return index
    return -1


def repair_joints(payload):
    """The joints a replacement left unmatched, each once, in order (pure; one Repair button each)."""
    joints = []
    for row in (payload or {}).get("unmapped", ()):
        if row.get("joint") and row["joint"] not in joints:
            joints.append(row["joint"])
    return joints


def refusal_reason(receipt):
    """Why a finished routed command was refused, "" when it succeeded or ended without a result (pure)."""
    done = getattr(receipt, "result", None)
    if done is None or getattr(done, "succeeded", False):
        return ""
    return str(kernel_words(getattr(done, "message", "")) or "")


def replace_card(assembly, targets, on_apply, on_preview=None, import_step=None):
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyReplaceCard", tr("Replace component in {display_name}").format(
                                                                        display_name=display_name(assembly)))
    form = QtWidgets.QFormLayout(dialog)
    target = _combo(QtWidgets, dialog, "FoamCADReplaceTarget", [(n, n) for n in _occurrence_names(assembly)],
                    translate=False)
    if targets and target.findText(targets[0]) >= 0:
        target.setCurrentIndex(target.findText(targets[0]))
    form.addRow(tr("Component to replace"), target)
    source = _combo(QtWidgets, dialog, "FoamCADReplaceSource", [])

    def fill_sources():
        source.clear()
        for obj in assembly_ui._source_objects(assembly):
            source.addItem(display_name(obj), (obj.Document.Name, obj.Name))

    fill_sources()
    source_row = QtWidgets.QHBoxLayout()
    source_row.addWidget(source, 1)
    browse = QtWidgets.QPushButton(tr("Open source file…"), dialog)  # A5-14: the same route as Insert
    browse.setObjectName("FoamCADReplaceOpen")
    browse.setEnabled(import_step is not None)
    source_row.addWidget(browse)
    form.addRow(tr("Replace with"), source_row)
    unmapped = _combo(QtWidgets, dialog, "FoamCADReplaceUnmapped", (
        ("Suspend joints without a match", "suspend"), ("Remove joints without a match", "remove"),
        ("Refuse the replacement", "refuse")))
    form.addRow(tr("Unmatched joints"), unmapped)
    tol = _spin(QtWidgets, dialog, "FoamCADReplaceTolerance", 0.01, 0.0, 1000.0)
    form.addRow(tr("Match tolerance"), tol)
    report = _status(QtWidgets, dialog, "FoamCADReplaceReport")
    tool_guidance.set_note(
        report, tr("Preview shows the result before anything changes."),
        tr("Joints stay when their face or edge exists on the new part at the same "
        "place; the rest are reported here. Preview shows the result before anything changes."))
    form.addRow(report)
    repairs = QtWidgets.QVBoxLayout()  # A5-14: one Repair button per joint left without a match
    form.addRow(repairs)
    buttons = _buttons(QtWidgets, dialog, tr("Replace"))
    preview_button = QtWidgets.QPushButton(tr("Preview"), dialog)
    preview_button.setObjectName("FoamCADReplacePreview")
    preview_button.setToolTip(tr("Show which joints stay, move or would be suspended, without changing the model"))
    preview_button.setEnabled(on_preview is not None)
    buttons.addButton(preview_button, QtWidgets.QDialogButtonBox.ActionRole)
    form.addRow(buttons)

    def collect():
        if target.currentData() is None or source.currentData() is None:
            dialog._foamcad_set_invalid(tr("Choose the component and its replacement."))
            return None
        doc_name, obj_name = source.currentData()
        params = {"target": target.currentData(), "source": obj_name, "unmapped": unmapped.currentData(),
                  "tolerance": _mm(tol.value())}
        if doc_name != assembly.Document.Name:
            params["source_document"] = doc_name
        return params

    def preview():
        params = collect()
        if params is None:
            return
        try:
            result = on_preview(params)
        except Exception as exc:
            dialog._foamcad_set_invalid(tr("Preview failed: {exc}").format(exc=kernel_words(exc)))
            return
        card_preview.start(result, previewed)   # BUG-4778: shown once its worker ends

    def previewed(result):
        payload, failure = _preview_payload(result)
        if payload is None:
            report.setText(tr("Preview: the replacement would be refused. {failure}").format(failure=failure))
            return
        report.setText(" ".join(replace_preview_lines(payload, unmapped.currentData())))
        dialog._foamcad_preview = payload

    card_preview = card_host.CardPreview(dialog, preview_button, report.setText)
    preview_button.clicked.connect(preview)

    def open_file():
        names = assembly_ui._open_source_file(dialog, assembly, import_step, then=show_opened)
        if names is not None:
            show_opened(names)

    def show_opened(names):  # round B: also called when a scheduled STEP import ends
        opened = getattr(FoamApp.ActiveDocument, "Name", "")
        assembly_ui.activate_destination(assembly)
        fill_sources()
        index = source_index([source.itemData(i) for i in range(source.count())], names, opened)
        if index >= 0:
            source.setCurrentIndex(index)
            report.setText(tr("Replace with %s; Preview shows which joints stay.") % source.currentText())
        else:
            dialog._foamcad_set_invalid(tr("The file opened, but it has no part to use; choose one in the list."))

    browse.clicked.connect(open_file)

    def repair(joint):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(assembly.Document.Name, joint)
        FoamGui.runCommand("FoamCAD_AssemblyJointRepair")

    def apply():
        params = collect()
        if params is None:
            return
        card_preview.cancel()
        try:
            result = on_apply(params)
        except Exception as exc:
            dialog._foamcad_set_invalid(tr("Replace refused: {exc}").format(exc=kernel_words(exc)))
            return
        report.setText(tr("Replacing…"))
        if hasattr(result, "add_done_callback"):  # BUG-2606: keep a routed refusal's reason for `replaced` (runs first)
            result.add_done_callback(lambda done: setattr(dialog, "_foamcad_refusal", refusal_reason(done)))
        when_done(result, replaced)  # BUG-2421 A1: a routed REPLACE returns a pending Receipt; read it when it ends

    def replaced(result):
        if result is None:  # refused or did not finish (`_execute` already warned)
            # BUG-2606: a routed refusal names its reason on the card, as an inline one does
            why = getattr(dialog, "_foamcad_refusal", "")
            report.setText(tr("Replace refused: {exc}").format(exc=why) if why
                           else tr("Replace did not complete; nothing was changed."))
            return
        payload = result.artifacts[-1].payload if result.artifacts else {}
        lines = [tr("Kept {count}, re-attached {count2} joint connector(s).").format(
                     count=len(payload.get('kept', ())), count2=len(payload.get('remapped', ())))]
        for row in payload.get("unmapped", ()):
            if row.get("ambiguous"):
                names = ", ".join(c["element"] for c in row["candidates"])
                lines.append(tr("{joint} connector {connector} ({element}) fits several faces ({names}); it is "
                                "suspended until you pick one with Repair joint.").format(
                    joint=row['joint'], connector=row['connector'], element=row['element'], names=names))
            else:
                lines.append(tr("No match for {joint} connector {connector} ({element}).").format(
                    joint=row['joint'], connector=row['connector'], element=row['element']))
        report.setText(" ".join(lines))
        for joint in repair_joints(payload):
            button = QtWidgets.QPushButton(tr("Repair %s…") % joint, dialog)
            button.setObjectName("FoamCADReplaceRepair_" + joint)
            button.clicked.connect(lambda _c=False, name=joint: repair(name))
            repairs.addWidget(button)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr("Close"))
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        preview_button.setEnabled(False)

    buttons.accepted.connect(lambda: dialog._foamcad_commit(apply))
    card_host.adopt(dialog, report, buttons.button(QtWidgets.QDialogButtonBox.Ok))
    return _show(dialog)


class AssemblyReplace(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.REPLACE"
    menu_text = "Replace component…"
    tool_tip = "Swap a component's part, keeping the joints whose faces exist on the new part"
    icon_key = "asminsert"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Replace in"))
        if assembly is None:
            return
        picked = [o.Name for o in _owned(_selection(), assembly) if is_occurrence(o)]
        replace_card(assembly, picked,
                     lambda params: _execute(self.operation_id, assembly=assembly.Name, **params),
                     lambda params: invoke(self.operation_id, mode=ExecutionMode.PREVIEW_ONLY,
                                           assembly=assembly.Name, **params),
                     import_step=lambda path, structure=False: _execute("DOC.IMPORT.STEP", path=path,
                                                                        structure=structure))


occurrences_behind.install()  # a file with components that are older than their part says so


# ---------------------------------------------------------------- Interference

def scope_exclude(names, picked):
    """PLAN-021 A5-08: the occurrences to leave out so only the picked ones are compared (pure; none picked: [])."""
    return [name for name in names if name not in picked] if picked else []


def scope_ignore(names, picked):
    """M7 D-B054-4: one picked component is compared with the rest of the assembly: the pairs of the other
    occurrences with each other are ignored (pure; two or more picked are compared among themselves instead)."""
    if len(picked) != 1:
        return []
    others = [name for name in names if name not in picked]
    return [[a, b] for index, a in enumerate(others) for b in others[index + 1:]]


def interference_card(assembly, picked, run):
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyInterferenceCard", tr("Interference in {display_name}").format(
                                                                             display_name=display_name(assembly)))
    dialog.resize(460, 520)  # M7 D-B054-3: narrow enough to open left of the view, over the panels
    layout = QtWidgets.QVBoxLayout(dialog)
    form = QtWidgets.QFormLayout()
    layout.addLayout(form)
    scope = _combo(QtWidgets, dialog, "FoamCADInterferenceScope", (
        ("Every part against every part", "flat"), ("Sub-assemblies as components", "as_components")))
    form.addRow(tr("Compare"), scope)
    from foamcad.prep.policy import DEFAULT_TOLERANCE_MM  # noqa: PLC0415

    # M7 D-B054-6: the operation's own default (policy, 0.01 mm), not a card-only 0.001 mm
    tol = _spin(QtWidgets, dialog, "FoamCADInterferenceTolerance", DEFAULT_TOLERANCE_MM, 0.0, 1000.0, " mm", 6)
    minvol = _spin(QtWidgets, dialog, "FoamCADInterferenceMinVolume", 0.0, 0.0, 1e9, " mm³", 6)
    form.addRow(tr("Touch tolerance"), tol)
    form.addRow(tr("Smallest volume reported"), minvol)
    holes = QtWidgets.QCheckBox(tr("Check hole and pin alignment"), dialog)
    holes.setObjectName("FoamCADInterferenceHoles")
    hole_tol = _spin(QtWidgets, dialog, "FoamCADInterferenceHoleTolerance", 0.01, 0.0, 100.0, " mm", 4)
    form.addRow("", holes)
    form.addRow(tr("Alignment tolerance"), hole_tol)
    exclude = QtWidgets.QLineEdit(dialog)
    exclude.setObjectName("FoamCADInterferenceExclude")
    exclude.setPlaceholderText(tr("Components or sub-assemblies to leave out, comma separated"))
    only = QtWidgets.QCheckBox(tr("Only the selected component against the rest") if len(picked) == 1
                               else tr("Only the %d selected component(s)") % len(picked), dialog)
    only.setObjectName("FoamCADInterferenceSelectedOnly")  # A5-08: the selection scopes the check
    only.setChecked(bool(picked))
    only.setEnabled(bool(picked))
    form.addRow("", only)
    ignore = QtWidgets.QLineEdit(dialog)
    ignore.setObjectName("FoamCADInterferenceIgnore")
    ignore.setPlaceholderText(tr("Pairs not to compare, e.g. Bolt1-Plate; Bolt2-Plate"))
    form.addRow(tr("Exclude"), exclude)
    form.addRow(tr("Ignore pairs"), ignore)
    summary = _status(QtWidgets, dialog, "FoamCADInterferenceSummary", tr("Press Check to compare the parts."))
    layout.addWidget(summary)
    table = QtWidgets.QTableWidget(0, 4, dialog)
    table.setObjectName("FoamCADInterferenceTable")
    table.setHorizontalHeaderLabels([tr("Pair"), tr("Result"), tr("Common\nvolume mm³"), tr("Detail")])
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    header = table.horizontalHeader()  # M7 D-B054-3: whole headings, the pair names get the room left
    header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
    for column in (1, 2, 3):
        header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeToContents)
    table.setWordWrap(True)
    layout.addWidget(table)
    row_buttons = QtWidgets.QHBoxLayout()
    check = QtWidgets.QPushButton(tr("Check"), dialog)
    check.setObjectName("FoamCADInterferenceCheck")
    close = QtWidgets.QPushButton(tr("Close"), dialog)
    close.clicked.connect(dialog.close)
    row_buttons.addWidget(check)
    row_buttons.addWidget(close)
    layout.addLayout(row_buttons)
    from foamcad.cad import overlap  # noqa: PLC0415

    from .scene_fx import offthread  # noqa: PLC0415

    CLASH = "interference-clash"  # noqa: N806
    pairs = []
    clashes = []  # per table row: does it interfere
    overlay = assembly_ui.GuideOverlay()
    frame = assembly.getGlobalPlacement() if hasattr(assembly, "getGlobalPlacement") else FoamApp.Placement()

    def do_check():
        params = {"subassemblies": scope.currentData(), "tolerance": _mm(tol.value()),
                  "hole_alignment": holes.isChecked(), "hole_tolerance": _mm(hole_tol.value())}
        if minvol.value() > 0:
            params["min_volume"] = Quantity(minvol.value(), "mm3")
        names = [n.strip() for n in exclude.text().split(",") if n.strip()]
        ignored = []
        if only.isChecked() and len(picked) == 1:
            ignored = scope_ignore(_occurrence_names(assembly), picked)
        elif only.isChecked():
            names += [n for n in scope_exclude(_occurrence_names(assembly), picked) if n not in names]
        if names:
            params["exclude"] = names
        for chunk in ignore.text().replace(",", ";").split(";"):
            if "-" in chunk:
                a, _, b = chunk.partition("-")
                if a.strip() and b.strip():
                    ignored.append([a.strip(), b.strip()])
        if ignored:
            params["ignore_pairs"] = ignored
        summary.setText(tr("Checking…"))
        try:
            run(params, shown)   # 2D.2: `shown` runs once its worker ends
        except Exception as exc:
            summary.setText(tr("Interference check failed: {exc}").format(exc=kernel_words(exc)))

    def shown(report):
        if report is None:
            summary.setText(tr("Interference check failed; see the report view."))
            return
        table.setRowCount(0)
        pairs.clear()
        clashes.clear()
        drop_clash()
        for row in report["pairs"]:
            status = (tr("comparison failed") if row["comparison_failed"]  # BUG-4909
                      else tr("INTERFERES") if row["interferes"] else tr("contact") if row["contact_only"]
                      else tr("small overlap") if row["below_threshold"] else tr("clear"))
            pairs.append((row["left"], row["right"]))
            clashes.append(bool(row["interferes"]))
            index = table.rowCount()
            table.insertRow(index)
            known = row["common_volume_mm3"] is not None
            detail = (kernel_words(tr(row["comparison_failed"])) or (tr("penetration {penetration_mm:.4g} mm").format(
                          penetration_mm=row['penetration_mm']) if known else tr("volume not measured"))
                      if row["interferes"] or not known else "")
            for column, text in enumerate((f"{row['left']} / {row['right']}", status,
                                           f"{row['common_volume_mm3']:.4f}" if known else "", detail)):
                table.setItem(index, column, QtWidgets.QTableWidgetItem(text))
        for hole in report.get("holes", ()):
            pairs.append((hole["a"], hole["b"]))
            clashes.append(False)
            index = table.rowCount()
            table.insertRow(index)
            for column, text in enumerate((f"{hole['a']} / {hole['b']}",
                                           tr("aligned") if hole["aligned"] else tr("MISALIGNED"),
                                           "", tr("{kind} offset {offset:.4g} mm").format(
                                               kind=hole['kind'], offset=hole['axis_offset_mm']))):
                table.setItem(index, column, QtWidgets.QTableWidgetItem(text))
        table.resizeRowsToContents()  # M7 D-B054-3: a long pair name wraps instead of being cut
        misaligned = (tr(" {count} misaligned hole(s).").format(count=report['misaligned_holes'])
                      if holes.isChecked() else "")
        failed_pairs = (tr(" The comparison failed for {count} pair(s).").format(count=report["failed_count"])
                        if report["failed_count"] else "")
        summary.setText(
            tr("{interference_count} interference(s), {contact_count} contact(s) in {parts} part(s). Broadphase: "
               "{pairs_bbox_candidates} of {pairs_total} pair(s) compared exactly, {pairs_skipped_by_bbox} "
               "skipped by bounding box in {elapsed_ms:.0f} ms.{misaligned}").format(
                interference_count=report['interference_count'], contact_count=report['contact_count'],
                parts=report['parts'], pairs_bbox_candidates=report['pairs_bbox_candidates'],
                pairs_total=report['pairs_total'], pairs_skipped_by_bbox=report['pairs_skipped_by_bbox'],
                elapsed_ms=report['elapsed_ms'], misaligned=failed_pairs + misaligned))

    def pick_row():
        rows = table.selectionModel().selectedRows()
        if not rows:
            return
        left, right = pairs[rows[0].row()]
        FoamGui.Selection.clearSelection()
        for name in (left, right):
            if assembly.Document.getObject(name) is not None:
                FoamGui.Selection.addSelection(assembly.Document.Name, name)
        drop_clash()
        gone = next((name for name in (left, right) if assembly.Document.getObject(name) is None), None)
        if gone is not None:
            summary.setText(tr("{name} is no longer in the assembly. Press Check again.").format(name=gone))
            return
        if not clashes[rows[0].row()]:
            return
        try:  # A5-08: the clash volume itself, in red, read-only (nothing enters the document)
            a, b = (assembly.Document.getObject(n).Shape.copy() for n in (left, right))
        except Exception as exc:  # noqa: BLE001 - the table row stays; only the solid is missing
            failed(exc)
            return

        def common():  # BUG-4816: off the GUI thread, a heavy pair takes seconds
            found = overlap.measure(a, b, DEFAULT_TOLERANCE_MM, contact=False)
            size = found.volume or 0.0
            return overlay.ghost_text(found.common) if size > 0 else "", size

        def show(result):
            ghost, size = result
            if size <= 0:  # BUG-4909: the row says they overlap; the kernel gave no solid to show
                summary.setText(tr("%s and %s overlap; the shared volume could not be measured.") % (left, right))
                return
            try:
                overlay.show_ghosts(assembly.Document, [(ghost, [frame])], colour=(1.0, 0.15, 0.1))
                summary.setText(tr("Red: the volume %s and %s share (%.4g mm³).") % (left, right, size))
            except Exception as exc:  # noqa: BLE001 - as above
                failed(exc)

        offthread.submit(CLASH, common, show, failed)

    def failed(exc):
        summary.setText(tr("Could not show the clash volume: %s") % kernel_words(exc))

    def drop_clash():
        offthread.cancel(CLASH)  # a volume still being computed is for a row no longer shown
        overlay.clear()

    dialog.finished.connect(lambda *_a: drop_clash())

    table.itemSelectionChanged.connect(pick_row)
    check.clicked.connect(do_check)
    card_host.close_with_document(dialog, assembly.Document)
    return _show(dialog, outside=True)  # M7 D-B054-3: a report card: the view stays clear


class AssemblyInterference(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.INTERFERENCE"
    menu_text = "Assembly interference…"
    tool_tip = ("Check every part of an assembly against the others (bounding-box broadphase, then "
                "exact), with ignored pairs, excluded sub-assemblies and hole alignment")
    icon_key = "asminterference"  # PLAN-035 A3: its own icon

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Check interference in"))
        if assembly is None:
            return

        def run(params, then):   # 2D.2: `then(report)` once its worker ends; None if it did not succeed
            when_done(_execute(self.operation_id, assembly=assembly.Name, **params),
                      lambda result: then(None if result is None else next(
                          a.payload for a in result.artifacts if a.kind == "interference_report")))

        picked = [o.Name for o in _owned(_selection(), assembly) if is_occurrence(o)]
        interference_card(assembly, picked, run)


# ------------------------------------------------------------------------ BOM

def bom_dialog(assembly, run):
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyBomDialog", tr("Bill of materials: {display_name}").format(
                                                                      display_name=display_name(assembly)))
    dialog.resize(720, 420)
    layout = QtWidgets.QVBoxLayout(dialog)
    top = QtWidgets.QHBoxLayout()
    mode = _combo(QtWidgets, dialog, "FoamCADBomMode", (("Indented (structure)", "indented"), ("Flat (totals)", "flat")))
    top.addWidget(QtWidgets.QLabel(tr("Show"), dialog))
    top.addWidget(mode)
    top.addStretch(1)
    layout.addLayout(top)
    table = QtWidgets.QTableWidget(0, 7, dialog)
    table.setObjectName("FoamCADBomTable")
    table.setHorizontalHeaderLabels([tr("Item"), tr("Name"), tr("Type"), tr("Qty"), tr("Total"), tr("Part number"),
                                     tr("Description")])
    table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    table.horizontalHeader().setStretchLastSection(True)
    layout.addWidget(table)
    status = _status(QtWidgets, dialog, "FoamCADBomStatus")
    layout.addWidget(status)
    row_buttons = QtWidgets.QHBoxLayout()
    export = QtWidgets.QPushButton(tr("Export CSV…"), dialog)
    export.setObjectName("FoamCADBomExport")
    close = QtWidgets.QPushButton(tr("Close"), dialog)
    close.clicked.connect(dialog.close)
    row_buttons.addWidget(export)
    row_buttons.addWidget(close)
    layout.addLayout(row_buttons)

    def refresh():
        try:
            payload = run({"mode": mode.currentData()})
        except Exception as exc:
            status.setText(tr("BOM failed: {exc}").format(exc=kernel_words(exc)))
            return
        table.setRowCount(0)
        for row in payload["rows"]:
            index = table.rowCount()
            table.insertRow(index)
            name = "    " * max(0, row["level"] - 1) + row["source_label"]
            for column, text in enumerate((row["item"], name, row.get("type", "part"), row["quantity"],
                                           row["total_quantity"], row.get("part_number", "") or "",
                                           row.get("description", "") or "")):
                table.setItem(index, column, QtWidgets.QTableWidgetItem(str(text)))
        text = tr("{count} line(s), {total_parts} part(s) in total.").format(
            count=len(payload['rows']), total_parts=payload['total_parts'])
        if payload.get("missing"):  # BUG-3696 (R13-C2): a component whose part file is not loaded
            text += " " + tr("The part of {names} is not loaded; its row names the component. Reopen the assembly "
                             "with its part files beside it.").format(names=", ".join(payload["missing"]))
        status.setText(text)

    def save():
        try:
            from .options_host import file_dialog
        except ImportError:  # pragma: no cover - standalone adapter audits
            from options_host import file_dialog
        path = file_dialog("save", dialog, tr("Export BOM"), "CSV (*.csv)", key="csv", name="bom.csv")
        if not path:
            return
        try:
            run({"mode": mode.currentData(), "path": path, "overwrite": True})
            status.setText(tr("Written {path}").format(path=path))
        except Exception as exc:
            status.setText(tr("Export failed: {exc}").format(exc=kernel_words(exc)))

    mode.currentIndexChanged.connect(lambda _i: refresh())
    export.clicked.connect(save)
    refresh()
    card_host.close_with_document(dialog, assembly.Document)
    return _show(dialog)


class AssemblyBom(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.BOM"
    menu_text = "Bill of materials…"
    tool_tip = "Indented or flat bill of materials of an assembly, exportable as CSV"
    icon_key = "asmbomgroup"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Bill of materials of"))
        if assembly is None:
            return

        def run(params):
            result = _execute(self.operation_id, assembly=assembly.Name, **params)
            return next(a.payload for a in result.artifacts if a.kind == "assembly_operation")

        bom_dialog(assembly, run)


# ------------------------------------------------------ Explode steps / lines

def exploded_names(assembly):
    """The stored exploded views of *assembly* that carry steps (what the Explode steps card can play)."""
    data = assembly_configs.stored(assembly)
    return [n for n in assembly_configs.configuration_names(assembly)
            if (assembly_configs._find(data, n) or {}).get("placements")
            and (assembly_configs._find(data, n) or {}).get("steps")]


def step_request(name, progress, step=None):
    """BUG-2991: CAD.ASSEMBLY.EXPLODE.STEP parameters (pure): the step the Step box chose, else the progress."""
    params = {"name": name}
    if step is not None:
        params["step"] = int(step)
    else:
        params["progress"] = float(progress or 0.0)
    return params


def explode_steps_card(assembly, run_step, run_lines):
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyExplodeStepsCard", tr("Explode steps: {display_name}").format(
                                                                             display_name=display_name(assembly)))
    form = QtWidgets.QFormLayout(dialog)
    # BUG-2991: the assembly key is a control (every assembly of the document); the name key is the view combo
    owners = [obj for obj in getattr(assembly.Document, "Objects", ()) if is_assembly(obj)] or [assembly]
    owner = _combo(QtWidgets, dialog, "FoamCADExplodeAssembly",
                   [(display_name(obj), obj.Name) for obj in owners], translate=False)
    owner.setCurrentIndex(max(0, owner.findData(assembly.Name)))
    form.addRow(tr("Assembly"), owner)
    config = _combo(QtWidgets, dialog, "FoamCADExplodeConfig", exploded_names(assembly), translate=False)
    form.addRow(tr("Exploded view"), config)
    slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, dialog)
    slider.setObjectName("FoamCADExplodeProgress")
    slider.setRange(0, 1000)
    form.addRow(tr("Progress"), slider)
    stepper = _count(QtWidgets, dialog, "FoamCADExplodeStep", 0, 0, 1)
    form.addRow(tr("Step"), stepper)
    label = _status(QtWidgets, dialog, "FoamCADExplodeLabel")
    form.addRow(label)
    trails = QtWidgets.QCheckBox(tr("Draw trail lines when applied"), dialog)
    trails.setObjectName("FoamCADExplodeTrails")
    form.addRow(tr("Lines"), trails)
    row = QtWidgets.QHBoxLayout()
    play = QtWidgets.QPushButton(tr("Play"), dialog)
    play.setObjectName("FoamCADExplodePlay")
    apply_button = QtWidgets.QPushButton(tr("Apply this state"), dialog)
    apply_button.setObjectName("FoamCADExplodeApply")
    close = QtWidgets.QPushButton(tr("Close"), dialog)
    close.setObjectName("FoamCADExplodeClose")
    for button in (play, apply_button, close):
        row.addWidget(button)
        button.setAutoDefault(False)
    apply_button.setDefault(True)  # BUG-2991 / D9: Enter in Step or anywhere on the card applies the state
    form.addRow(row)
    timer = QtCore.QTimer(dialog)
    timer.setInterval(40)
    state = {"steps": 0, "shown": None, "step": None, "assembly": assembly}

    def switch_assembly(_index=None):
        found = assembly.Document.getObject(owner.currentData() or "")
        if found is None or found is state["assembly"]:
            return
        state["assembly"] = found
        config.blockSignals(True)
        config.clear()
        for name in exploded_names(found):
            config.addItem(name, name)
        config.blockSignals(False)
        load()

    def load():
        if not config.currentData():
            label.setText(tr("Save an exploded view with Explode… first; it stores one step per move."))
            for widget in (slider, play, apply_button):
                widget.setEnabled(False)
            return
        for widget in (slider, play, apply_button):
            widget.setEnabled(True)
        data = assembly_configs.stored(state["assembly"])
        _base, steps = assembly_tools.row_steps(state["assembly"], assembly_configs._find(data, config.currentData()))
        state["steps"] = len(steps)
        stepper.setRange(0, max(1, len(steps)))
        show(0.0)

    def show(progress):
        from .preview import clear, display  # noqa: PLC0415
        try:
            placements, steps = assembly_tools.step_placements(state["assembly"], config.currentData(), progress)
        except Exception as exc:
            label.setText(kernel_words(exc))
            return
        state["shown"] = progress
        done = progress * max(1, len(steps))
        step = min(len(steps), int(done + 1e-9) + (1 if done % 1 > 1e-9 else 0))
        current = ": " + steps[min(len(steps) - 1, int(done))]["label"] if steps and progress < 1 else ""
        label.setText(tr("Step {step} of {count}  ({percent:.0f} %){current}").format(
            step=step, count=len(steps), percent=progress * 100, current=current))
        if placements:
            display(assembly.Document, assembly_configs.placements_preview(state["assembly"], placements),
                    scope=set(placements))
        else:
            clear()

    def moved(value):
        state["step"] = None
        show(value / 1000.0)

    def stepped(value):
        if state["steps"]:
            state["step"] = value
            slider.blockSignals(True)
            slider.setValue(round(1000 * value / state["steps"]))
            slider.blockSignals(False)
            show(value / state["steps"])

    def tick():
        value = slider.value() + 8
        if value >= 1000:
            slider.setValue(1000)
            timer.stop()
            play.setText(tr("Play"))
        else:
            slider.setValue(value)

    def toggle():
        if timer.isActive():
            timer.stop()
            play.setText(tr("Play"))
        else:
            if slider.value() >= 1000:
                slider.setValue(0)
            timer.start()
            play.setText(tr("Pause"))

    def commit():
        timer.stop()
        play.setText(tr("Play"))
        from .preview import clear  # noqa: PLC0415
        clear()
        if not config.currentData():
            label.setText(tr("Save an exploded view with Explode… first; it stores one step per move."))
            return
        target = state["assembly"].Name
        try:
            run_step({"assembly": target, **step_request(config.currentData(), state["shown"], state["step"])})
            if trails.isChecked():
                run_lines({"assembly": target, "name": config.currentData()})
        except Exception as exc:
            label.setText(tr("Could not apply: {exc}").format(exc=kernel_words(exc)))
            return
        dialog.accept()

    def finish(*_args):
        timer.stop()
        from .preview import clear  # noqa: PLC0415
        clear()

    slider.valueChanged.connect(moved)
    stepper.valueChanged.connect(stepped)
    timer.timeout.connect(tick)
    play.clicked.connect(toggle)
    # BUG-2991: the C2 host (Enter/Done applies one undo step, one Esc closes and leaves the assembly unchanged)
    card_host.adopt(dialog, label, apply_button)
    apply_button.clicked.connect(lambda: dialog._foamcad_commit(commit))
    close.clicked.connect(dialog.reject)
    owner.currentIndexChanged.connect(switch_assembly)
    config.currentIndexChanged.connect(lambda _i: load())
    dialog.finished.connect(finish)
    dialog._foamcad_fields = {"assembly": owner, "name": config, "progress": slider, "step": stepper}
    load()
    return _show(dialog)


class AssemblyExplodeSteps(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.EXPLODE.STEP"
    menu_text = "Explode steps…"
    tool_tip = ("Step through or animate a stored exploded view move by move; Apply keeps the "
                "state, Close leaves the assembly unchanged")
    icon_key = "asmexploded"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Explode steps of"))
        if assembly is None:
            return
        explode_steps_card(
            assembly,
            lambda params: _execute("CAD.ASSEMBLY.EXPLODE.STEP", **{"assembly": assembly.Name, **params}),
            lambda params: _execute("CAD.ASSEMBLY.EXPLODE.LINES", **{"assembly": assembly.Name, **params}))


class AssemblyExplodeLines(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.EXPLODE.LINES"
    menu_text = "Explode lines"
    tool_tip = "Draw trail lines from each member's assembled position to its exploded one"
    icon_key = "asmexplodelines"  # PLAN-035 A3: its own icon

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Explode lines of"))
        if assembly is None:
            return
        data = assembly_configs.stored(assembly)
        active = data.get("active")
        # M7 D-B055-3: only configurations that store positions; one without (e.g. visibility only) draws nothing
        names = assembly_configs.positioned_names(assembly)
        if not names:
            assembly_ui.warn(tr("Save an exploded view first (Explode…): no configuration stores positions."))
            return
        # PLAN-021 A5-17: which configuration, and draw or clear, are chosen in a form (it acted silently before)
        try:
            from .options_host import OptionField, show_options
        except ImportError:  # pragma: no cover - standalone adapter audits
            from options_host import OptionField, show_options
        fields = (OptionField("name", "Configuration", "choice", active if active in names else names[-1],
                              tuple(names), remember=False),
                  OptionField("clear", "Remove its lines instead", "bool", False))

        def apply(values):
            return invoke(self.operation_id, then=lambda _result: None,
                          **explode_lines_params(assembly.Name, values))

        show_options("AssemblyExplodeLines", "Explode lines", fields, apply,
                     instructions=tr("Draws trail lines from each member's assembled position to its exploded one, or "
                                  "removes them. Done is one undo step, Esc cancels."),
                     prompt=tr("Choose the exploded view, then Done draws or removes its lines."))


def explode_lines_params(assembly, values):
    """CAD.ASSEMBLY.EXPLODE.LINES parameters from the form (pure; A5-17)."""
    params = {"assembly": assembly, "name": values["name"]}
    if values.get("clear"):
        params["clear"] = True
    return params


def _run_quiet(operation_id, **params):
    try:
        return _execute(operation_id, **params)
    except Exception as exc:
        assembly_ui.warn(kernel_words(exc))
        return None


# --------------------------------------------------------------------- Motion

class MotionPlot:
    """A small time plot: angle (deg) or travel (mm) of the driven part against time."""

    @staticmethod
    def make(QtWidgets, QtGui, QtCore, parent):
        class Plot(QtWidgets.QWidget):
            def __init__(self):
                super().__init__(parent)
                self.setObjectName("FoamCADMotionPlot")
                self.setMinimumHeight(140)
                self.samples = []
                self.series = "angle_deg"

            def set_samples(self, samples, series):
                self.samples, self.series = list(samples), series
                self.update()

            def paintEvent(self, _event):  # pragma: no cover - drawing
                painter = QtGui.QPainter(self)
                painter.fillRect(self.rect(), self.palette().base())
                if len(self.samples) < 2:
                    return
                xs = [s["time"] for s in self.samples]
                ys = [s[self.series] for s in self.samples]
                lo, hi = min(ys), max(ys)
                span = (hi - lo) or 1.0
                w, h = self.width() - 40, self.height() - 20
                points = [QtCore.QPointF(30 + w * (x - xs[0]) / ((xs[-1] - xs[0]) or 1.0),
                                         10 + h * (1 - (y - lo) / span)) for x, y in zip(xs, ys)]
                painter.setPen(QtGui.QPen(self.palette().highlight().color(), 2))
                painter.drawPolyline(QtGui.QPolygonF(points))
                painter.setPen(self.palette().text().color())
                painter.drawText(2, 14, f"{hi:.1f}")
                painter.drawText(2, self.height() - 4, f"{lo:.1f}")

        return Plot()


#: PLAN-021 A5-13: the unit a motion formula is typed in, first the default; the native joint wants rad / mm
FORMULA_UNITS = {"Angular": ("deg", "rad"), "Linear": ("mm", "m")}  # i18n-ok: unit symbols
_FORMULA_SCALE = {"deg": "pi/180", "m": "1000"}


MOTION_DEFAULT_TEXT = "90*time"  # BUG-2995: in the default unit; MOTION.CREATE's default is the same driver


def formula_text(text, motion_type, unit):
    """The formula the native joint solves, from one typed in ``unit`` (pure): degrees and metres are scaled
    to radians and millimetres; rad / mm pass unchanged."""
    text = str(text).strip()
    scale = _FORMULA_SCALE.get(unit) if unit in FORMULA_UNITS.get(motion_type, ()) else None
    return "(%s)*%s" % (text, scale) if scale else text


def next_frame(frame, frames, loop=False):
    """The frame Play shows after ``frame`` of ``frames``; None at the end unless it loops (pure)."""
    if frame + 1 < frames:
        return frame + 1
    return 0 if loop and frames else None


def motion_report(result):
    """The motion.run report of a MOTION.RUN result, or of a MOTION.CREATE run=True one (its second artifact)
    (pure); None when the result carries none."""
    return next((a.payload for a in result.artifacts if a.kind == "assembly_operation"
                 and a.payload.get("operation") == "motion.run"), None)


def _clear_preview():
    from .preview import clear  # noqa: PLC0415
    clear()


def motion_card(assembly, joint_names, run_create, run_run):
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyMotionCard", tr("Motion: {display_name}").format(
                                                                       display_name=display_name(assembly)))
    try:
        from PySide import QtGui
    except ImportError:  # pragma: no cover
        QtGui = QtWidgets
    dialog.resize(520, 520)
    form = QtWidgets.QFormLayout(dialog)
    joint = _combo(QtWidgets, dialog, "FoamCADMotionJoint", [(n, n) for n in joint_names], translate=False)
    form.addRow(tr("Driven joint"), joint)
    kind = _combo(QtWidgets, dialog, "FoamCADMotionType", (("Angular (rotation)", "Angular"), ("Linear (travel)", "Linear")))
    form.addRow(tr("Motion"), kind)
    formula = QtWidgets.QLineEdit(MOTION_DEFAULT_TEXT, dialog)
    formula.setObjectName("FoamCADMotionFormula")
    formula.setToolTip(tr("Function of time in seconds, in the unit chosen beside it."))
    unit = _combo(QtWidgets, dialog, "FoamCADMotionUnit", [(u, u) for u in FORMULA_UNITS["Angular"]],
                  translate=False)
    formula_row = QtWidgets.QHBoxLayout()
    formula_row.addWidget(formula, 1)
    formula_row.addWidget(unit)
    form.addRow(tr("Formula f(time)"), formula_row)
    name = QtWidgets.QLineEdit("Motion", dialog)  # BUG-2995: MOTION.CREATE's name key
    name.setObjectName("FoamCADMotionName")
    name.setToolTip(tr("Name of the motion object"))
    form.addRow(tr("Name"), name)

    def refill_units(_index=None):
        unit.clear()
        for name in FORMULA_UNITS[kind.currentData()]:
            unit.addItem(name, name)

    kind.currentIndexChanged.connect(refill_units)
    start = _spin(QtWidgets, dialog, "FoamCADMotionStart", 0.0, 0.0, 1e5, " s", 3)
    end = _spin(QtWidgets, dialog, "FoamCADMotionEnd", 1.0, 0.001, 1e5, " s", 3)
    step = _spin(QtWidgets, dialog, "FoamCADMotionStep", 0.1, 0.001, 1e4, " s", 3)
    form.addRow(tr("Start"), start)
    form.addRow(tr("End"), end)
    form.addRow(tr("Output step"), step)
    status = _status(QtWidgets, dialog, "FoamCADMotionStatus")
    tool_guidance.set_note(
        status, tr("Create and run solves every frame."),
        tr("The native solver drives the joint through time. Create and run solves every frame."))
    form.addRow(status)
    plot = MotionPlot.make(QtWidgets, QtGui, QtCore, dialog)
    form.addRow(plot)
    series = _combo(QtWidgets, dialog, "FoamCADMotionSeries", (("Angle (deg)", "angle_deg"), ("Travel (mm)", "travel_mm")))
    form.addRow(tr("Plot"), series)
    slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, dialog)  # A5-13: scrub the solved frames
    slider.setObjectName("FoamCADMotionSlider")
    slider.setRange(0, 0)
    slider.setEnabled(False)
    play = QtWidgets.QPushButton(tr("Play"), dialog)
    play.setObjectName("FoamCADMotionPlay")
    play.setCheckable(True)
    play.setEnabled(False)
    playback = QtWidgets.QHBoxLayout()
    playback.addWidget(play)
    playback.addWidget(slider, 1)
    form.addRow(tr("Frame"), playback)
    row = QtWidgets.QHBoxLayout()
    run = QtWidgets.QPushButton(tr("Create and run"), dialog)
    run.setObjectName("FoamCADMotionRun")
    close = QtWidgets.QPushButton(tr("Close"), dialog)
    for button in (run, close):
        row.addWidget(button)
    form.addRow(row)
    state = {"samples": [], "created": False, "frames": 0, "busy": False, "poses": None}

    def replot():
        plot.set_samples(state["samples"], series.currentData())

    def create_and_run():
        if joint.currentData() is None:
            status.setText(tr("The assembly has no Revolute, Slider or Cylindrical joint to drive."))
            return
        try:
            # BUG-3464: one operation (MOTION.CREATE run=True) creates and solves, so it is one undo step
            status.setText(tr("Solving…"))
            run_create({"joint": joint.currentData(), "motion_type": kind.currentData(),
                        "formula": formula_text(formula.text(), kind.currentData(), unit.currentData()),
                        "start": start.value(), "end": end.value(), "step": step.value(), "run": True,
                        **({"name": name.text().strip()} if name.text().strip() else {})},
                       ran)   # 2D.2: `ran` runs once its worker ends
        except Exception as exc:
            status.setText(tr("Motion failed: {exc}").format(exc=kernel_words(exc)))

    def ran(report):
        if report is None:
            status.setText(tr("Motion failed; see the report view."))
            return
        state["samples"] = report["samples"]
        state["frames"] = report["frames"]
        state["poses"] = report.get("poses")
        slider.blockSignals(True)
        slider.setRange(0, max(0, report["frames"] - 1))
        slider.setValue(0)
        slider.blockSignals(False)
        slider.setEnabled(report["frames"] > 1)
        play.setEnabled(report["frames"] > 1)
        status.setText(tr("{frames} frame(s) solved in {elapsed_ms:.0f} ms. Drag the slider or Play to see "
                          "them.").format(
                           frames=report['frames'], elapsed_ms=report['elapsed_ms']))
        replot()

    def show_frame(index, then=None):
        if state["poses"]:  # M7 D-B055-5: a preview of the frame; the model stays as it is (no undo step)
            from .preview import clear, display  # noqa: PLC0415
            try:
                moved = state["poses"][index]
                if moved:
                    display(assembly.Document, assembly_configs.placements_preview(assembly, moved),
                            scope=set(moved))
                else:
                    clear()
            except Exception as exc:  # noqa: BLE001 - the frame is not shown; the card stays
                play.setChecked(False)
                status.setText(tr("Could not show the frame: {exc}").format(exc=kernel_words(exc)))
                return
            if then is not None:
                then()
            return
        state["busy"] = True

        def shown(_report):
            state["busy"] = False
            if then is not None:
                then()

        try:
            run_run({"frame": index}, shown)
        except Exception as exc:
            state["busy"] = False
            play.setChecked(False)
            status.setText(tr("Could not show the frame: {exc}").format(exc=kernel_words(exc)))

    def scrub(index):
        if not play.isChecked() and not state["busy"]:
            show_frame(index)

    def tick():  # each frame waits for the one before it to be shown
        if not play.isChecked():
            return
        following = next_frame(slider.value(), state["frames"])
        if following is None:
            play.setChecked(False)
            return
        slider.blockSignals(True)
        slider.setValue(following)
        slider.blockSignals(False)
        show_frame(following, lambda: QtCore.QTimer.singleShot(40, tick))

    def toggled(on):
        play.setText(tr("Pause") if on else tr("Play"))
        if on:
            if next_frame(slider.value(), state["frames"]) is None:
                slider.setValue(0)
            tick()

    run.clicked.connect(create_and_run)
    slider.sliderReleased.connect(lambda: scrub(slider.value()))
    slider.valueChanged.connect(lambda value: None if slider.isSliderDown() else scrub(value))
    play.toggled.connect(toggled)
    dialog.finished.connect(lambda *_a: play.setChecked(False))
    dialog.finished.connect(lambda *_a: _clear_preview())  # M7 D-B055-5: the model is back as it was
    series.currentIndexChanged.connect(lambda _i: replot())
    close.clicked.connect(dialog.reject)
    # BUG-2988: the C2 host (one Esc closes; a refusal shows in the status line); Create and run stays its own
    # button because it creates the motion and solves its frames, and the card stays open to scrub them.
    card_host.adopt(dialog, status)
    dialog._foamcad_fields = {"joint": joint, "motion_type": kind, "formula": formula, "start": start, "end": end,
                              "step": step, "name": name}
    return _show(dialog)


class AssemblyMotion(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.MOTION.CREATE"
    menu_text = "Motion…"
    tool_tip = "Drive a Revolute, Slider or Cylindrical joint with a time formula and plot the result"
    icon_key = "asmsimulation"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Motion of"))
        if assembly is None:
            return
        group = next((o for o in assembly.Group if getattr(o, "TypeId", "") == "Assembly::JointGroup"), None)
        joints = [j.Name for j in (group.Group if group is not None else ())
                  if is_joint(j) and str(getattr(j, "JointType", "")) in ("Revolute", "Slider", "Cylindrical")]
        if not joints:
            assembly_ui.warn(tr("Motion drives a Revolute, Slider or Cylindrical joint; make one with Mate "
                             "(Hinge/Slider/Concentric) first."))
            return

        def reported(then):
            """2D.2: `then(report)` once its worker ends (the motion.run report); None if it did not succeed."""
            return lambda result: then is not None and then(None if result is None else motion_report(result))

        # each operation id is spelled at its _execute call, where gui_coverage_check finds the binding (W7-X22)
        motion_card(assembly, joints,
                    lambda params, then=None: when_done(
                        _execute("CAD.ASSEMBLY.MOTION.CREATE", assembly=assembly.Name, **params), reported(then)),
                    lambda params, then=None: when_done(
                        _execute("CAD.ASSEMBLY.MOTION.RUN", assembly=assembly.Name, **params), reported(then)))


COMMANDS = {
    "FoamCAD_AssemblyMate": AssemblyMate,
    "FoamCAD_AssemblyPattern": AssemblyPattern,
    "FoamCAD_AssemblyReplace": AssemblyReplace,
    "FoamCAD_AssemblyInterference": AssemblyInterference,
    "FoamCAD_AssemblyBom": AssemblyBom,
    "FoamCAD_AssemblyExplodeSteps": AssemblyExplodeSteps,
    "FoamCAD_AssemblyExplodeLines": AssemblyExplodeLines,
    "FoamCAD_AssemblyMotion": AssemblyMotion,
}
