# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-41: ordered pick lists for the armed surface tools (Loft, Sweep, Fill, Network, Blend).

A surface tool's input is a set of ordered lists -- sections, guides, boundary
edges, support faces -- not one selection. `PickList` holds them. A pick lands
on the active list, or on the next list that takes its kind when the active one
cannot; rows can be reordered and removed, and a row carries its own options
(continuity, support face). The pure half has no FoamCAD and no Qt
(`Test/test_pick_list.py`); below the runtime divider, `PickPanel` draws the
lists in the Options dock as reorderable chips, `Chips` puts per-edge controls
in the canvas, and `PickSession` feeds viewport picks into the lists.
"""

from __future__ import annotations

from dataclasses import dataclass
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]


@dataclass(frozen=True)
class Slot:
    """One ordered list of a tool."""

    key: str
    label: str
    kinds: tuple[str, ...]
    #: 0: any number of rows.
    limit: int = 0
    #: Per-row options as (name, default).
    attrs: tuple[tuple[str, str], ...] = ()
    #: True: a pick of an object's edge or face lists the whole object (a
    #: sketch picked in the view arrives as Sketch.Edge3).
    whole: bool = False
    #: BUG-4183/4244: True: a face pick lists its whole object too (a one-face surface body picked as a Loft
    #: section or a Sweep profile), instead of passing on to a later list that takes faces.
    faces: bool = False
    #: BUG-4184: after this many rows the next pick goes to the next list (Sweep: one profile, then the path);
    #: the list still takes more rows when it is made active again. 0: only a full list hands on.
    hand_on: int = 0
    #: BUG-3573: True for a one-row list: a pick while it is active and full replaces its row, and a pick of what
    #: another one-row list holds swaps the two (Combine's Base body / Tool body), instead of "already listed".
    replace: bool = False


#: A6-11: the properties a driven feature shows as an in-canvas dimension ("Pull001.Distance" is a Dimension).
# BUG-2459: pick kinds as words, translated whole; the kind codes themselves stay English values.
KIND_WORDS = {"Face": "face", "Edge": "edge", "Vertex": "vertex", "Body": "body", "Component": "component",
              "Dimension": "dimension", "Point": "point", "Folder": "folder"}
KIND_ARTICLES = {"Face": "a face", "Edge": "an edge", "Vertex": "a vertex", "Body": "a body",
                 "Component": "a component", "Dimension": "a dimension", "Point": "a point",
                 "Folder": "a folder"}


def kind_word(kind) -> str:
    """``"edge"`` for the code ``"Edge"``, in the interface language."""
    return tr(KIND_WORDS[kind]) if kind in KIND_WORDS else kind.lower()  # i18n-ok: an unknown code as is


def kind_with_article(kind) -> str:
    """``"an edge"`` for the code ``"Edge"``, in the interface language."""
    if kind in KIND_ARTICLES:
        return tr(KIND_ARTICLES[kind])
    return ("an " if kind[:1] in "AEIOU" else "a ") + kind.lower()  # i18n-ok: an unknown code as is


def filter_lift(current, slots) -> tuple:
    """BUG-4322: the element kinds the *slots* take that the selection filter *current* drops, or ().

    A Face filter left on from earlier (the status-bar chip, view_select) removed every edge click before a pick
    list saw it, so an edge box stayed empty with no word why. While such a list takes view picks its
    `PickSession` lifts the filter to Smart, as an armed tool sets its own (`toolmode.arm`), and puts it back when
    the session closes."""
    try:
        from .selection_tools import parse_filter  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from selection_tools import parse_filter  # type: ignore[no-redef]  # noqa: PLC0415
    modes = parse_filter(current)
    if "Smart" in modes:
        return ()
    kinds = []
    for slot in slots:
        for kind in tuple(slot.kinds) + (("Face",) if slot.faces else ()):
            if kind in ("Face", "Edge", "Vertex") and kind not in modes and kind not in kinds:
                kinds.append(kind)
    return tuple(kinds)


def filter_lift_note(current, dropped) -> str:
    """The status-line sentence while `filter_lift` has set the filter *current* aside."""
    what = tr(" or ").join(kind_word(kind) for kind in dropped)
    return tr("Selection filter {current} is off while picking (it drops {what} picks); it comes back when "
              "picking ends.").format(current=current, what=what)


def form_filter_note(session, current, empty_slots) -> str:
    """BUG-4322 (R13-C2 replay): the filter sentence a form's status line keeps after its own text.

    With a pick session it is the session's note (the filter is lifted while it picks). With none (the form opened
    on a selection, so no box took the view) and a filter that drops a kind an empty box takes, it says how to pick
    them. The form's preview refusal ("pick the two curves") had replaced the note in both cases."""
    if session is not None:
        return getattr(session, "filter_note", "")
    dropped = filter_lift(current, empty_slots) if empty_slots else ()
    if not dropped:
        return ""
    what = tr(" or ").join(kind_word(kind) for kind in dropped)
    return tr("Selection filter {current} drops {what} picks; press Pick by the box to pick them (the filter is "
              "off while picking).").format(current=current, what=what)


