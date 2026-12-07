# SPDX-License-Identifier: LGPL-2.1-or-later
"""Viewport mouse gestures: click depth (R5 P8) and directional box (R5 P9).

Both features are the same shape of change -- a mouse gesture given a meaning
the shipped commands already implement -- so they share a module and a rule:
**nothing here computes geometry and nothing here invents an operation.** A
gesture either resolves to a command that is already registered and already
lands on a committed Facade operation, or it resolves to a pure selection
change (`Gui.Selection` calls, no operation at all), or it is not wired.

That last case is why `UNWIRED` exists below rather than a comment. P8's
parity text asks for "double-click an edge -> loop", but `DIRECT.SELECT` is
seeded by a *face* (`foamcad/direct/handlers.py:select` raises `GeometryError`
for a seed outside the face list), so no operation expands an edge seed and
widening it changes a published Facade contract. D8 (UX-2) closed the gap
the other way round: the loop is a pure selection change like the triple
click (`EDGE_LOOP`, `selection_tools.loop_of`), not an operation, so the
contract is untouched. `UNWIRED` stays as the place any future gap is declared.

The pure half below -- what counts as a double click, which gesture a pick
resolves to, which side of a drag was started first, and whether a projected
entity falls inside the box -- is all arithmetic and table lookup, so the part
that decides what a mouse does is checkable without a mouse. Everything under
the runtime divider needs a live viewport.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


# ------------------------------------------------------------ P8: click depth

#: Sentinel for "select the whole object". Not a command, deliberately: taking
#: the body is a selection change with no operation behind it, and giving it a
#: fake command id would make the registry correspondence test pass on a name
#: that runs nothing.
WHOLE_BODY = "@whole-body"

#: Sentinel for "select the loop of edges the clicked edge belongs to" (D8).
#: A selection change like WHOLE_BODY, so it is not a command name either.
EDGE_LOOP = "@edge-loop"

#: How far the pointer may wander between presses and still count as the same
#: click. Qt's own double-click tolerance; a triple-click is three presses that
#: each stay inside it.
CLICK_RADIUS_PX = 4

#: Fallback for Qt's `doubleClickInterval()`, in milliseconds.
CLICK_INTERVAL_MS = 400

#: (pick kind, click count) -> what the gesture means. Every command value is
#: registered and drives `DIRECT.SELECT`; `WHOLE_BODY` drives no operation.
GESTURES = {
    ("Face", 2): "FoamCAD_SelectTangent",
    ("Face", 3): WHOLE_BODY,
    ("Edge", 2): EDGE_LOOP,
    ("Edge", 3): WHOLE_BODY,
    ("Vertex", 3): WHOLE_BODY,
    ("Body", 3): WHOLE_BODY,
}

#: (pick kind, click count) -> why P8's parity text asks for this and it is not
#: here. A declared gap, so the plan's claim and the code's behaviour can be
#: compared instead of assumed to agree.
UNWIRED = {}


def advance_click(state, x, y, when_ms, interval_ms=CLICK_INTERVAL_MS):
    """Fold one press into the running click count.

    Qt reports a double click as its own event type and stops there -- there is
    no triple-click event -- so the count is kept here instead. Presses that
    arrive inside the interval and inside `CLICK_RADIUS_PX` accumulate;
    anything else starts over at one.

    *state* is `(count, x, y, when_ms)`; the return value is the next state, so
    the caller holds no logic of its own.
    """
    count, previous_x, previous_y, previous_when = state or (0, 0, 0, 0)
    near = (
        abs(int(x) - int(previous_x)) <= CLICK_RADIUS_PX
        and abs(int(y) - int(previous_y)) <= CLICK_RADIUS_PX
    )
    soon = 0 <= (float(when_ms) - float(previous_when)) <= float(interval_ms)
    return ((count + 1) if (count and near and soon) else 1, int(x), int(y), when_ms)


def gesture_for(kind, clicks):
    """What a *clicks*-deep click on a *kind* means, or None.

    None covers three different situations on purpose -- an ordinary single
    click, a gesture nobody defined, and a gesture declared `UNWIRED` -- because
    the caller does the same thing in all three: leaves the click alone and lets
    FoamCAD's normal selection stand.
    """
    return GESTURES.get((str(kind or ""), int(clicks or 0)))


def next_depth(candidates, current):
    """The next pick under the cursor, cycling (P8's Alt+click).

    *candidates* is what the viewport reports under the pointer, nearest first.
    Returns the one after *current*, wrapping at the end, so repeated Alt+clicks
    walk down through coincident and occluded geometry and come back round.
    Returns None when there is nothing to cycle -- an empty list, or a single
    candidate, where "alternate depth" has no meaning and the click should be
    left alone rather than re-selecting what is already selected.
    """
    names = [str(name) for name in candidates or () if str(name)]
    if len(names) < 2:
        return None
    try:
        index = names.index(str(current))
    except ValueError:
        return names[0]
    return names[(index + 1) % len(names)]


#: BUG-3807: hits whose points lie this close (mm) to the front hit's point are at the click's depth.
COPLANAR_TOLERANCE = 1e-3


def coplanar_choice(hits, is_sheet, tolerance=COPLANAR_TOLERANCE):
    """BUG-3807: the index of the hit a plain click takes where a surface lies in a solid's face, or None.

    *hits* are the view's ``(owner, subname, (x, y, z))`` under the pointer, front first; *is_sheet(index)* says
    whether that hit's object is a surface (faces, no solid). The faces at the front hit's point tie on depth, and
    the ray pick returned whichever Coin drew first, nearly always the body; the surface, which can be reached no
    other way, wins the tie. None when there is no tie between a surface's face and another object's face (the
    click is left to the viewer)."""
    hits = list(hits or ())
    if len(hits) < 2:
        return None
    front = tuple(float(c) for c in hits[0][2])
    tied = []
    for index, (owner, sub, point) in enumerate(hits):
        if sum((float(a) - b) ** 2 for a, b in zip(point, front)) > tolerance * tolerance:
            break
        if "Face" in str(sub).rpartition(".")[2]:
            tied.append((index, owner))
    if len({owner for _index, owner in tied}) < 2:
        return None
    sheets = [index for index, _owner in tied if is_sheet(index)]
    if not sheets or len(sheets) == len(tied):
        return None
    return sheets[0]


#: BUG-4501: datum (construction) types. Their plane's face is a reference, not a surface: every document's
#: origin has three, so counting them made the pre-test always true; a hit on one is not a surface's face either.
DATUM_TYPES = ("App::DatumElement", "Part::Datum")


def is_datum(obj) -> bool:
    """BUG-4501: whether *obj* is a datum (origin plane, datum plane...), never a surface."""
    try:
        return any(obj.isDerivedFrom(type_id) for type_id in DATUM_TYPES)
    except Exception:  # noqa: BLE001 - not a document object: not a datum
        return False


class SheetIndex:
    """BUG-4501: whether any open document holds a surface, the exact pre-test of a press's coplanar pick-all.

    ``coplanar_choice`` ties only where a surface's face is hit, and a hit's shape is a document object's own
    shape, so with no surface in any open document no press can tie and the pick-all through every body under
    the pointer (BUG-3807) is skipped. Each document is read once; after that only objects reported changed
    (``changed``: created, deleted or a new Shape) are read again."""

    def __init__(self):
        self.known = {}  # document name -> (document, {object name: is a surface})
        self.stale = set()  # (document name, object name) changed since last read
        self.pending = {}  # document name -> object names not read yet (BUG-1673: ``prime``)

    def changed(self, document, name):
        self.stale.add((str(document), str(name)))

    def _forget_closed(self, documents):
        for name in [n for n in self.known if n not in documents]:
            del self.known[name]
            self.pending.pop(name, None)

    def _read(self, name, document, is_sheet, limit=None):
        """Read up to *limit* (all when None) of *document*'s unread objects: (none is left, objects read)."""
        entry = self.known.get(name)
        if entry is None or entry[0] is not document:  # new, or closed and reopened under the same name
            self.known[name] = entry = (document, {})
            self.pending[name] = [obj.Name for obj in document.Objects]
            self.stale = {key for key in self.stale if key[0] != name}  # every object is read anyway
        names = self.pending.get(name) or []
        count = len(names) if limit is None else max(0, min(limit, len(names)))
        for object_name in names[:count]:
            obj = document.getObject(object_name)
            if obj is not None:  # deleted meanwhile: nothing to read
                entry[1][object_name] = is_sheet(obj)
        del names[:count]
        if not names:
            self.pending.pop(name, None)
        return not names, count

    def prime(self, documents, is_sheet, limit):
        """BUG-1673: read at most *limit* unread objects ahead of the first press, so the press does not read a
        2,000-body document (about 200 ms); True when every open document has been read. A document still
        being read from its file waits (its objects are not all there yet)."""
        self._forget_closed(documents)
        done = True
        for name, document in documents.items():
            if getattr(document, "Restoring", False):
                done = False
                continue
            finished, count = self._read(name, document, is_sheet, limit)
            limit -= count
            done = done and finished
        # restoring a document reports every object's Shape as changed: those are read here too, not in the press
        return self._read_stale(is_sheet, max(0, limit), documents) and done

    def _read_stale(self, is_sheet, limit=None, documents=None):
        """Read up to *limit* (all when None) changed objects, skipping documents still being restored (they are
        in *documents*); True when none is left."""
        for key in list(self.stale):
            name, object_name = key
            entry = self.known.get(name)
            if documents is not None and getattr(documents.get(name), "Restoring", False):
                continue
            if limit is not None:
                if limit <= 0:
                    return False
                limit -= 1
            self.stale.discard(key)
            if entry is not None:
                obj = entry[0].getObject(object_name)
                if obj is None:
                    entry[1].pop(object_name, None)
                else:
                    entry[1][object_name] = is_sheet(obj)
        return not self.stale

    def any_sheet(self, documents, is_sheet):
        """*documents* maps the open documents' names to them; *is_sheet(obj)* says whether an object's shape is
        a surface (faces, no solid)."""
        self._forget_closed(documents)
        for name, document in documents.items():
            self._read(name, document, is_sheet)
        self._read_stale(is_sheet)
        return any(any(sheets.values()) for _document, sheets in self.known.values())


def depth_rows(keys, current, labels=None) -> list:
    """Rows of the on-screen depth list (D8): numbered, nearest first.

    *keys* are ``Object.SubName`` strings as `cycle_depth` builds them,
    *labels* maps an object name to its Label. Fewer than two candidates have
    nothing to choose between, so they give no list.
    """
    labels = labels or {}
    kept = [str(key) for key in keys or () if str(key).strip()]
    if len(kept) < 2:
        return []
    rows = []
    for number, key in enumerate(kept, 1):
        name, _, sub = key.partition(".")
        text = labels.get(name, name) + (" - " + sub if sub else "")
        rows.append({"key": key, "text": "%d  %s" % (number, text), "current": key == str(current)})
    return rows


# --------------------------------------------------------- P9: directional box

#: Left-to-right: keep only what lies entirely within the box.
BOX_WINDOW = "window"
#: Right-to-left: keep anything the box touches.
BOX_CROSSING = "crossing"


def box_mode(start_x, end_x) -> str:
    """Which semantic a drag from *start_x* to *end_x* asks for.

    The CAD convention P9 names: dragging rightwards is a window (fully
    enclosed), dragging leftwards is a crossing (anything touched). A drag with
    no horizontal travel is read as a window, matching the direction a
    right-handed rubber band is usually started in and, more importantly,
    matching the safer of the two -- a window selects a subset of what a
    crossing would.
    """
    return BOX_CROSSING if float(end_x) < float(start_x) else BOX_WINDOW


def box_rect(start, end) -> tuple:
    """The drag's two corners as `(x0, y0, x1, y1)`, normalised.

    Direction is read by `box_mode` before this throws it away; keeping the two
    concerns apart is what lets the rectangle be normalised without losing the
    only thing its orientation was carrying.
    """
    x0, y0 = float(start[0]), float(start[1])
    x1, y1 = float(end[0]), float(end[1])
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def point_inside(rect, point) -> bool:
    """Whether a viewport point falls within the box, edges included."""
    x0, y0, x1, y1 = rect
    x, y = float(point[0]), float(point[1])
    return x0 <= x <= x1 and y0 <= y <= y1


def keeps(mode, rect, points) -> bool:
    """Whether an entity projecting to *points* survives this box.

    A window keeps it only when every projected point is inside; a crossing
    keeps it as soon as one is. An entity that projects to nothing is dropped by
    both -- with no points there is no evidence it is in the box, and inventing
    a default would silently select geometry the user never dragged over.
    """
    projected = list(points or ())
    if not projected:
        return False
    if str(mode) == BOX_CROSSING:
        return any(point_inside(rect, point) for point in projected)
    return all(point_inside(rect, point) for point in projected)


def prune(mode, rect, entities) -> tuple:
    """The subset of `(key, points)` pairs the box keeps, in order.

    Separated from the Qt and Coin code so "left-to-right drops the half-covered
    face" is a claim checkable at a table, not only at a pointer.
    """
    return tuple(key for key, points in entities or () if keeps(mode, rect, points))


# ------------------------------------------- PLAN-016 wave V1: the right button

#: Navigation styles in which the right button drags (OpenSCAD pans, TinkerCAD
#: orbits, the two gesture styles pan or postpone the press to tell a tap from
#: a drag). A press swallowed here can never be given back, so FoamCAD never
#: touches the right button in them and FoamCAD's own popup stays (Q5a).
#: Measured in `Plan/artifacts/viewport-context-audit-20261021/waveV/V1/rmb-ownership.md`.
RIGHT_DRAG_STYLES = ("OpenSCAD", "TinkerCAD", "Gesture", "MayaGesture")

#: Every style that has been measured and whose plain right button only opens a menu.
RIGHT_MENU_STYLES = ("CAD", "Inventor", "Revit", "Blender", "SolidWorks", "Touchpad",
                     "OpenCascade", "SiemensNX")


def style_key(name) -> str:
    """``"Gui::CADNavigationStyle"`` -> ``"CAD"``. An empty name is FoamCAD's default, CAD."""
    text = str(name or "").split("::")[-1]
    if text.endswith("NavigationStyle"):
        text = text[: -len("NavigationStyle")]
    return text or "CAD"


#: BUG-2891: the modifier + right-button drags a navigation style turns into navigation (measured from the
#: styles' own button tables). In CAD and OpenCascade any other Ctrl/Shift right drag is swallowed, not replayed.
CHORD_NAVIGATION = {"CAD": ("Ctrl", "Shift"), "OpenCascade": ("Ctrl",)}


def chord_navigates(style, modifier) -> bool:
    """Whether *modifier* ("Ctrl" or "Shift") + right drag navigates in *style*."""
    return modifier in CHORD_NAVIGATION.get(style_key(style), ())


def chord_replays(style, modifier) -> bool:
    """Whether a *modifier* ("Ctrl" or "Shift") + right drag is given back to *style* (BUG-3122).

    CAD and OpenCascade keep FoamCAD's mapping (:data:`CHORD_NAVIGATION`); every other style gets its own
    stock Ctrl/Shift + right drag back (owner decision 2026-11-20).
    """
    key = style_key(style)
    return key not in CHORD_NAVIGATION or chord_navigates(key, modifier)


def rmb_owned(style) -> bool:
    """Whether FoamCAD's menu may own the right button in this navigation style.

    Only a style that was measured and whose plain right button never drags.
    An unknown style is not owned: wrongly swallowing a press breaks orbit or
    pan, wrongly leaving it only keeps FoamCAD's stock popup.
    """
    return style_key(style) in RIGHT_MENU_STYLES


def esc_clears_selection(idle, viewport, has_selection) -> bool:
    """BUG-2815: Esc in the 3D view clears the selection when nothing else owns it.

    *idle*: no tool armed, no options form, no task dialog, no edit mode, no handle drag, no popup or
    dialog. Only then is Esc "back to nothing selected"; otherwise the owner's Esc (one layer) applies.
    """
    return bool(idle and viewport and has_selection)


def esc_idle() -> bool:  # pragma: no cover - GUI
    """True when no tool, form, task dialog, edit mode, handle drag, popup or modal dialog owns Esc."""
    import FoamGui  # noqa: PLC0415

    _, _, QtWidgets = _qt()
    from .input_context import native_edit_active  # noqa: PLC0415
    from .toolmode import SELECT, current_state  # noqa: PLC0415

    if current_state() != SELECT or native_edit_active() or handle_owns_pointer():
        return False
    if (QtWidgets.QApplication.activePopupWidget() is not None
            or QtWidgets.QApplication.activeModalWidget() is not None):
        return False
    try:
        if FoamGui.Control.activeDialog():
            return False
    except Exception:  # noqa: BLE001 - no task panel API: nothing open
        pass
    window = FoamGui.getMainWindow()
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions") if window is not None else None
    if dock is not None and dock.isVisible():
        return False
    from .panel import open_tool_dock  # noqa: PLC0415
    return open_tool_dock() is None  # BUG-2869/2993: a tool dock (Place Component...) owns Esc: one press closes it


#: BUG-2890: the 3D views given the pick cursor while a tool waits for picks.
_PICK_CURSOR = []


def apply_pick_cursor(widget=None):  # pragma: no cover - GUI
    """Cross cursor on the 3D views while a tool is armed, the arrow back once it is not.

    Only an arrow is replaced, so the navigation style's own rotate/pan/zoom cursors stay. *widget*: the one view
    the pointer is over (on a move, after the navigation style may have put its arrow back).
    """
    QtCore, _, QtWidgets = _qt()
    from .input_context import is_model_viewport
    from .toolmode import armed

    if armed() is not None:
        views = [widget] if widget is not None else [
            w for w in QtWidgets.QApplication.allWidgets() if is_model_viewport(w)]
        for view in views:
            if view.cursor().shape() == QtCore.Qt.ArrowCursor:
                view.setCursor(QtCore.Qt.CrossCursor)
                if view not in _PICK_CURSOR:
                    _PICK_CURSOR.append(view)
        return
    while _PICK_CURSOR:
        view = _PICK_CURSOR.pop()
        try:
            if view.cursor().shape() == QtCore.Qt.CrossCursor:
                view.setCursor(QtCore.Qt.ArrowCursor)
        except RuntimeError:  # the view is gone
            pass


class RightButtonTracker:
    """The right button's hold-and-release, as a state machine with no Qt in it.

    ``press`` answers whether the filter swallows the press (``"hold"``) or
    leaves it to FoamCAD (``"pass"``). A held press is given back
    (``other_press`` -> ``"replay"``) when another button joins it, because a
    chord that starts with the right button must still reach the navigation
    style. ``release`` opens the menu only where a still click ended
    (``"menu"``); a drag that ends is swallowed with no menu (``"swallow"``).

    BUG-2891: a Ctrl or Shift right press (``chord``) is held too. Ctrl/Shift+right
    drag is a navigation gesture (CAD style: pan / rotate), so once it moves past
    the click radius ``move`` answers ``"replay"`` and the press is given back;
    a still Ctrl/Shift right click opens the menu like a plain one.
    """

    def __init__(self):
        self.held = None
        self.chord = False

    def reset(self):
        self.held = None
        self.chord = False

    def press(self, owned, enabled, has_modifiers, other_buttons, pos, chord=False) -> str:
        self.held = None
        self.chord = bool(chord)
        if not (owned and enabled) or has_modifiers or other_buttons:
            return "pass"
        self.held = (int(pos[0]), int(pos[1]))
        return "hold"

    def move(self, pos) -> str:
        """A held chord press that starts to drag is given back to navigation (``"replay"``)."""
        if self.held is None or not self.chord:
            return "pass"
        x, y = self.held
        if abs(int(pos[0]) - x) > CLICK_RADIUS_PX or abs(int(pos[1]) - y) > CLICK_RADIUS_PX:
            self.held = None
            return "replay"
        return "pass"

    def other_press(self) -> str:
        if self.held is None:
            return "pass"
        self.held = None
        return "replay"

    def release(self, pos) -> str:
        if self.held is None:
            return "pass"
        x, y = self.held
        self.held = None
        moved = abs(int(pos[0]) - x) > CLICK_RADIUS_PX or abs(int(pos[1]) - y) > CLICK_RADIUS_PX
        return "swallow" if moved else "menu"


#: Qt.LeftButton's bit (NavigationButtons holds plain integers, no Qt).
LEFT_BUTTON = 1


class NavigationButtons:
    """The mouse buttons the 3D view's navigation style believes are down (BUG-2264), with no Qt in it.

    Buttons are Qt's integer button bits. A press that reached the view is ``pressed``;
    a release that reached it is ``released``. A release can be lost on the way -- the
    busy filter of an agent request swallows it, a popup or a hidden view takes it --
    and the style then keeps the button down: CAD keeps orbiting with no button held,
    and with left+middle stuck it eats every wheel event. ``lost`` names the buttons a
    later event says are up, so the filter can hand the view the release it missed.
    ``escape`` names every button Esc must release; their real release, when it comes,
    is swallowed (``swallow_release``) so the style does not read it as a new click.
    """

    def __init__(self):
        self.down = 0
        self.ended = 0

    def pressed(self, button):
        self.down |= int(button)

    def released(self, button):
        self.down &= ~int(button)

    def press_seen(self, button):
        """Any press means the button was up, so an Esc-ended release is no longer due."""
        self.ended &= ~int(button)

    def lost(self, held) -> int:
        self.ended &= int(held)
        return self.down & ~int(held)

    def escape(self, keep=0, editing=False) -> int:
        """BUG-2241: *keep* are buttons an edit-mode drag owns. In a native edit (a sketch, a dragger) the left button
        is the edit's own drag (*editing*), and the edit handles Esc itself (the Sketcher's Esc restores the start
        geometry with no undo step). A release sent for it would reach the edit first and commit the drag."""
        return self.down & ~(int(keep) | (LEFT_BUTTON if editing else 0))

    def ended_by_escape(self, button):
        self.released(button)
        self.ended |= int(button)

    def swallow_release(self, button) -> bool:
        if self.ended & int(button):
            self.ended &= ~int(button)
            return True
        return False

    def reset(self):
        self.down = self.ended = 0


def escape_keeps(sketch_in_edit, handle_drag) -> int:
    """The buttons Esc must not release (``NavigationButtons.escape``'s *keep*). BUG-2241: a sketch edit's left drag
    is the edit's own. BUG-4419: so is a FoamCAD handle drag still running (an options form's arrow or ring): a
    release sent first finished the drag at the dragged value, and the form's Esc then saw no drag and closed the
    tool. Kept, the form's Esc cancels the drag (the value goes back, the tool stays) and the real release ends it."""
    return LEFT_BUTTON if (sketch_in_edit or handle_drag) else 0


def button_bits(mask):
    """Each set bit of *mask*, lowest first."""
    mask, bit = int(mask), 1
    while mask >= bit:
        if mask & bit:
            yield bit
        bit <<= 1


def shift_press_action(shift_only, left_only, armed, handle, hit) -> str:
    """PLAN-016 4.4 / Q2: ``"add"`` or ``"pass"`` for a left press.

    Shift alone, over an item, with no armed tool and no open handle, adds that
    item and nothing else. A press on blank canvas stays FoamCAD's (Shift+drag
    is its box select), as does every other modifier.
    """
    if not (shift_only and left_only) or armed or handle:
        return "pass"
    return "add" if hit else "pass"


def focus_click_action(modifier, ghosted):
    """PLAN-016 F5/F6: what a left press means while a face focus is active.

    *modifier* is ``""``, ``"shift"`` or ``"ctrl"`` (anything else is left to
    FoamCAD); *ghosted* says, nearest first, whether each face under the
    pointer is ghosted by the focus. Returns ``(action, index)``:

    * Shift adds the nearest face to the focus (``"add"``), ghosted or not;
    * Ctrl removes the nearest focused face from it (``"remove"``);
    * a plain click passes through ghosted faces to the first focused one
      (``"select"``), or selects nothing when every hit is ghosted (``"clear"``);
    * a plain click on a focused nearest face, or on nothing, is FoamCAD's (``"pass"``).
    """
    ghosted = [bool(g) for g in ghosted]
    if not ghosted or modifier not in ("", "shift", "ctrl"):
        return "pass", None
    if modifier == "shift":
        return "add", 0
    live = [i for i, g in enumerate(ghosted) if not g]
    if modifier == "ctrl":
        return ("remove", live[0]) if live else ("pass", None)
    if not ghosted[0]:
        return "pass", None
    return ("select", live[0]) if live else ("clear", None)


# ---------------------------------------------------------------- runtime
#
# Below the divider everything needs a live 3D view. Imports are deferred, as
# everywhere else on the Gui side, so the tables and arithmetic above stay
# importable in a headless check.

_CLICK = [(0, 0, 0, 0)]
_BOX = [None]
_FILTER = [None]


def _bit(flags):
    """A Qt button or button set as a plain int (PySide6 enums carry it in ``value``)."""
    return int(getattr(flags, "value", flags))


def _light_drag(cancel=False, taken=False):  # pragma: no cover - GUI
    """fix-Q: a scene light's handle is being dragged; with *cancel*, put the light back (nothing is committed);
    with *taken*, also a press on a light's badge that only selected it (its moves and release are the gizmo's)."""
    try:
        from .scene_fx import gizmo  # noqa: PLC0415
        if cancel:
            return gizmo.cancel_drag()
        return gizmo.pointer_taken() if taken else gizmo.dragging()
    except Exception:  # noqa: BLE001 - no scene display
        return False


def _sketch_in_edit():  # pragma: no cover - GUI
    """Whether the active document edits a sketch (False when that cannot be read)."""
    try:
        import FoamGui  # noqa: PLC0415
        document = FoamGui.activeDocument()
        edited = getattr(document.getInEdit() if document is not None else None, "Object", None)
        return str(getattr(edited, "TypeId", "")).startswith("Sketcher::")
    except Exception:  # noqa: BLE001 - an unreadable edit state keeps BUG-2264's release
        return False


def _selection_keys():  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415
    return {
        (entry.Object.Document.Name, entry.Object.Name, name)
        for entry in FoamGui.Selection.getSelectionEx()
        for name in (tuple(getattr(entry, "SubElementNames", ()) or ()) or ("",))
    }


def _selection_history():  # pragma: no cover - GUI
    try:
        from . import statusbar
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import statusbar
    return statusbar


def _qt():  # pragma: no cover - GUI
    try:
        from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover - older FoamCAD shim
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtGui, QtWidgets


def _kind_of(name):  # pragma: no cover - GUI
    try:
        from .toolmode import kind_of  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from toolmode import kind_of  # type: ignore[no-redef]  # noqa: PLC0415
    return kind_of(name)


def _armed():  # pragma: no cover - GUI
    try:
        from .toolmode import armed  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from toolmode import armed  # type: ignore[no-redef]  # noqa: PLC0415
    return armed()


def select_whole_body(document_name, object_name, point=None):  # pragma: no cover - GUI
    """P8's triple click. A selection change, not an operation.

    ``point`` is the click, kept on the whole-body entry so handles anchor
    where the user clicked rather than at the box centre (ISSUE-26).
    """
    import FoamGui  # noqa: PLC0415

    FoamGui.Selection.clearSelection()
    if point is None:
        FoamGui.Selection.addSelection(document_name, object_name)
    else:
        FoamGui.Selection.addSelection(document_name, object_name, "", point.x, point.y, point.z)
    return object_name


def select_edge_loop(entry, ring=False):  # pragma: no cover - GUI
    """D8: replace the selection with the loop (or ring) of the picked edge.

    A face selected beside the edge decides which of the edge's two faces the
    loop is taken on; with none, the first face holding the edge does.
    """
    import FoamGui  # noqa: PLC0415

    from . import selection_tools as tools  # noqa: PLC0415

    names = list(getattr(entry, "SubElementNames", ()) or ())
    edges = [n for n in names if n.startswith("Edge")]
    faces = [int(n[4:]) - 1 for n in names if n.startswith("Face")]
    if not edges:
        return None
    obj = entry.Object
    shape = obj.Shape
    seed = int(edges[0][4:]) - 1
    found = (tools.ring_of(shape, seed) if ring
             else tools.loop_of(shape, seed, faces[0] if faces else None))
    FoamGui.Selection.clearSelection()
    for number in found:
        FoamGui.Selection.addSelection(obj.Document.Name, obj.Name, "Edge%d" % number)
    return "@edge-ring" if ring else EDGE_LOOP


def _pending_gesture(clicks):  # pragma: no cover - GUI
    """The gesture the *current* selection and click count resolve to, or None."""
    import FoamGui  # noqa: PLC0415

    entries = FoamGui.Selection.getSelectionEx()
    if len(entries) != 1:
        return None
    names = list(getattr(entries[0], "SubElementNames", ()) or ())
    return gesture_for(_kind_of(names[0] if names else ""), clicks)


def apply_gesture(clicks):  # pragma: no cover - GUI
    """Run the gesture the current selection and click count resolve to.

    Reads the selection rather than the pick event: by the time this runs
    FoamCAD has already put the clicked sub-element in the selection, which is
    also what the command the gesture resolves to will read. One source of
    truth for what was clicked.
    """
    import FoamGui  # noqa: PLC0415

    entries = FoamGui.Selection.getSelectionEx()
    if len(entries) != 1:
        return None
    entry = entries[0]
    names = list(getattr(entry, "SubElementNames", ()) or ())
    gesture = gesture_for(_kind_of(names[0] if names else ""), clicks)
    if gesture is None:
        return None
    if gesture == EDGE_LOOP:
        return select_edge_loop(entry)
    if gesture == WHOLE_BODY:
        picked = list(getattr(entry, "PickedPoints", ()) or ())
        return select_whole_body(entry.Object.Document.Name, entry.Object.Name,
                                 picked[0] if picked else None)
    FoamGui.runCommand(gesture)
    return gesture


#: BUG-3742 (owner D34): a tool that owns Alt+click while it is open (Measure's Select behind) puts its
#: ``handler(view) -> bool`` here; None is P8's `cycle_depth`.
ALT_PICK = [None]


def cycle_depth(view, at=None):  # pragma: no cover - GUI
    """P8's Alt+click: step to the next entity under the pointer (``at``: the press's Coin point, else the cursor)."""
    import FoamGui  # noqa: PLC0415

    picked = list(view.getObjectsInfo(view.getCursorPos() if at is None else at) or ())
    if not picked:
        return None
    keys = ["%s.%s" % (info["Object"], info.get("SubName", "")) for info in picked]
    current = ""
    for entry in FoamGui.Selection.getSelectionEx():
        subs = list(getattr(entry, "SubElementNames", ()) or ())
        current = "%s.%s" % (entry.Object.Name, subs[0] if subs else "")
        break
    key = next_depth(keys, current)
    if key is None:
        return None
    info = picked[keys.index(key)]
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(
        info["Document"], info["Object"], info.get("SubName", "")
    )
    try:
        show_depth_list(picked, keys, key)
    except Exception as exc:  # noqa: BLE001 - the cycle itself already happened
        import FoamApp  # noqa: PLC0415
        FoamApp.Console.PrintLog("[FoamCAD] depth list: %s\n" % exc)
    return key


_DEPTH_LIST = [None]


def show_depth_list(picked, keys, current):  # pragma: no cover - GUI
    """D8 (R5-B3): the candidates under the pointer as a list beside it.

    Hovering a row pre-selects that entity so the viewport highlights it;
    clicking a row selects it. The list never takes focus, closes after a few
    seconds, and is replaced by the next Alt+click.
    """
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    QtCore, QtGui, QtWidgets = _qt()
    close_depth_list()
    labels = {}
    for info in picked:
        try:
            obj = FoamApp.getDocument(info["Document"]).getObject(info["Object"])
            labels[info["Object"]] = getattr(obj, "Label", info["Object"])
        except Exception:  # noqa: BLE001 - stale viewer candidate
            labels[info["Object"]] = info["Object"]
    rows = depth_rows(keys, current, labels)
    if not rows:
        return None
    window = FoamGui.getMainWindow()
    widget = QtWidgets.QListWidget(window)
    widget.setObjectName("FoamCADDepthList")
    widget.setWindowFlags(QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                          | QtCore.Qt.WindowStaysOnTopHint | QtCore.Qt.WindowDoesNotAcceptFocus)
    widget.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
    widget.setFocusPolicy(QtCore.Qt.NoFocus)
    widget.setMouseTracking(True)
    widget.setAccessibleName("Entities under the pointer")
    widget.setToolTip(tr("Hover to highlight, click to select; Alt+click again steps to the next"))
    for row in rows:
        item = QtWidgets.QListWidgetItem(row["text"], widget)
        item.setData(QtCore.Qt.UserRole, row["key"])
        if row["current"]:
            widget.setCurrentItem(item)

    def info_of(item):
        key = item.data(QtCore.Qt.UserRole)
        return picked[keys.index(key)]

    def hover(item):
        info = info_of(item)
        try:
            FoamGui.Selection.setPreselection(
                FoamApp.getDocument(info["Document"]).getObject(info["Object"]), info.get("SubName", ""))
        except Exception:  # noqa: BLE001 - preselection is a highlight only
            pass

    def choose(item):
        info = info_of(item)
        history = _selection_history()
        history.begin_selection_gesture()
        try:
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(info["Document"], info["Object"], info.get("SubName", ""))
        finally:
            history.end_selection_gesture()
        close_depth_list()

    widget.itemEntered.connect(hover)
    widget.itemClicked.connect(choose)
    height = widget.sizeHintForRow(0) * len(rows) + 6
    width = max(widget.sizeHintForColumn(0), 160) + 12
    widget.resize(width, height)
    where = QtGui.QCursor.pos() + QtCore.QPoint(16, 16)
    widget.move(where)
    widget.show()
    timer = QtCore.QTimer(widget)
    timer.setSingleShot(True)
    timer.timeout.connect(close_depth_list)
    timer.start(6000)
    _DEPTH_LIST[0] = widget
    return widget


def close_depth_list():  # pragma: no cover - GUI
    widget, _DEPTH_LIST[0] = _DEPTH_LIST[0], None
    if widget is not None:
        try:
            widget.close()
            widget.deleteLater()
        except RuntimeError:  # already destroyed with its window
            pass


def prune_box_selection(view, mode, rect, protected=()):  # pragma: no cover - GUI
    """P9: drop what a window drag only partly covered.

    FoamCAD's rubber band already behaves as a crossing -- it takes whatever the
    box touches -- so a right-to-left drag needs nothing done to it, and this
    runs only for a window. Projection is `getPointOnScreen`, the same call the
    view uses to place its own overlays; no shape is built and nothing is
    written to the document.
    """
    import FoamGui  # noqa: PLC0415

    if str(mode) != BOX_WINDOW:
        return None
    entities = []
    for entry in FoamGui.Selection.getSelectionEx():
        subs = list(getattr(entry, "SubElementNames", ()) or ())
        shapes = list(getattr(entry, "SubObjects", ()) or ())
        if not subs:
            subs, shapes = [""], [getattr(entry.Object, "Shape", None)]
        for name, shape in zip(subs, shapes):
            points = []
            bounds = getattr(shape, "BoundBox", None)
            if bounds is not None and getattr(bounds, "isValid", lambda: False)():
                # The eight box corners bound curved edges and faces too. A
                # vertex-only test can keep a circle whose endpoints lie in
                # the window while its arc leaves it.
                import FoamApp  # noqa: PLC0415
                for px in (bounds.XMin, bounds.XMax):
                    for py in (bounds.YMin, bounds.YMax):
                        for pz in (bounds.ZMin, bounds.ZMax):
                            try:
                                points.append(view.getPointOnScreen(FoamApp.Vector(px, py, pz)))
                            except Exception:  # noqa: BLE001 - no safe containment proof
                                points = []
                                break
            entities.append(((entry.Object.Document.Name, entry.Object.Name, name), points))
    kept = set(prune(mode, rect, entities))
    dropped = 0
    protected = set(protected)
    for key, _points in entities:
        if key not in kept and key not in protected:
            FoamGui.Selection.removeSelection(*key)
            dropped += 1
    return dropped


VIEW_ACTIONS = (("Isometric", "Std_ViewIsometric"), ("Front", "Std_ViewFront"),
                ("Top", "Std_ViewTop"), ("Right", "Std_ViewRight"),
                ("Fit all", "Std_ViewFitAll"))


def tool_menu_rows(armed, options_open, has_preview) -> tuple:
    """The rows at the top of the right-click menu while a tool is running (A4-01).

    An armed tool, or any open options form (every Surface panel, Measure, the analysis tools: forms that
    open on a preselection without arming), gets its title, Preview when it has one, Done and Cancel. The
    ordinary menu for the pick follows an open form's rows; an armed tool's rows are the whole menu.
    """
    if not (armed or options_open):
        return ()
    return ("title",) + (("preview",) if has_preview else ()) + ("done", "cancel")


def fit_command(has_selection) -> str:
    """A4-17: a middle-button double-click fits the selection, or everything when nothing is selected."""
    return "Std_ViewFitSelection" if has_selection else "Std_ViewFitAll"


def _fit_view():  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    if fit_command(bool(FoamGui.Selection.getSelection())) == "Std_ViewFitSelection":
        FoamGui.runCommand("Std_ViewFitSelection")
    else:
        FoamGui.runCommand("Std_ViewFitAll")


def display_actions(has_selection, isolated=False, assembly_isolated=False):
    """(label, command) rows for the RMB menu's display section (D-05).

    Exit rows appear only while that isolation is active, so the menu never
    offers a command that would just report "nothing to exit".
    """
    rows = []
    if has_selection:
        rows += [("Hide", "FoamCAD_HideSelection"), ("Isolate", "FoamCAD_IsolateSelection"),
                 ("Appearance…", "FoamCAD_Appearance"), ("Delete", "FoamCAD_Delete")]
    rows.append(("Show all", "FoamCAD_ShowAll"))  # not Std_ShowObjects: BUG-061, BUG-350
    if isolated:
        rows.append(("Exit isolation", "FoamCAD_ExitIsolation"))
    if assembly_isolated:
        rows.append(("Exit assembly isolation", "FoamCAD_AssemblyExitIsolation"))
    return rows


def _menu_text(name):  # pragma: no cover - GUI
    import FoamGui
    try:
        text = FoamGui.Command.get(name).getInfo().get("menuText", "") or name
    except Exception:  # noqa: BLE001 - a command of an unloaded workbench
        text = name
    return str(text).replace("&", "").rstrip("…. ")


def _ribbon_run(key):  # pragma: no cover - GUI
    from .ribbon import _run
    return _run(key)


def _info_ref(info):  # pragma: no cover - GUI
    """``(document, object, subname)`` a pick-info dict names.

    A pick inside a link or component keeps its root object and full path
    (``ParentObject`` + ``SubName``), so containment compares occurrences, not
    object names.
    """
    parent = info.get("ParentObject")
    if parent is not None:
        return parent.Document.Name, parent.Name, str(info.get("SubName", "") or "")
    return (str(info.get("Document", "")), str(info.get("Object", "")),
            str(info.get("Component", "") or ""))


def _is_sheet(document, name, sub):  # pragma: no cover - GUI
    """BUG-3807: whether the object a pick names (through its subname path) is a surface: faces, no solid."""
    import FoamApp  # noqa: PLC0415

    try:
        path = sub.rpartition(".")[0]
        obj = FoamApp.getDocument(document).getObject(name)
        if is_datum(obj.getSubObject(path + ".", 1) if path else obj):  # BUG-4501: a datum plane is no surface
            return False
        shape = obj.getSubObject(path + ".") if path else obj.Shape  # a path's leaf shape, placed
        return bool(shape.Faces) and not shape.Solids
    except Exception:  # noqa: BLE001 - not a shape: not a surface
        return False


_SHEETS = SheetIndex()
_SHEET_OBSERVER = [None]


def _shape_is_sheet(obj):  # pragma: no cover - GUI
    """BUG-4501: whether *obj*'s own shape is a surface (faces, no solid), counted without listing them."""
    if is_datum(obj):  # the origin planes of every document are not surfaces
        return False
    try:
        shape = obj.Shape
        return not shape.isNull() and shape.countElement("Face") > 0 and shape.countElement("Solid") == 0
    except Exception:  # noqa: BLE001 - no shape: not a surface
        return False


_SHEET_PRIMER = [None]
SHEET_PRIME_SLICE = 100  # objects read per idle tick (about 5 ms on the 2,000-body assembly)
SHEET_PRIME_MS = 20


def _prime_sheets():  # pragma: no cover - GUI
    """BUG-1673: one idle slice of ``SheetIndex.prime``; the timer stops once every open document is read."""
    import FoamApp  # noqa: PLC0415

    try:
        done = _SHEETS.prime(FoamApp.listDocuments(), _shape_is_sheet, SHEET_PRIME_SLICE)
    except Exception:  # noqa: BLE001 - a document closing meanwhile: the press reads what is left
        done = True
    if done and _SHEET_PRIMER[0] is not None:
        _SHEET_PRIMER[0].stop()


def _schedule_sheet_prime():  # pragma: no cover - GUI
    """BUG-1673: read the open documents' objects in idle slices, so the first plain press on a face after a
    2,000-body document opened did not read all of them (about 200 ms inside the press)."""
    if _SHEET_PRIMER[0] is None:
        QtCore = _qt()[0]
        timer = QtCore.QTimer()
        timer.setInterval(SHEET_PRIME_MS)
        timer.timeout.connect(_prime_sheets)
        _SHEET_PRIMER[0] = timer
    if not _SHEET_PRIMER[0].isActive():
        _SHEET_PRIMER[0].start()


def _install_sheet_observer():  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    if _SHEET_OBSERVER[0] is None:
        class SheetObserver:
            def slotCreatedObject(self, obj):  # noqa: N802 - FoamCAD API
                _SHEETS.changed(obj.Document.Name, obj.Name)

            slotDeletedObject = slotCreatedObject  # noqa: N815 - FoamCAD API

            def slotChangedObject(self, obj, prop):  # noqa: N802 - FoamCAD API
                if prop == "Shape":
                    _SHEETS.changed(obj.Document.Name, obj.Name)

            def slotCreatedDocument(self, _document):  # noqa: N802 - FoamCAD API
                _schedule_sheet_prime()  # BUG-1673: read it once it is no longer being restored

        _SHEET_OBSERVER[0] = SheetObserver()
        FoamApp.addDocumentObserver(_SHEET_OBSERVER[0])
        _schedule_sheet_prime()  # the documents already open


def _sheet_possible():  # pragma: no cover - GUI
    """BUG-4501: False when no open document holds a surface, so no press can tie (``SheetIndex``)."""
    import FoamApp  # noqa: PLC0415

    _install_sheet_observer()
    return _SHEETS.any_sheet(FoamApp.listDocuments(), _shape_is_sheet)


def coplanar_tie(view, at):  # pragma: no cover - GUI
    """BUG-3807: ``(surface pick (document, object, subname, point), other tied picks)`` under Coin point *at*
    when a surface's face ties a solid's face on depth there (``coplanar_choice``), else None."""
    infos = list(view.getObjectsInfo(at) or ())
    refs = [_info_ref(info) for info in infos]
    hits = [((d, o), s, tuple(float(info.get(k, 0.0)) for k in ("x", "y", "z")))
            for (d, o, s), info in zip(refs, infos)]
    index = coplanar_choice(hits, lambda i: _is_sheet(*refs[i]))
    if index is None:
        return None
    others = [ref for i, ref in enumerate(refs) if i != index]
    return refs[index] + (hits[index][2],), others


def _settle_coplanar(tie):  # pragma: no cover - GUI
    """BUG-3807: after a plain click's native pick, give a tied surface the click the solid's face took."""
    import FoamGui  # noqa: PLC0415

    (document, name, sub, point), others = tie
    selected = [(e.DocumentName, e.ObjectName, s) for e in FoamGui.Selection.getSelectionEx("", 0)
                for s in (tuple(e.SubElementNames) or ("",))]
    if len(selected) != 1 or selected[0] not in others:
        return
    history = _selection_history()
    history.begin_selection_gesture()
    try:
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(document, name, sub, *point)
    finally:
        history.end_selection_gesture()


def _pick_of(info):  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    from .viewport_menu import Pick  # noqa: PLC0415

    document, name, sub = _info_ref(info)
    typeid = label = ""
    try:
        obj = FoamApp.getDocument(document).getObject(name)
        typeid, label = str(obj.TypeId), str(obj.Label)
    except Exception:  # noqa: BLE001 - a stale pick still names its object
        pass
    return Pick(document, name, sub, typeid, label)


def _preselected():  # pragma: no cover - GUI
    """The pre-selected (highlighted) element as a pick, or None (BUG-3260)."""
    import FoamGui  # noqa: PLC0415

    from .viewport_menu import Pick  # noqa: PLC0415

    try:
        pre = FoamGui.Selection.getPreselection()
        name = getattr(pre, "ObjectName", "")
        if not name:
            return None
        subs = list(getattr(pre, "SubElementNames", ()) or ())
        obj = pre.Object
        return Pick(pre.DocumentName, name, subs[0] if subs else "", str(obj.TypeId), str(obj.Label))
    except Exception:  # noqa: BLE001 - nothing pre-selected, or it went away
        return None


def _pick_under(view, widget, pos):  # pragma: no cover - GUI
    """``(hit info or None, candidates)`` under a widget point, or under the cursor."""
    try:
        if widget is not None and pos is not None:
            cx, cy = _selection_history()._to_coin(view, widget, pos[0], pos[1])
            point = (int(cx), int(cy))
        else:
            point = view.getCursorPos()
        return view.getObjectInfo(point, 4.0) or None, list(view.getObjectsInfo(point) or ())
    except Exception:  # noqa: BLE001 - viewer may not expose picks
        return None, []


def _set_selection(picks, point=None):  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    history = _selection_history()
    history.begin_selection_gesture()
    try:
        FoamGui.Selection.clearSelection()
        for pick in picks:
            if point is not None and len(picks) == 1:
                FoamGui.Selection.addSelection(pick.document, pick.object, pick.subname,
                                                  point[0], point[1], point[2])
            else:
                FoamGui.Selection.addSelection(pick.document, pick.object, pick.subname)
    finally:
        history.end_selection_gesture()


def show_viewport_context_menu(global_pos, widget=None, widget_pos=None):  # pragma: no cover - GUI
    """The right-click menu for what is under the pointer (PLAN-016 3.1).

    The pick is taken where the button was released (*widget_pos* in the
    canvas *widget*); the target rule and the rows come from `viewport_menu`.
    Called without a point (a script, a keyboard menu key) it picks under the
    cursor.
    """
    import FoamApp
    import FoamGui
    QtCore, _, QtWidgets = _qt()
    from .input_context import set_viewport_context_actions, show_pointer_help
    from .toolmode import _picks, armed, complete, disarm, ready

    window = FoamGui.getMainWindow()
    menu = QtWidgets.QMenu(window)
    menu.setObjectName("FoamCADViewportMenu")  # BUG-2879: the evidence measures it by name
    mode = armed()
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    options_open = bool(dock is not None and dock.isVisible() and callable(getattr(dock, "_foamcad_apply", None)))
    preview = getattr(dock, "_foamcad_preview", None) if dock is not None else None
    if mode is None and options_open:
        # A4-01: an open form (not armed) gets Done and Cancel too, above the menu for the pick.
        for row in tool_menu_rows(False, True, callable(preview)):
            if row == "title":
                prefix = tr("Options — {title}").format(title="")  # BUG-2459: the dock title as shown
                menu.addAction(dock.windowTitle().replace(prefix, "", 1)).setEnabled(False)
            elif row == "preview":
                menu.addAction(tr("Preview"), preview)
            elif row == "done":
                menu.addAction(tr("Done"), lambda d=dock: d._foamcad_apply())
            elif row == "cancel":
                menu.addAction(tr("Cancel"), lambda d=dock: d._foamcad_close())
        menu.addSeparator()
    if mode is not None:
        entries = tuple(FoamGui.Selection.getSelectionEx())
        title = menu.addAction(tr("{tool_id} — {count} selected").format(tool_id=mode.tool_id,
                                                                         count=str(len(entries))))
        title.setEnabled(False)
        if callable(preview):
            menu.addAction(tr("Preview"), preview)
        done = menu.addAction(tr("Done"), complete)
        done.setEnabled(ready(mode, _picks()))
        menu.addAction(tr("Cancel"), lambda: disarm("RMB Cancel"))
    else:
        from .viewport_menu import (Row, context_target, menu_model, picks_from_entries,
                                    populate_menu, runtime_state, scope_of, unique_candidates)
        view = FoamGui.activeDocument().activeView() if FoamGui.activeDocument() else None
        info, candidates = _pick_under(view, widget, widget_pos) if view is not None else (None, [])
        hit = _pick_of(info) if info else None
        current = picks_from_entries(FoamGui.Selection.getSelectionEx("", 0))
        selection, scope, prompt = context_target(
            current, hit, _selection_history().selection_filter(), armed=False,
            candidates=[_pick_of(item) for item in candidates], preselected=_preselected())  # BUG-3260
        key = lambda picks: tuple((p.document, p.object, p.subname) for p in picks)  # noqa: E731
        if key(selection) != key(current):
            _set_selection(selection, (info["x"], info["y"], info["z"]) if info else None)
            selection = picks_from_entries(FoamGui.Selection.getSelectionEx("", 0))
        scope = scope_of(selection) if selection else "Empty"
        if prompt:
            if _selection_history()._BODY[0] is not None:
                _selection_history().notify(prompt)
            else:  # no FoamCAD status bar built (plain FoamCAD shell): say it in the native one
                window.statusBar().showMessage(prompt, 6000)
        state = runtime_state(selection, len(candidates))

        def through(target, row):
            if row.key != "@select_through":
                return False
            submenu = target.addMenu(tr(row.label))
            for pick in unique_candidates([_pick_of(item) for item in candidates]):  # BUG-2880: each once
                submenu.addAction(("%s %s" % (pick.label or pick.object, pick.subname)).strip(),
                                  lambda _c=False, p=pick: _set_selection((p,)))
            return True

        rows = menu_model(selection, scope, state)
        if options_open:  # BUG-2879: a form's rows first; the menu for the pick is one submenu, not 50 more rows
            rows = [Row("Selection", "submenu", children=tuple(r for r in rows if r.key != "title"))]
        populate_menu(menu, rows, on_special=through)
    menu.addSeparator()
    menu.addAction(tr("Pointer help…"), lambda: show_pointer_help(window))
    from .viewport_menu import STANDARD_MENU_ROW, cap_height
    standard = menu.addAction(tr(STANDARD_MENU_ROW))  # BUG-2881
    standard.setToolTip(tr("Give the 3D view's right-click back to the standard view menu; that menu "
                           "has an entry to come back to this one"))
    standard.triggered.connect(lambda _checked=False: set_viewport_context_actions(False))
    cap_height(menu)  # BUG-2879: never taller than 768 px
    run = getattr(menu, "exec", None) or menu.exec_
    run(global_pos)
    menu.deleteLater()


def handle_owns_pointer():
    """An open native dragger owns clicks even when no modal tool is armed."""
    try:
        from .options_host import _find
        dock = _find()
        handle = getattr(dock, '_foamcad_handle', None)
        return handle is not None and not getattr(handle, 'closed', True)
    except (ImportError, AttributeError, RuntimeError):
        return False


def handle_drag_running():
    """BUG-4419: the open form's handle is being dragged and its drag was not cancelled yet."""
    try:
        from .options_host import _find
        handle = getattr(_find(), '_foamcad_handle', None)
        return bool(handle is not None and not getattr(handle, 'closed', True) and getattr(handle, 'moving', False)
                    and not getattr(handle, 'drag_cancelled', False))
    except (ImportError, AttributeError, RuntimeError):
        return False


def _note_ribbon_click(widget):  # pragma: no cover - GUI
    """Record a ribbon button or split-menu variant as the last tool."""
    action = getattr(widget, "activeAction", None)
    source = action() if callable(action) else widget
    name = getattr(source, "_foamcad_action_name", "")
    if name:
        from .toolmode import note_tool
        note_tool(name)


def _navigation_style_of(view):  # pragma: no cover - GUI
    """The live navigation style's class name, falling back to the preference."""
    try:
        return str(view.getNavigationType())
    except Exception:  # noqa: BLE001 - no view yet
        import FoamApp  # noqa: PLC0415

        return FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetString(
            "NavigationStyle", "Gui::CADNavigationStyle")


#: BUG-2893: what `install_gestures` did about built-in shortcut clashes (moved pairs, or why it could not).
_RESOLVED = [None]


def _resolve_shortcuts():  # pragma: no cover - GUI
    """BUG-2893: F11 is Fullscreen only; the macro debugger's Step Into moves to a free key."""
    try:
        from .shortcuts import resolve_builtin_conflicts
        moved = resolve_builtin_conflicts()
    except Exception as exc:  # noqa: BLE001 - a missing command leaves the stock keys
        moved = "failed: %r" % (exc,)
    _RESOLVED[0] = moved


def install_gestures():  # pragma: no cover - GUI
    """Put the gesture layer on the application, once.

    An application filter rather than a viewport one for the same reason the
    Enter/Esc filter is: the 3D view is recreated per document window, and a
    filter installed on one viewport silently stops working the moment the user
    opens a second document.
    """
    import FoamGui  # noqa: PLC0415

    if _FILTER[0] is not None:
        return _FILTER[0]
    QtCore, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    from .input_context import install_text_input_guard
    install_text_input_guard(window)
    _resolve_shortcuts()
    try:  # BUG-1673: the press's surface index is read in idle slices, not in the first press
        _install_sheet_observer()
    except Exception:  # noqa: BLE001 - no App notifications: the press reads the documents itself
        pass

    def active_view():
        try:
            return FoamGui.ActiveDocument.ActiveView
        except Exception:  # noqa: BLE001 - no document, no gestures
            return None

    class GestureFilter(QtCore.QObject):
        canvas = None
        alt_cycle = False
        swallow_left_release = False
        replaying = False
        right_press = None
        coplanar = None  # BUG-3807: (x, y, coplanar_tie) of a plain press where a surface ties a solid's face

        def __init__(self, parent=None):
            super().__init__(parent)
            self.right = RightButtonTracker()
            self.nav = NavigationButtons()
            self.nav_canvas = None
            self.nav_pos = None
            self.delivered = 0
            self.fit_on_release = False  # A4-17: a middle double-click fits once its release is through
            self.replays = 0  # held right presses given back to navigation (read by the evidence checks)

        _KINDS = (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick,
                  QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.MouseMove, QtCore.QEvent.Leave,
                  QtCore.QEvent.Wheel, QtCore.QEvent.KeyPress, QtCore.QEvent.ShortcutOverride)
        _PRESSES = (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick)

        def eventFilter(self, watched, event, kind=None):  # noqa: N802 - Qt API
            # BUG-1483: this runs for every event the application delivers; only pointer events,
            # Leave and keys mean anything below, so everything else leaves before any other work.
            kind = event.type() if kind is None else kind  # BUG-2662: the dispatcher passes the type it read
            if kind not in self._KINDS:
                return False
            if self.replaying:
                if kind == QtCore.QEvent.MouseButtonRelease and watched is self.nav_canvas:
                    self.delivered |= _bit(event.button())
                return False
            if kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.ShortcutOverride):
                # BUG-2264: Esc ends any navigation drag, wherever the focus is.
                if event.key() == QtCore.Qt.Key_Escape and not event.isAutoRepeat():
                    # fix-Q: a light handle drag owns Esc wherever the focus is; a release sent for its button
                    # (below) would commit it
                    if kind == QtCore.QEvent.ShortcutOverride and _light_drag():
                        event.accept()
                        return True
                    if kind == QtCore.QEvent.KeyPress and _light_drag(cancel=True):
                        return True
                    self._end_drag()
                    return self._escape_clears(watched, event, kind)
                return False
            from .input_context import is_model_viewport

            viewport = is_model_viewport(watched)
            button = 0
            if viewport and kind != QtCore.QEvent.Leave:
                if kind != QtCore.QEvent.Wheel:
                    button = _bit(event.button())
                if kind != QtCore.QEvent.MouseButtonRelease:
                    self._reconcile(watched, event)
                if kind in self._PRESSES:
                    self.nav.press_seen(button)
                elif kind == QtCore.QEvent.MouseButtonRelease and self.nav.swallow_release(button):
                    return True  # Esc already released it for the user
            if kind == QtCore.QEvent.Wheel:
                return False
            swallowed = self._filter(watched, event)
            if viewport and not swallowed:
                if kind in self._PRESSES:
                    self.nav.pressed(button)
                    self.nav_canvas = watched
                elif kind == QtCore.QEvent.MouseButtonRelease:
                    self.nav.released(button)
            return swallowed

        def _escape_clears(self, watched, event, kind):
            """BUG-2815: Esc in the view with nothing else to cancel clears the selection (one undo-free step)."""
            if event.modifiers() & ~QtCore.Qt.KeypadModifier:
                return False
            from .input_context import is_model_viewport  # noqa: PLC0415
            if not is_model_viewport(watched):  # key events reach the viewport only when it has the keys
                return False
            try:
                has_selection = bool(FoamGui.Selection.getSelectionEx("", 0))
                clear = esc_clears_selection(esc_idle(), True, has_selection)
            except Exception:  # noqa: BLE001 - no document
                return False
            if not clear:
                return False
            if kind == QtCore.QEvent.ShortcutOverride:
                event.accept()  # claim Esc before any shortcut; the KeyPress follows
                return True
            FoamGui.Selection.clearSelection()
            return True

        def _reconcile(self, watched, event):
            """BUG-2264: give the view each release it missed, as soon as an event shows the button up."""
            if watched is self.nav_canvas:
                self.nav_pos = event.position() if hasattr(event, "position") else QtCore.QPointF(event.pos())
            for bit in button_bits(self.nav.lost(_bit(event.buttons()))):
                if self._send_release(bit):
                    self.nav.released(bit)

        def _end_drag(self):
            # BUG-2241: a left drag in sketch edit (or any native edit) is the edit's own, and its Esc reverts it
            # with no undo step; a release sent here first committed the drag before the key arrived.
            from .input_context import native_edit_active  # noqa: PLC0415
            try:
                editing = native_edit_active()
            except Exception:  # noqa: BLE001 - no GUI document
                editing = False
            keep = escape_keeps(_sketch_in_edit(), handle_drag_running())
            for bit in button_bits(self.nav.escape(keep, editing)):
                if self._send_release(bit):
                    self.nav.ended_by_escape(bit)

        def _send_release(self, bit):
            """Send a release of *bit* to the view that saw its press; True once it got there."""
            _, QtGui, _ = _qt()
            canvas = self.nav_canvas
            try:
                local = self.nav_pos if self.nav_pos is not None else QtCore.QPointF(canvas.rect().center())
                glob = QtCore.QPointF(canvas.mapToGlobal(local.toPoint()))
            except (AttributeError, RuntimeError):  # the view is gone, and its style with it
                self.nav.reset()
                self.nav_canvas = None
                return False
            release = QtGui.QMouseEvent(
                QtCore.QEvent.MouseButtonRelease, local, glob, QtCore.Qt.MouseButton(bit),
                QtCore.Qt.MouseButton(self.nav.down & ~bit),
                QtWidgets.QApplication.keyboardModifiers())
            self.delivered = 0
            self.replaying = True
            try:
                QtWidgets.QApplication.sendEvent(canvas, release)
            finally:
                self.replaying = False
            # A busy agent request swallows it; it is sent again on the next event.
            return bool(self.delivered & bit)

        def _filter(self, watched, event):
            if event.type() == QtCore.QEvent.MouseButtonRelease:
                _note_ribbon_click(watched)  # D-05 "Repeat <last tool>"
            from .input_context import (is_model_viewport, native_edit_active,
                                        viewport_context_actions_enabled)

            if not is_model_viewport(watched) or native_edit_active():
                return False
            kind = event.type()
            # Coin must receive the events, but repeated handle grabs must not
            # become double/triple-click face expansion or blank-box selection.
            # Commands opened with an existing selection need not arm toolmode.
            if (kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick,
                         QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.MouseMove)
                    and (handle_owns_pointer()  # fix-Q: or a light gizmo took the press (its moves, its release)
                         or (kind in (QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonRelease)
                             and _light_drag(taken=True)))
                    and (kind == QtCore.QEvent.MouseMove or event.button() == QtCore.Qt.LeftButton)):
                if _BOX[0] is not None:
                    _selection_history().end_selection_gesture()
                _BOX[0] = None
                _CLICK[0] = (0, 0, 0, 0)
                self.canvas = None
                return False
            if kind == QtCore.QEvent.MouseMove and not event.buttons():
                apply_pick_cursor(watched)  # BUG-2890
            if kind == QtCore.QEvent.MouseMove and self.right.move(self._position(event)) == "replay":
                self._replay_right(watched)  # BUG-2891: a Ctrl/Shift+right drag is navigation after all
            if kind == QtCore.QEvent.Leave:
                self.canvas = None
                self.right.reset()
                if _BOX[0] is not None:
                    _selection_history().end_selection_gesture()
                _BOX[0] = None
                _CLICK[0] = (0, 0, 0, 0)
                return False
            if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick,
                        QtCore.QEvent.MouseButtonRelease):
                button = event.button()
                if button == QtCore.Qt.RightButton:
                    return self._right(kind, event, watched, viewport_context_actions_enabled())
                if (kind != QtCore.QEvent.MouseButtonRelease
                        and self.right.other_press() == "replay"):
                    # A chord that began with the right button: FoamCAD's style
                    # must see that press first, in the order it was made.
                    self._replay_right(watched)
                if button == QtCore.Qt.MiddleButton:
                    # A4-17: the view keeps both clicks (its single-click re-centre); the fit runs after
                    # the second release so the re-centre cannot land on top of it.
                    if kind == QtCore.QEvent.MouseButtonDblClick:
                        self.fit_on_release = True
                    elif kind == QtCore.QEvent.MouseButtonRelease and self.fit_on_release:
                        self.fit_on_release = False
                        QtCore.QTimer.singleShot(0, _fit_view)
                    return False
                if button != QtCore.Qt.LeftButton:
                    return False
                if kind == QtCore.QEvent.MouseButtonRelease and self.swallow_left_release:
                    self.swallow_left_release = False
                    return True  # the press was ours (Shift+click), so is its release
                if (kind != QtCore.QEvent.MouseButtonRelease
                        and (self._focus_press(event, watched) or self._shift_add(event, watched))):
                    return True
            if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
                self.canvas = watched
                return self._press(event)
            elif kind == QtCore.QEvent.MouseButtonRelease and watched is self.canvas:
                if self.alt_cycle:
                    self.alt_cycle = False
                    return True  # Native release must not overwrite cycled pick.
                self._release(event)
            return False

        def _right(self, kind, event, watched, enabled):
            """PLAN-016 3.1 / Q5a: swallow the right button only where it has no drag meaning."""
            point = self._position(event)
            if kind != QtCore.QEvent.MouseButtonRelease:
                held = QtCore.Qt.LeftButton | QtCore.Qt.MiddleButton
                modifiers = event.modifiers() & ~QtCore.Qt.KeypadModifier
                # BUG-2891: Ctrl or Shift alone is held too: a still click is the menu; a drag is given back to
                # the style, except a chord CAD/OpenCascade do not navigate with, which is swallowed (BUG-3122)
                chord = modifiers in (QtCore.Qt.ControlModifier, QtCore.Qt.ShiftModifier)
                style = _navigation_style_of(active_view())
                word = "Ctrl" if modifiers == QtCore.Qt.ControlModifier else "Shift"
                action = self.right.press(
                    rmb_owned(style), enabled, bool(modifiers) and not chord, bool(event.buttons() & held), point,
                    chord=chord and chord_replays(style, word))
                if action == "hold":
                    local = event.position() if hasattr(event, "position") else QtCore.QPointF(event.pos())
                    glob = (event.globalPosition() if hasattr(event, "globalPosition")
                            else QtCore.QPointF(event.globalPos()))
                    self.right_press = (local, glob, event.modifiers())
                    return True
                return False
            action = self.right.release(point)
            if action == "menu":
                glob = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                QtCore.QTimer.singleShot(
                    0, lambda g=glob, w=watched, p=point: show_viewport_context_menu(g, w, p))
                return True
            return action == "swallow"

        def _replay_right(self, watched):
            _, QtGui, _ = _qt()
            local, glob, modifiers = self.right_press
            self.replays += 1
            replay = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, local, glob,
                                       QtCore.Qt.RightButton, QtCore.Qt.RightButton, modifiers)
            self.replaying = True
            try:
                QtWidgets.QApplication.sendEvent(watched, replay)
            finally:
                self.replaying = False
            self.nav.pressed(_bit(QtCore.Qt.RightButton))
            self.nav_canvas = watched

        def _focus_press(self, event, watched):
            """F5/F6: Shift/Ctrl edit the focus, plain clicks pass through ghosted faces."""
            from . import face_focus  # noqa: PLC0415

            if not face_focus.active() or _armed() is not None or handle_owns_pointer():
                return False
            if event.buttons() != QtCore.Qt.LeftButton:
                return False
            mods = event.modifiers()
            modifier = ("shift" if mods == QtCore.Qt.ShiftModifier else
                        "ctrl" if mods == QtCore.Qt.ControlModifier else
                        "" if not mods else "other")
            view = active_view()
            if view is None:
                return False
            x, y = self._position(event)
            try:
                cx, cy = _selection_history()._to_coin(view, watched, x, y)
                infos = [i for i in (view.getObjectsInfo((int(cx), int(cy))) or ())
                         if "Face" in str(_info_ref(i)[2])]
            except Exception:  # noqa: BLE001 - unknown native pick API
                return False
            refs = [_info_ref(i) for i in infos]
            action, index = focus_click_action(
                modifier, [face_focus.is_ghosted(d, o, sb) for d, o, sb in refs])
            if action == "pass":
                return False
            if action == "add":
                face_focus.add(*refs[0])
            elif action == "remove":
                face_focus.remove(*refs[index])
            else:
                import FoamGui  # noqa: PLC0415

                history = _selection_history()
                history.begin_selection_gesture()
                try:
                    FoamGui.Selection.clearSelection()
                    if action == "select":
                        d, o, sb = refs[index]
                        info = infos[index]
                        FoamGui.Selection.addSelection(d, o, sb, info["x"], info["y"], info["z"])
                finally:
                    history.end_selection_gesture()
            self.swallow_left_release = True
            return True

        def _shift_add(self, event, watched):
            """PLAN-016 4.4 / Q2: Shift+left press over an item adds it, never removes."""
            if not (event.modifiers() == QtCore.Qt.ShiftModifier):
                return False
            view = active_view()
            if view is None:
                return False
            x, y = self._position(event)
            try:
                cx, cy = _selection_history()._to_coin(view, watched, x, y)
                info = view.getObjectInfo((int(cx), int(cy)), 4.0)
            except Exception:  # noqa: BLE001 - unknown native pick API: leave the click to FoamCAD
                return False
            if shift_press_action(True, event.buttons() == QtCore.Qt.LeftButton,
                                  _armed() is not None, handle_owns_pointer(), bool(info)) != "add":
                return False
            document, name, sub = _info_ref(info)
            import FoamGui  # noqa: PLC0415

            history = _selection_history()
            history.begin_selection_gesture()
            try:
                FoamGui.Selection.addSelection(document, name, sub, info["x"], info["y"], info["z"])
            finally:
                history.end_selection_gesture()
            self.swallow_left_release = True
            return True

        def _position(self, event):
            point = event.position() if hasattr(event, "position") else event.pos()
            return int(point.x()), int(point.y())

        def _press(self, event):
            x, y = self._position(event)
            interval = QtWidgets.QApplication.doubleClickInterval()
            _CLICK[0] = advance_click(
                _CLICK[0], x, y, event.timestamp(), interval or CLICK_INTERVAL_MS
            )
            clicks = _CLICK[0][0]
            if (clicks >= 2 and not event.modifiers() and _armed() is None
                    and _pending_gesture(clicks) is not None):
                # BUG-1237: the native second press promotes the face/edge to the
                # whole body before the gesture reads the selection. The gesture
                # is defined for what is selected now, so FoamCAD never sees this
                # press (nor its release).
                self.swallow_left_release = True
                QtCore.QTimer.singleShot(0, lambda: apply_gesture(clicks))
                return True
            if event.modifiers() & QtCore.Qt.AltModifier:
                view = active_view()
                if view is not None:
                    # BUG-4134: the press's own point, not the cursor when the press is read: a press queued
                    # behind the last step's redraw found the pointer elsewhere, picked nothing and fell through
                    # to the native click, which dropped the face behind (every second Alt+click, ~1 s apart)
                    try:
                        at = tuple(int(v) for v in _selection_history()._to_coin(view, self.canvas, x, y))
                    except Exception:  # noqa: BLE001 - unknown view API: the cursor as before
                        at = None
                    _selection_history().begin_selection_gesture()
                    try:
                        override = ALT_PICK[0]
                        self.alt_cycle = (bool(override(view, at)) if override is not None
                                          else cycle_depth(view, at) is not None)
                    finally:
                        _selection_history().end_selection_gesture()
                    if self.alt_cycle:
                        return True
            view = active_view()
            self.coplanar = None
            if view is not None and _armed() is None:
                try:
                    # getObjectInfo reads Coin pixels (y-up, device pixels).
                    cx, cy = _selection_history()._to_coin(view, self.canvas, x, y)
                    # BUG-1673: the viewer's own pick radius, so the native release reuses this pick
                    hit = view.getObjectInfo((int(cx), int(cy)))
                    if (hit and not event.modifiers()  # BUG-3807: a surface tied with a solid's face
                            and "Face" in str(_info_ref(hit)[2]).rpartition(".")[2]
                            and _sheet_possible()):  # BUG-4501: no surface open, no tie, no pick-all
                        tie = coplanar_tie(view, (int(cx), int(cy)))
                        self.coplanar = (x, y, tie) if tie is not None else None
                except Exception:  # noqa: BLE001 - unknown native pick API
                    hit = True  # Do not prune without proof of a blank start.
                if not hit:
                    _selection_history().begin_selection_gesture()
                    _BOX[0] = ((x, y), _selection_keys())
                    return False
            _BOX[0] = None
            return False

        def _release(self, event):
            x, y = self._position(event)
            box, _BOX[0] = _BOX[0], None
            coplanar, self.coplanar = self.coplanar, None
            # An armed tool owns its clicks (P1); a gesture that expanded the
            # selection underneath it would fire the tool on faces the user did
            # not pick.
            if _armed() is not None:
                return
            if coplanar is not None and abs(x - coplanar[0]) + abs(y - coplanar[1]) <= CLICK_RADIUS_PX:
                QtCore.QTimer.singleShot(0, lambda tie=coplanar[2]: _settle_coplanar(tie))  # BUG-3807
            if box is not None:
                start, protected = box
                view = active_view()
                canvas = self.canvas
                def finish_box():
                    try:
                        if (view is not None and
                                abs(x - start[0]) + abs(y - start[1]) > CLICK_RADIUS_PX):
                            # getPointOnScreen projects to Coin pixels, so
                            # the window must be in Coin pixels too.
                            to_coin = _selection_history()._to_coin
                            prune_box_selection(
                                view, box_mode(start[0], x),
                                box_rect(to_coin(view, canvas, *start),
                                         to_coin(view, canvas, x, y)), protected,
                            )
                    finally:
                        _selection_history().end_selection_gesture()
                QtCore.QTimer.singleShot(0, finish_box)
                if abs(x - start[0]) + abs(y - start[1]) > CLICK_RADIUS_PX:
                    return

    from . import event_dispatch  # noqa: PLC0415

    gesture_filter = GestureFilter(window)
    event_dispatch.install(QtWidgets.QApplication.instance(), gesture_filter, GestureFilter._KINDS)  # BUG-2662
    _FILTER[0] = gesture_filter
    return gesture_filter


__all__ = [
    "BOX_CROSSING", "BOX_WINDOW", "CLICK_INTERVAL_MS", "CLICK_RADIUS_PX",
    "EDGE_LOOP", "GESTURES", "UNWIRED", "WHOLE_BODY", "advance_click", "apply_gesture",
    "box_mode", "box_rect", "chord_navigates", "cycle_depth", "depth_rows", "gesture_for", "install_gestures",
    "keeps", "next_depth", "point_inside", "prune", "prune_box_selection",
    "select_whole_body", "RIGHT_DRAG_STYLES", "RIGHT_MENU_STYLES", "RightButtonTracker",
    "focus_click_action", "chord_replays", "rmb_owned", "shift_press_action", "style_key",
    "NavigationButtons", "button_bits", "fit_command", "tool_menu_rows",
]