def with_filter_note(text, note) -> str:
    """*text* followed by the filter *note*, once."""
    text = str(text or "")
    if not note or note in text:
        return text
    return (text + " " + note) if text else note


DIMENSION_PROPERTIES = ("Distance", "Length", "Angle", "Radius", "Diameter", "Height", "Width", "Depth",
                        "Thickness")


def dimension_target(ref):
    """A6-11: what a dimension pick names. ``"Sketch.Constraint3"`` -> ``("Sketch", "constraint", 2)`` (the
    0-based index into ``Constraints``); ``"Pull001.Distance"`` -> ``("Pull001", "property", "Distance")``;
    None for anything else."""
    head, _, sub = str(ref).rpartition(".")
    if not head:
        return None
    if sub.startswith("Constraint") and sub[len("Constraint"):].isdigit() and int(sub[len("Constraint"):]) > 0:
        return head, "constraint", int(sub[len("Constraint"):]) - 1  # i18n-ok: kind code
    if sub in DIMENSION_PROPERTIES:
        return head, "property", sub  # i18n-ok: kind code
    return None


def kind_of(ref: str) -> str:
    """'Obj' -> 'Body', 'Obj.Edge3' -> 'Edge'; a sub-path is read on its last segment, so an assembly pick
    'Asm.Part.Face1' is a Face and 'Asm.Part.' (FoamCAD's spelling of a whole object inside a container) a Body."""
    sub = str(ref).partition(".")[2]
    if not sub:
        return "Body"  # i18n-ok: kind code
    last = sub.rpartition(".")[2]
    if not last:
        return "Body"  # i18n-ok: kind code
    if last.startswith("Constraint") or last in DIMENSION_PROPERTIES:
        return "Dimension"  # i18n-ok: kind code; A6-11: a sketch constraint, or a feature's dimension property
    for kind in ("Face", "Edge", "Vertex"):
        if last.startswith(kind):
            return kind
    return last


def object_of(ref: str) -> str:
    """The object a pick is on: 'Box.Face1' -> 'Box', 'Asm.Part.Face1' -> 'Asm.Part.', 'Box' -> 'Box'."""
    head, _, sub = str(ref).partition(".")
    path = sub.rpartition(".")[0]
    return head + "." + path + "." if path else head


#: Every element kind a whole-body list reduces to its object.
WHOLE_BODY_KINDS = ("Body", "Face", "Edge", "Vertex")


class PickList:
    """The ordered lists of one armed tool."""

    def __init__(self, slots):
        self.slots = tuple(slots)
        if not self.slots:
            raise ValueError(tr("a pick list needs at least one slot"))
        self.rows = {slot.key: [] for slot in self.slots}
        self.active = self.slots[0].key

    def slot(self, key) -> Slot:
        return next(slot for slot in self.slots if slot.key == key)

    def refs(self, key) -> list:
        return [row["ref"] for row in self.rows[key]]

    def all_refs(self) -> list:
        return [row["ref"] for slot in self.slots for row in self.rows[slot.key]]

    def find(self, ref):
        """(slot key, index) of `ref`, or None."""
        for key, rows in self.rows.items():
            for index, row in enumerate(rows):
                if row["ref"] == ref:
                    return key, index
        return None

    def full(self, key) -> bool:
        limit = self.slot(key).limit
        return bool(limit) and len(self.rows[key]) >= limit

    def listed(self, key, ref) -> str:
        """`ref` as list `key` stores it."""
        return object_of(ref) if self.slot(key).whole else str(ref)

    def kinds(self, key) -> tuple:
        """The pick kinds list `key` takes."""
        slot = self.slot(key)
        # A whole-body list (kinds ("Body",), whole) takes a face, edge or vertex pick as its object.
        kinds = WHOLE_BODY_KINDS if slot.whole and slot.kinds == ("Body",) else slot.kinds
        return kinds + ("Face",) if slot.faces else kinds

    def takes(self, key, ref) -> bool:
        return (kind_of(ref) in self.kinds(key) and not self.full(key)
                and self.find(self.listed(key, ref)) is None)

    def replace(self, ref):
        """BUG-3573: put `ref` on the active one-row list that is full (``Slot.replace``); the key or None. What
        another one-row replacing list holds swaps places with the active row."""
        key = self.active
        slot = self.slot(key)
        if not (slot.replace and slot.limit == 1 and self.full(key)) or kind_of(ref) not in self.kinds(key):
            return None
        listed, old = self.listed(key, ref), self.rows[key][0]
        if old["ref"] == listed:
            return None  # the same pick again
        where = self.find(listed)
        if where is not None:
            other = self.slot(where[0])
            if not (other.replace and other.limit == 1) or kind_of(old["ref"]) not in self.kinds(where[0]):
                return None
            self.rows[where[0]][0] = dict(other.attrs, ref=old["ref"])
        self.rows[key][0] = dict(slot.attrs, ref=listed)
        return key

    def add_to(self, key, ref):
        """Append `ref` to list `key` if it takes it; the key or None."""
        if not self.takes(key, ref):
            return None
        row = {"ref": self.listed(key, ref)}
        row.update(dict(self.slot(key).attrs))
        self.rows[key].append(row)
        if key == self.active and (self.full(key) or len(self.rows[key]) == self.slot(key).hand_on):
            keys = [slot.key for slot in self.slots]
            at = keys.index(key)
            self.active = next((k for k in keys[at + 1:] + keys[:at] if not self.full(k)), key)
        return key

    def add(self, ref):
        """Put `ref` on the active list, else the next list that takes it; the key or None.

        A list that fills up hands the active role to the next list with room,
        so Blend's two edges or Loft's start and end faces are picked in one go.
        A ref already listed is ignored, and so is another edge of an object
        the active list already holds whole (a second click on a section).
        """
        replaced = self.replace(ref)
        if replaced is not None:
            return replaced
        if self.find(self.listed(self.active, ref)) is not None:
            return None
        owner = self.find(object_of(ref))
        if owner is not None and self.slot(owner[0]).hand_on and self.slot(owner[0]).whole:
            return None  # BUG-4184: another click on the profile after the list handed on is not a path pick
        keys = [slot.key for slot in self.slots]
        at = keys.index(self.active)
        for key in keys[at:] + keys[:at]:
            if self.add_to(key, ref) is not None:
                return key
        return None

    def seed(self, refs):
        for ref in refs:
            self.add(ref)

    def remove(self, key, index):
        del self.rows[key][index]

    def discard(self, ref) -> bool:
        """Drop the row of `ref` (or of its object, in a whole-object list)."""
        where = self.find(ref)
        if where is None:
            owner = object_of(ref)
            where = self.find(owner)
            if where is not None and not self.slot(where[0]).whole:
                where = None
        if where is None:
            return False
        self.remove(*where)
        return True

    def move(self, key, index, delta) -> int:
        """Move a row up (-1) or down (+1); its new index."""
        rows = self.rows[key]
        target = max(0, min(len(rows) - 1, index + delta))
        rows.insert(target, rows.pop(index))
        return target

    def reorder(self, key, refs):
        """Take the order of a drag-and-drop: `refs` must be the same rows."""
        by_ref = {row["ref"]: row for row in self.rows[key]}
        if sorted(refs) != sorted(by_ref):
            raise ValueError(tr("a reorder must keep the same rows"))
        self.rows[key] = [by_ref[ref] for ref in refs]

    def set(self, key, index, name, value):
        row = self.rows[key][index]
        if name not in row or name == "ref":
            raise KeyError(f"{key} rows have no option {name!r}")
        row[name] = value

    def clear(self):
        for rows in self.rows.values():
            rows.clear()
        self.active = self.slots[0].key

    def rejected(self, ref) -> str:
        """Why a pick of `ref` landed on no list."""
        listed = [k for k in self.rows if self.find(self.listed(k, ref)) is not None]
        if listed:
            return tr("%s is already listed") % ref
        kind = kind_of(ref)
        wanting = [tr(s.label) for s in self.slots if kind in s.kinds or (s.faces and kind == "Face")]
        if not wanting:
            return tr("a %s does not go on any list here") % kind_word(kind_of(ref))
        return tr("%s is full; remove a row first") % tr(" and ").join(wanting)

    def prompt(self) -> str:
        """The status prompt: what the next pick goes to, and the Enter/Esc convention."""
        slot = self.slot(self.active)
        kinds = tr(" or ").join(kind_word(kind) for kind in slot.kinds)
        return tr("Pick %s for %s (%d)  ·  Enter to apply, Esc to cancel") % (
            kinds, tr(slot.label), len(self.rows[slot.key]))


class Waiting:
    """What a preview of incomplete lists returns: the panel shows its message, nothing is drawn."""

    status = "WAITING"
    artifacts = ()

    def __init__(self, message):
        self.message = message


# --------------------------------------------------------------- runtime
#
# Everything below needs a live FoamCAD GUI session.


def _qt():  # pragma: no cover - GUI
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtWidgets


def support_choices(ref, first="none"):  # pragma: no cover - GUI
    """`first` and the faces of the edge's object that the edge bounds."""
    import FoamApp  # noqa: PLC0415

    name, _, sub = ref.partition(".")
    obj = FoamApp.ActiveDocument.getObject(name) if FoamApp.ActiveDocument else None
    if obj is None or not sub.startswith("Edge"):
        return [first]
    try:
        edge = obj.Shape.getElement(sub)
        faces = [f"{name}.Face{i}" for i, face in enumerate(obj.Shape.Faces, 1)
                 if any(edge.isSame(e) for e in face.Edges)]
    except Exception:  # noqa: BLE001 - a broken shape offers no supports
        faces = []
    return [first] + faces


def anchor(ref):  # pragma: no cover - GUI
    """A 3D point to hang a ref's canvas chip on: an edge's midpoint, else the shape's centre."""
    import FoamApp  # noqa: PLC0415

    name, _, sub = ref.partition(".")
    obj = FoamApp.ActiveDocument.getObject(name) if FoamApp.ActiveDocument else None
    if obj is None:
        return None
    try:
        shape = obj.Shape.getElement(sub) if sub else obj.Shape
        if sub.startswith("Edge"):
            edge = shape.Edges[0]
            point = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
        else:
            point = shape.BoundBox.Center
        return (float(point.x), float(point.y), float(point.z))
    except Exception:  # noqa: BLE001
        return None


class PickPanel:  # pragma: no cover - GUI
    """The lists as chips in the Options dock: pick target, reorder (drag or Up/Down), remove,
    per-row options."""

    def __init__(self, model, parent, on_change, choices=None):
        QtCore, QtGui, QtWidgets = _qt()
        self.model = model
        self.on_change = on_change
        self.choices = choices or {}
        self.widget = QtWidgets.QWidget(parent)
        self.widget.setObjectName("FoamCADPickLists")
        # BUG-3607: the style sheet's 80 px button minimum made each Up / Down / Remove row 330 px wide, wider than
        # the dock, so the panel scrolled sideways
        self.widget.setStyleSheet("QPushButton { min-width: 0px; padding-left: 4px; padding-right: 4px; }")
        # BUG-3607: while a list still waits for its pick the form opens at the top, the lists in view
        self.widget._foamcad_picking = lambda: not model.rows.get(model.active)
        layout = QtWidgets.QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.prompt = QtWidgets.QLabel(self.widget)
        self.prompt.setObjectName("FoamCADPickPrompt")
        self.prompt.setWordWrap(True)
        layout.addWidget(self.prompt)
        self.group = QtWidgets.QButtonGroup(self.widget)
        self.headers, self.lists, self.buttons = {}, {}, {}
        self.hidden = set()  # BUG-3607: lists that do not apply to the options (Sweep's Auxiliary spine)
        for slot in model.slots:
            header = QtWidgets.QRadioButton(self.widget)
            header.setObjectName("FoamCADPickTarget_" + slot.key)
            header.setToolTip(tr("New picks go to %s") % slot.label)
            header.toggled.connect(lambda on, key=slot.key: on and self._activate(key))
            self.group.addButton(header)
            listing = QtWidgets.QListWidget(self.widget)
            listing.setObjectName("FoamCADPickList_" + slot.key)
            listing.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
            listing.setDefaultDropAction(QtCore.Qt.MoveAction)
            listing.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
            listing.model().rowsMoved.connect(
                lambda *_a, key=slot.key: QtCore.QTimer.singleShot(0, lambda: self._dropped(key)))
            shortcut_type = getattr(QtGui, "QShortcut", None) or QtWidgets.QShortcut
            delete = shortcut_type(QtGui.QKeySequence(QtCore.Qt.Key_Delete), listing)
            delete.setContext(QtCore.Qt.WidgetShortcut)
            delete.activated.connect(lambda key=slot.key: self._button(key, 0))
            row = QtWidgets.QWidget(self.widget)  # BUG-3607: shown only while its list holds rows
            row.setObjectName("FoamCADPickButtons_" + slot.key)
            buttons = QtWidgets.QHBoxLayout(row)
            buttons.setContentsMargins(0, 0, 0, 0)
            for text, action in (("Up", -1), ("Down", 1), ("Remove", 0)):
                if action and slot.limit == 1:
                    continue  # one row: nothing to reorder
                button = QtWidgets.QPushButton(tr(text), row)
                button.setObjectName("FoamCADPick%s_%s" % (text, slot.key))
                button.setAutoDefault(False)
                button.clicked.connect(lambda _c=False, key=slot.key, a=action: self._button(key, a))
                buttons.addWidget(button)
            layout.addWidget(header)
            layout.addWidget(listing)
            layout.addWidget(row)
            self.headers[slot.key], self.lists[slot.key], self.buttons[slot.key] = header, listing, row
        self.refresh()

    def _activate(self, key):
        self.model.active = key
        self.on_change("active")

    def _button(self, key, action):
        listing = self.lists[key]
        index = listing.currentRow()
        if index < 0 or index >= len(self.model.rows[key]):
            return
        if action:
            index = self.model.move(key, index, action)
        else:
            self.model.remove(key, index)
            index = min(index, len(self.model.rows[key]) - 1)
        self.refresh()
        listing.setCurrentRow(index)
        self.on_change("rows")

    def _dropped(self, key):
        QtCore, _, _ = _qt()
        listing = self.lists[key]
        refs = [listing.item(i).data(QtCore.Qt.UserRole) for i in range(listing.count())]
        try:
            self.model.reorder(key, refs)
        except ValueError:
            pass
        self.refresh()
        self.on_change("rows")

    def _row_widget(self, key, index, row, parent):
        _, _, QtWidgets = _qt()
        box = QtWidgets.QWidget(parent)
        line = QtWidgets.QHBoxLayout(box)
        line.setContentsMargins(4, 0, 4, 0)
        line.setSpacing(4)
        line.addStretch(1)  # the row's own text shows the reference, under the box
        for name, _default in self.model.slot(key).attrs:
            combo = _choice_combo(box)
            combo.setObjectName("FoamCADPick_%s_%d_%s" % (key, index, name))
            source = self.choices.get(name)
            options = source(row["ref"]) if callable(source) else list(source or ())
            if row[name] not in options:
                options = [row[name]] + [o for o in options if o != row[name]]
            combo.addItems(options)
            combo.setCurrentText(row[name])
            combo.currentIndexChanged.connect(
                lambda _i, c=combo, k=key, i=index, n=name: self.set(k, i, n, c.currentText()))
            line.addWidget(combo)
        return box

    def set(self, key, index, name, value):
        if self.model.rows[key][index][name] == value:
            return
        self.model.set(key, index, name, value)
        self.on_change("attrs")

    def say(self, text=""):
        """The prompt line: `text`, or what the next pick goes to."""
        self.prompt.setText(text or self.model.prompt())

    def refresh(self):
        QtCore, _, QtWidgets = _qt()
        self.say()
        for slot in self.model.slots:
            header = self.headers[slot.key]
            count = len(self.model.rows[slot.key])
            limit = tr(" of %d") % slot.limit if slot.limit else ""
            header.blockSignals(True)
            header.setText("%s (%d%s)" % (slot.label, count, limit))
            header.setChecked(self.model.active == slot.key)
            header.blockSignals(False)
            listing = self.lists[slot.key]
            current = listing.currentRow()
            listing.blockSignals(True)
            listing.clear()
            for index, row in enumerate(self.model.rows[slot.key]):
                item = QtWidgets.QListWidgetItem(listing)
                item.setData(QtCore.Qt.UserRole, row["ref"])
                item.setText("%d  %s" % (index + 1, row["ref"]))  # BUG-3777: a row with options read blank
                if slot.attrs:
                    box = self._row_widget(slot.key, index, row, listing)
                    item.setSizeHint(box.sizeHint())
                    listing.setItemWidget(item, box)
            listing.setCurrentRow(min(current, listing.count() - 1))
            listing.blockSignals(False)
            self._fit(slot, listing, count)

    def show_slots(self, shown):
        """BUG-3607: show only the lists in `shown` (None: all); a list that holds picks or takes the next pick
        stays."""
        hidden = set() if shown is None else {slot.key for slot in self.model.slots if slot.key not in shown}
        if hidden != self.hidden:
            self.hidden = hidden
            self.refresh()

    def _fit(self, slot, listing, count):
        """BUG-3607: a list is as tall as its rows (one row when empty, up to 120 px, one-row lists 34 px) and shows
        only while it holds rows or takes the next pick; Up / Down / Remove only while it holds rows. Six empty
        120 px lists with their buttons made the Sweep panel about 1150 px tall."""
        rows = sum(listing.sizeHintForRow(index) for index in range(count))
        cap = 34 if slot.limit == 1 else 120
        listing.setFixedHeight(min(cap, max(34, rows + 2 * listing.frameWidth() + 2)))
        active = self.model.active == slot.key
        self.headers[slot.key].setVisible(bool(count) or active or slot.key not in self.hidden)
        listing.setVisible(bool(count) or active)
        self.buttons[slot.key].setVisible(bool(count))


class Chip:  # pragma: no cover - GUI
    """A small control strip in the canvas beside a 3D point; drag its title to move it aside."""

    STYLE = """
        QFrame#FoamCADChip { background-color: rgba(%(panel)s, 225);
            border: 1px solid rgba(%(border)s, 200); border-radius: 5px; }
        QLabel { color: %(soft)s; font-size: 11px; background: transparent; }
        QLabel#FoamCADChipGrip { color: %(accent)s; font-weight: bold; }
    """

    def __init__(self, viewport, name, title, point):
        QtCore, _, QtWidgets = _qt()
        self.point = point
        self.offset = None  # set once the user moves the chip
        self.frame = QtWidgets.QFrame(viewport)
        self.frame.setObjectName("FoamCADChip")
        self.frame.setProperty("chip", name)
        from .canvas_theme import themed  # BUG-4633: light in the Light theme
        self.frame.setStyleSheet(themed(self.STYLE))
        self.frame.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.layout = QtWidgets.QHBoxLayout(self.frame)
        self.layout.setContentsMargins(5, 2, 5, 2)
        self.layout.setSpacing(4)
        # BUG-4629: the frame is shown before its controls; the layout shows them a turn later, so adjustSize sized it
        # for the title only and squeezed the rest ("F R" and a sliver of spin box). The frame now follows the layout.
        self.layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetFixedSize)
        self.grip = QtWidgets.QLabel(title, self.frame)
        self.grip.setObjectName("FoamCADChipGrip")
        self.grip.setToolTip(tr("Drag to move this control out of the way"))
        self.grip.setCursor(QtCore.Qt.SizeAllCursor)
        self.layout.addWidget(self.grip)
        self.filter = _grip_filter(self)
        self.grip.installEventFilter(self.filter)
        self.drag = None
        #: (signal, slot) connections on dock widgets, cut when the chip goes.
        self.links = []
        self.frame.show()

    def combo(self, name, choices, current, changed):
        _, _, QtWidgets = _qt()
        combo = _choice_combo(self.frame)
        combo.setObjectName("FoamCADChipCombo_" + name)
        combo.addItems(list(choices))
        combo.setCurrentText(current)
        combo.currentIndexChanged.connect(lambda *_: changed(combo.currentText()))
        self.layout.addWidget(combo)
        self.frame.adjustSize()
        return combo

    def mirror(self, name, dock_combo):
        """A combo kept equal to a dock combo, both ways."""
        combo = self.combo(name, [dock_combo.itemText(i) for i in range(dock_combo.count())],
                           dock_combo.currentText(),
                           lambda text: dock_combo.currentText() != text and dock_combo.setCurrentText(text))

        def follow(*_):
            text = dock_combo.currentText()  # BUG-2459: a choice combo's value, not its drawn text
            if combo.currentText() != text:
                combo.blockSignals(True)
                combo.setCurrentText(text)
                combo.blockSignals(False)

        dock_combo.currentIndexChanged.connect(follow)
        self.links.append((dock_combo.currentIndexChanged, follow))
        return combo

    def scrub(self, name, label, spin):
        """A value mirrored from a dock spin box: type into it, or drag its label sideways."""
        QtCore, _, QtWidgets = _qt()
        handle = QtWidgets.QLabel(label, self.frame)
        handle.setObjectName("FoamCADChipScrub_" + name)
        handle.setCursor(QtCore.Qt.SizeHorCursor)
        handle.setToolTip(tr("Drag sideways to change %s") % label.lower())
        mirror = number_spin_box(self.frame)
        mirror.setObjectName("FoamCADChipValue_" + name)
        mirror.setDecimals(spin.decimals())
        mirror.setRange(spin.minimum(), spin.maximum())
        mirror.setSingleStep(spin.singleStep())
        mirror.setValue(spin.value())
        mirror.setKeyboardTracking(False)
        mirror.valueChanged.connect(lambda v: spin.value() != v and spin.setValue(v))

        def follow(v):
            if mirror.value() != v:
                mirror.blockSignals(True)
                mirror.setValue(v)
                mirror.blockSignals(False)

        spin.valueChanged.connect(follow)
        self.links.append((spin.valueChanged, follow))
        handle._foamcad_scrub = _scrub_filter(handle, mirror)
        handle.installEventFilter(handle._foamcad_scrub)
        self.layout.addWidget(handle)
        self.layout.addWidget(mirror)
        self.frame.adjustSize()
        return mirror

    def place(self, view):
        parent = self.frame.parentWidget()
        try:
            x, y = view.getPointOnScreen(*self.point)
        except Exception:  # noqa: BLE001 - the view may be closing
            return
        ratio = parent.devicePixelRatioF()
        qx, qy = float(x) / ratio, parent.height() - (float(y) + 1.0) / ratio
        inside = 0 <= qx <= parent.width() and 0 <= qy <= parent.height()
        self.frame.setVisible(inside)
        if not inside:
            return
        dx, dy = self.offset if self.offset is not None else (14, -self.frame.height() - 14)
        qx = max(4, min(int(qx + dx), parent.width() - self.frame.width() - 4))
        qy = max(4, min(int(qy + dy), parent.height() - self.frame.height() - 4))
        self.anchor_qt = (qx - dx, qy - dy)
        self.frame.move(qx, qy)

    def close(self):
        for signal, slot in self.links:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):  # the dock went first
                pass
        self.links = []
        self.frame.hide()
        self.frame.deleteLater()


def _event_filter(handler, parent=None):  # pragma: no cover - GUI
    """options_host's shared filter class: one per-call Qt subclass leaked a type each (BUG-215)."""
    try:
        from .options_host import _event_filter as make  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD flat import path
        from options_host import _event_filter as make  # type: ignore  # noqa: PLC0415
    return make(handler, parent)


def _grip_filter(chip):  # pragma: no cover - GUI
    QtCore, _, _ = _qt()

    def grip(watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            chip.drag = (event.globalPosition().toPoint(), chip.frame.pos())
            return True
        if kind == QtCore.QEvent.MouseMove and chip.drag is not None:
            origin, start = chip.drag
            at = start + event.globalPosition().toPoint() - origin
            chip.frame.move(at)
            ax, ay = getattr(chip, "anchor_qt", (at.x(), at.y()))
            chip.offset = (at.x() - ax, at.y() - ay)
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and chip.drag is not None:
            chip.drag = None
            return True
        return False

    return _event_filter(grip, chip.frame)


def _scrub_filter(handle, spin):  # pragma: no cover - GUI
    QtCore, _, _ = _qt()
    start = [None]

    def scrub(watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            start[0] = (event.globalPosition().x(), spin.value())
            return True
        if kind == QtCore.QEvent.MouseMove and start[0] is not None:
            x0, v0 = start[0]
            spin.setValue(v0 + (event.globalPosition().x() - x0) * spin.singleStep())
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and start[0] is not None:
            start[0] = None
            return True
        return False

    return _event_filter(scrub, handle)


class Chips:  # pragma: no cover - GUI
    """The canvas chips of one tool, re-placed as the camera moves."""

    def __init__(self, view):
        QtCore, _, _ = _qt()
        self.view = view
        self.viewport = view.graphicsView().viewport()
        self.chips = {}
        self.timer = QtCore.QTimer(self.viewport)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.place)
        self.timer.start()

    def rebuild(self, specs):
        """`specs`: [(name, title, point, build(chip))]; a chip the user moved keeps its offset."""
        offsets = {name: chip.offset for name, chip in self.chips.items()}
        self.clear()
        for name, title, point, build in specs:
            if point is None:
                continue
            chip = Chip(self.viewport, name, title, point)
            chip.offset = offsets.get(name)
            build(chip)
            self.chips[name] = chip
        self.place()

    def place(self):
        for chip in self.chips.values():
            chip.place(self.view)

    def clear(self):
        for chip in self.chips.values():
            chip.close()
        self.chips = {}

    def close(self):
        self.timer.stop()
        self.clear()


def batch_picks(model, refs):
    """A1-10: a burst of view picks (a box or lasso, Ctrl-clicks) into the lists in one pass.

    Returns ``(added, refused)``: ``added`` the ``(ref, key)`` pairs that landed, ``refused`` the refs no list
    takes (kind filter, full list, already listed). A ref listed before the burst is ignored, not refused.
    """
    added, refused = [], []
    for ref in dict.fromkeys(refs):
        if model.find(ref) is not None:
            continue
        key = model.add(ref)
        if key is None:
            refused.append(ref)
        else:
            added.append((ref, key))
    return added, refused


def refused_notice(model, refused) -> str:
    """The one notice line for the refs a burst dropped ("" when none were)."""
    refused = list(refused)
    if not refused:
        return ""
    first = model.rejected(refused[0])
    if len(refused) == 1:
        return first + "."
    return "%d picks dropped: %s, and %d more." % (len(refused), first, len(refused) - 1)


def _selected_refs():  # pragma: no cover - GUI
    """The view selection now, as "Object.Sub" / "Object" refs."""
    import FoamGui  # noqa: PLC0415

    try:
        rows = FoamGui.Selection.getSelectionEx("", 0)
    except Exception:  # noqa: BLE001 - nothing to read: treat as nothing selected
        return set()
    return {"%s.%s" % (row.ObjectName, sub) if sub else row.ObjectName
            for row in rows for sub in (tuple(row.SubElementNames) or ("",))}


class PickSession:  # pragma: no cover - GUI
    """Viewport picks into the lists, the lists back into the highlight; Enter applies.

    `on_pick(ref, key)`: the list `ref` landed on, None when refused, False when unselected.
    A1-10: picks arriving in one burst (a box or lasso selection) are added together and `on_pick`
    runs once, for the last one that landed; `notice(text)` then names the refused ones.
    """

    def __init__(self, model, on_pick, apply, translate=None, notice=None):
        import FoamGui  # noqa: PLC0415

        QtCore, _, _ = _qt()
        self.model = model
        #: ref -> ref, applied to every view pick first (a dimension field turns "Pull001" into "Pull001.Distance").
        convert = translate or (lambda ref: ref)
        self.on_pick = on_pick
        #: ref -> the point the view pick hit, in model coordinates (a point field reads it, A4-08).
        self.points = {}
        self.notice = notice
        self._queue = []  # A1-10: refs of the current burst, flushed once
        session = self

        def component(doc, obj, sub):
            """BUG-3687/3863: a pick inside a part stored in another file names its component of this document."""
            try:
                from .open_part import component_pick  # noqa: PLC0415
            except ImportError:  # FoamCAD's flat module path
                from open_part import component_pick  # type: ignore[no-redef]  # noqa: PLC0415
            import FoamApp  # noqa: PLC0415

            try:
                entries = FoamGui.Selection.getSelectionEx("", 0)
            except Exception:  # noqa: BLE001 - no selection to read: the pick as it came
                entries = ()
            return component_pick(FoamApp.ActiveDocument, doc, obj, sub, entries)

        class Observer:
            def addSelection(self, doc, obj, sub, pnt):  # noqa: N802 - FoamCAD API
                ref = convert(component(doc, obj, sub) or ("%s.%s" % (obj, sub) if sub else obj))
                try:
                    session.points[ref] = (float(pnt[0]), float(pnt[1]), float(pnt[2]))
                except (TypeError, IndexError, ValueError):  # a pick from the tree has no point
                    session.points.pop(ref, None)
                # A listed ref coming back is `sync` or a preview restoring the highlight
                # (preview._restore_private_preview_selection), not a pick.
                if session.model.find(ref) is None:
                    session._queue.append(ref)
                    if len(session._queue) == 1:
                        QtCore.QTimer.singleShot(0, session.flush)

            def removeSelection(self, doc, obj, sub):  # noqa: N802 - FoamCAD API
                ref = convert(component(doc, obj, sub) or ("%s.%s" % (obj, sub) if sub else obj))
                QtCore.QTimer.singleShot(0, lambda: session.dropped(ref))

        self.observer = Observer()
        FoamGui.Selection.addObserver(self.observer)
        #: BUG-4322: (the filter set aside, the filter set, the kinds it dropped) while this session picks
        self.lifted = None
        self._lift_filter()
        self.viewport = None
        self.keys = None
        try:
            self.viewport = FoamGui.activeDocument().activeView().graphicsView().viewport()
            self.keys = _enter_filter(apply)
            self.viewport.installEventFilter(self.keys)
        except Exception:  # noqa: BLE001 - Enter still works from the dock
            self.viewport = None

    def _statusbar(self):
        try:
            from . import statusbar  # noqa: PLC0415
        except ImportError:  # FoamCAD's flat module path
            import statusbar  # type: ignore[no-redef]  # noqa: PLC0415
        return statusbar

    def _lift_filter(self):
        try:
            bar = self._statusbar()
            current = bar.selection_filter()
            dropped = filter_lift(current, self.model.slots)
            if dropped:
                self.lifted = (current, bar.set_selection_filter("Smart"), dropped)  # i18n-ok: filter code
        except Exception:  # noqa: BLE001 - picking works with or without the chip
            self.lifted = None

    def _drop_lift(self):
        lifted, self.lifted = self.lifted, None
        if lifted is None:
            return
        try:
            bar = self._statusbar()
            if bar.selection_filter() == lifted[1]:  # the user has not chosen another filter meanwhile
                bar.set_selection_filter(lifted[0])
        except Exception:  # noqa: BLE001 - the chip may be gone with the window
            pass

    @property
    def filter_note(self) -> str:
        """BUG-4322: the sentence the form shows after its pick prompt while the filter is lifted, or ""."""
        return filter_lift_note(self.lifted[0], self.lifted[2]) if self.lifted is not None else ""

    def picked(self, ref):
        if self.observer is None:
            return
        self.on_pick(ref, self.model.add(ref))

    def flush(self):
        """A1-10: the queued burst into the lists; one `on_pick` (one sync), one notice line."""
        refs, self._queue = self._queue, []
        if self.observer is None or not refs:
            return
        added, refused = batch_picks(self.model, refs)
        if added:
            self.on_pick(*added[-1])
        elif refused:
            self.on_pick(refused[-1], None)
        if refused and (added or len(refused) > 1) and self.notice is not None:
            self.notice(refused_notice(self.model, refused))

    def dropped(self, ref):
        if self._queue:
            # M7 D-B073-1: a plain click on a drawing sheet unselects what was selected (one removeSelection
            # each) and selects the new item in the same click; that is a pick to add, not the old row unpicked.
            return
        if ref in _selected_refs():
            return  # the sheet re-selected it in the same change (a Ctrl+click elsewhere): still picked
        if self.observer is not None and self.model.discard(ref):
            self.on_pick(ref, False)  # a row removed, not a refused pick

    def sync(self):
        """Highlight exactly the listed refs (a plain click would otherwise drop earlier ones)."""
        import FoamApp  # noqa: PLC0415
        import FoamGui  # noqa: PLC0415

        doc = FoamApp.ActiveDocument
        if doc is None:
            return
        FoamGui.Selection.clearSelection()
        for ref in self.model.all_refs():
            name, _, sub = ref.partition(".")
            if sub in DIMENSION_PROPERTIES:
                sub = ""  # a feature's dimension highlights its object
            if doc.getObject(name) is not None:
                FoamGui.Selection.addSelection(doc.Name, name, sub)

    def close(self):
        import FoamGui  # noqa: PLC0415

        if self.observer is not None:
            FoamGui.Selection.removeObserver(self.observer)
            self.observer = None
        self._drop_lift()
        if self.viewport is not None and self.keys is not None:
            try:
                self.viewport.removeEventFilter(self.keys)
            except RuntimeError:  # the view closed first
                pass
        self.keys = None


def _enter_filter(apply):  # pragma: no cover - GUI
    QtCore, _, _ = _qt()

    def enter(watched, event):
        if (event.type() == QtCore.QEvent.KeyPress
                and event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)):
            QtCore.QTimer.singleShot(0, apply)
            return True
        return False

    return _event_filter(enter)


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
