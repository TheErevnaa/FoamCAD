# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-40: pole editing in the canvas, for splines and B-spline patches.

A session draws the control polygon over the view and owns the mouse near a
pole: click picks it (Shift adds or removes), drag moves the picked poles in
the view plane, along X, Y or Z, or along each pole's surface normal. Typed
deltas in the options panel move the picked poles too; picking other poles
keeps what was typed and starts again from zero. Locks grey out the rows
they fix; with a symmetry plane, a partner follows its pole.

Nothing is edited until Done: the panel's preview runs the op on every
change, and Done sends every move of the session as one ``moves`` list, so
the whole session is one facade call and one undo step. Esc or Cancel drops
it. The handler behind the Facade (CAD.SURFACE.EDIT / CAD.CURVE.EDIT) checks
the locks and the symmetry again; the session only shows them.

The helpers above ``PoleSession`` are pure, for the unit tests.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Mapping
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

#: How a drag moves the picked poles.
MODES = ("View plane", "X", "Y", "Z", "Normal")
_AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
#: A press within this many pixels of a pole picks it.
PICK_RADIUS_PX = 10.0
#: Moves shorter than this (mm) are dropped from the op.
ZERO_MM = 1e-9


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def nearest(screen, at, radius=PICK_RADIUS_PX):
    """The key of the pole nearest pixel *at* within *radius*, else None."""
    best = None
    for key, (x, y) in screen.items():
        gap = math.hypot(x - at[0], y - at[1])
        if gap <= radius and (best is None or gap < best[0]):
            best = (gap, key)
    return best[1] if best else None


def constrain(delta, mode, normal=None):
    """The part of a view-plane *delta* that *mode* keeps."""
    if mode == "View plane":
        return tuple(delta)
    axis = normal if mode == "Normal" else _AXES[mode]
    k = _dot(delta, axis) / _dot(axis, axis)
    return tuple(k * a for a in axis)


def parse_poles(text, surface):
    """'3,2; 2,2' -> [(3, 2), (2, 2)] for a patch; '2, 3' -> [(2,), (3,)] for a curve."""
    text = str(text).strip()
    if not text:
        return []
    chunks = text.split(";") if surface else text.split(",")
    keys = []
    for chunk in (c for c in chunks if c.strip()):
        try:
            key = tuple(int(p) for p in chunk.split(","))
        except ValueError:
            raise ValueError(tr(
                    "Poles: {value}").format(value=tr("i,j pairs separated by ';', e.g. 2,3; 3,3") if surface
                                          else tr("pole numbers separated by commas, e.g. 2, 3"))) from None
        if len(key) != (2 if surface else 1) or min(key) < 1:
            raise ValueError(tr("Poles: {chunk!r} is not a 1-based {value}").format(
                                 chunk=chunk.strip(), value=tr("i,j pair") if surface else tr("pole number")))
        if key not in keys:
            keys.append(key)
    return keys


def format_poles(keys):
    return "; ".join(",".join(str(i) for i in key) for key in keys) if keys and len(keys[0]) == 2 \
        else ", ".join(str(key[0]) for key in keys)


def drop_partners(keys, partners):
    """Keys without the mirror partner of an earlier one (the handler mirrors it)."""
    kept = []
    for key in keys:
        if partners.get(key) in kept and partners.get(key) != key:
            continue
        kept.append(key)
    return kept


def merged(totals, keys, deltas):
    """*totals* with *deltas* ({key: vector}, or one vector for every key) added."""
    out = dict(totals)
    for key in keys:
        d = deltas[key] if isinstance(deltas, dict) else deltas
        out[key] = _add(out.get(key, (0.0, 0.0, 0.0)), d)
    return out


def groups(totals):
    """[{"poles": [...], "delta": [x, y, z]}] for the op; poles with one delta share a group."""
    by_delta = {}
    for key in sorted(totals):
        delta = totals[key]
        if math.sqrt(_dot(delta, delta)) <= ZERO_MM:
            continue
        rounded = tuple(round(c, 9) for c in delta)
        by_delta.setdefault(rounded, []).append(list(key) if len(key) == 2 else key[0])
    return [{"poles": poles, "delta": list(delta)} for delta, poles in by_delta.items()]


# --------------------------------------------------------------------- GUI


def _qt():  # pragma: no cover - GUI
    from PySide import QtCore  # noqa: PLC0415

    return QtCore


@functools.cache  # one class per session: PySide never unregisters a deleted Qt subclass (BUG-204)
def _filter_class():  # pragma: no cover - GUI
    QtCore = _qt()

    class MouseFilter(QtCore.QObject):
        def __init__(self, session):
            super().__init__()
            self.session = session

        def eventFilter(self, watched, event):
            kind = event.type()
            session = self.session
            if kind not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseMove,
                            QtCore.QEvent.MouseButtonRelease):
                return False
            if kind != QtCore.QEvent.MouseMove and event.button() != QtCore.Qt.LeftButton:
                return False
            ratio = watched.devicePixelRatioF()
            at = event.position()
            # Qt: logical pixels from the top left; Coin: device pixels from the bottom left
            pixel = (at.x() * ratio, (watched.height() - at.y()) * ratio - 1.0)
            try:
                if kind == QtCore.QEvent.MouseButtonPress:
                    return session.press(pixel, bool(event.modifiers() & QtCore.Qt.ShiftModifier))
                if kind == QtCore.QEvent.MouseMove:
                    return session.move(pixel)
                return session.release()
            except Exception as exc:  # noqa: BLE001 - never break the view's mouse
                session.status(f"pole editor: {kernel_words(exc)}")
                return False

    return MouseFilter


def _MouseFilter(session):  # pragma: no cover - GUI
    return _filter_class()(session)


class PoleSession:  # pragma: no cover - GUI
    """The control polygon of one spline or patch in the active view, while a panel is open.

    *base* maps a pole key ((i,) or (i, j), 1-based) to its position before
    the session; *normals* gives a patch's unit normal at each pole.
    *on_change* is called after each drag or pick, so the panel previews.
    """

    def __init__(self, view, base, normals=None, on_change=None, status=None):
        from pivy import coin  # noqa: PLC0415

        self.coin = coin
        self.view = view
        self.base = dict(base)
        self.normals = {} if normals is None else normals  # BUG-2578: a PoleNormals stays lazy
        self.surface = len(next(iter(self.base))) == 2
        self.shape = (max(k[0] for k in self.base), max(k[-1] for k in self.base))
        self.on_change = on_change or (lambda: None)
        self.status = status or (lambda text: None)
        self.totals = {}
        self.selected = []
        self.typed = {}  # {key: vector} the typed fields add to the current pick
        self.read_typed = None  # () -> (delta, distance) of the panel, read before a pick changes
        self.zebra = None
        self.zebra_timer = None
        self.dock = None
        self.drag = None  # (start pixel, start focal point, {key: vector})
        self.claimed = False  # the press was on a pole: its release is ours too
        self.mode = "View plane"
        self.locked = set()
        self.plane = None
        self.partners = {}
        self.enabled = True
        self.root = coin.SoAnnotation()
        self.root.setName("FoamCADPoleEditor")
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        self.root.addChild(pick)
        self.layers = coin.SoSeparator()
        self.root.addChild(self.layers)
        view.getSceneGraph().addChild(self.root)
        # A Qt filter on the viewport sees the mouse before navigation and before
        # FoamCAD's selection node (which selects on release), so a pole press,
        # drag and release never rotate the view or change the selection.
        self.viewport = view.graphicsView().viewport()
        self.filter = _MouseFilter(self)
        self.viewport.installEventFilter(self.filter)
        self.draw()

    # ---------------------------------------------------------- state

    def set_locks(self, locked):
        self.locked = set(locked)
        dropped = [k for k in self.selected if k in self.locked]
        if dropped:
            self.pick([k for k in self.selected if k not in self.locked])
        self.draw()

    def set_symmetry(self, plane):
        from foamcad.cad import surface_edit as se  # noqa: PLC0415

        self.plane = plane if self.surface and plane in se.PLANES else None
        self.partners = se.mirror_partners(self.base, self.plane) if self.plane else {}
        self.draw()

    def set_typed(self, delta=(0.0, 0.0, 0.0), distance=0.0):
        """The typed move of the current pick: a vector, plus a distance along each normal."""
        self.typed = {k: _add(delta, tuple(distance * c for c in self.normals.get(k, (0.0, 0.0, 0.0))))
                      for k in self.selected}
        self.draw()

    def pick(self, keys):
        """Make *keys* the pick; what was typed for the old pick is kept."""
        if self.read_typed is not None:
            self.set_typed(*self.read_typed())
        self.totals = merged(self.totals, list(self.typed), self.typed)
        self.typed = {}
        keys = [k for k in keys if k in self.base and k not in self.locked]
        self.selected = drop_partners(keys, self.partners) if self.plane else keys
        self.draw()

    def effective(self):
        """{key: delta} the op would apply now (without the mirrored partners)."""
        moves = merged(self.totals, list(self.typed), self.typed)
        if self.drag is not None:
            moves = merged(moves, list(self.drag[2]), self.drag[2])
        return moves

    def groups(self):
        return groups(self.effective())

    def displayed(self):
        """Pole positions as the op would leave them, partners included."""
        moves = {k: v for k, v in self.effective().items() if math.sqrt(_dot(v, v)) > ZERO_MM}
        if self.plane and moves:
            from foamcad.cad import surface_edit as se  # noqa: PLC0415

            try:
                moves, _notes = se.symmetric_moves(moves, self.base, self.plane)
            except Exception as exc:  # noqa: BLE001 - shown; the op refuses it too
                self.status(kernel_words(exc))
        return {k: _add(p, moves.get(k, (0.0, 0.0, 0.0))) for k, p in self.base.items()}

    def rebase(self, base, normals=None):
        """Start again on the committed result (the panel's Repeat)."""
        self.base, self.normals = dict(base), {} if normals is None else normals
        self.shape = (max(k[0] for k in self.base), max(k[-1] for k in self.base))
        self.totals, self.typed, self.selected, self.drag = {}, {}, [], None
        self.set_symmetry(self.plane)

    # ---------------------------------------------------------- drawing

    def show(self, on):
        """Poles shown and draggable (the move action) or hidden (knot, degree)."""
        self.enabled = bool(on)
        self.drag = None
        self.draw()

    def draw(self):
        coin = self.coin
        self.layers.removeAllChildren()
        if not self.enabled:
            return
        points = self.displayed()
        nu, nv = self.shape
        lines = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor = (0.25, 0.35, 0.85)
        style = coin.SoDrawStyle()
        style.lineWidth = 1.0
        coords, counts = [], []
        rows = [[(i, j) for j in range(1, nv + 1)] for i in range(1, nu + 1)] if self.surface \
            else [[(i,) for i in range(1, nu + 1)]]
        if self.surface:
            rows += [[(i, j) for i in range(1, nu + 1)] for j in range(1, nv + 1)]
        for row in rows:
            coords += [points[k] for k in row]
            counts.append(len(row))
        coordinate = coin.SoCoordinate3()
        coordinate.point.setValues(0, len(coords), coords)
        line_set = coin.SoLineSet()
        line_set.numVertices.setValues(0, len(counts), counts)
        for node in (material, style, coordinate, line_set):
            lines.addChild(node)
        self.layers.addChild(lines)
        free = [k for k in points if k not in self.selected and k not in self.locked]
        for keys, colour, marker in ((free, (0.25, 0.35, 0.85), coin.SoMarkerSet.CIRCLE_FILLED_7_7),
                                     (sorted(self.locked), (0.55, 0.55, 0.55), coin.SoMarkerSet.CROSS_7_7),
                                     (self.selected, (0.1, 0.8, 0.1), coin.SoMarkerSet.SQUARE_FILLED_9_9)):
            if not keys:
                continue
            node = coin.SoSeparator()
            material = coin.SoMaterial()
            material.diffuseColor = colour
            coordinate = coin.SoCoordinate3()
            coordinate.point.setValues(0, len(keys), [points[k] for k in keys])
            markers = coin.SoMarkerSet()
            markers.markerIndex = marker
            for child in (material, coordinate, markers):
                node.addChild(child)
            self.layers.addChild(node)

    # ---------------------------------------------------------- mouse

    def screen(self):
        out = {}
        for key, p in self.displayed().items():
            x, y = self.view.getPointOnScreen(float(p[0]), float(p[1]), float(p[2]))
            out[key] = (float(x), float(y))
        return out

    def _focal(self, pixel):
        p = self.view.getPointOnFocalPlane(int(pixel[0]), int(pixel[1]))
        return (float(p[0]), float(p[1]), float(p[2]))

    def press(self, pixel, shift=False):
        """A left press at a Coin *pixel*; True when it lands on a pole (the event is ours)."""
        if not self.enabled:
            return False
        key = nearest(self.screen(), pixel)
        if key is None:
            return False  # not ours: selection and navigation go on as usual
        self.claimed = True
        if key in self.locked:
            self.status(f"pole {format_poles([key])} is locked")
            return True
        if shift:
            self.pick([k for k in self.selected if k != key] if key in self.selected
                      else self.selected + [key])
        elif key not in self.selected:
            self.pick([key])
        if key in self.selected:
            self.drag = (pixel, self._focal(pixel), {})
        self.on_change()
        return True

    def release(self):
        """A left release; True when its press was on a pole."""
        if not self.claimed:
            return False
        self.claimed = False
        if self.drag is not None:
            self.totals = merged(self.totals, list(self.drag[2]), self.drag[2])
            self.drag = None
            self.draw()
            self.on_change()
        return True

    def move(self, pixel):
        """A pointer move; True while a press on a pole holds it."""
        if self.drag is None:
            return self.claimed
        here = self._focal(pixel)
        raw = tuple(b - a for a, b in zip(self.drag[1], here))
        if self.mode == "Normal":
            first = self.normals.get(self.selected[0], (0.0, 0.0, 1.0))
            distance = _dot(raw, first)
            deltas = {k: tuple(distance * c for c in self.normals.get(k, first)) for k in self.selected}
        else:
            moved = constrain(raw, self.mode)
            deltas = {k: moved for k in self.selected}
        self.drag = (self.drag[0], self.drag[1], deltas)
        self.draw()
        self.on_change()
        return True

    # ---------------------------------------------------------- zebra

    def set_zebra(self, obj):
        """Zebra stripes on *obj* and on the preview of the edit, or off (None)."""
        from . import preview, zebra  # noqa: PLC0415

        if self.zebra is not None:
            self.zebra_timer.stop()
            overlay = preview._OVERLAY[0]
            if overlay is not None and overlay[1].findChild(self.zebra.group) >= 0:
                overlay[1].removeChild(self.zebra.group)
            self.zebra.remove()
            self.zebra = None
        if obj is None:
            return
        self.zebra = zebra.ZebraDisplay(self.view, [obj])
        group = self.zebra.group

        def follow_preview():
            # the preview overlay hides the object and is rebuilt on every change
            overlay = preview._OVERLAY[0]
            if overlay is not None and overlay[1].findChild(group) < 0:
                overlay[1].insertChild(group, 1)

        self.zebra_timer = _qt().QTimer()
        self.zebra_timer.setInterval(100)
        self.zebra_timer.timeout.connect(follow_preview)
        self.zebra_timer.start()

    def close(self):
        try:
            self.set_zebra(None)
        except Exception:  # noqa: BLE001 - the view may already be gone
            pass
        if self.filter is not None:
            try:
                self.viewport.removeEventFilter(self.filter)
            except Exception:  # noqa: BLE001 - the view may already be gone
                pass
        self.filter = None
        try:
            self.view.getSceneGraph().removeChild(self.root)
        except Exception:  # noqa: BLE001
            pass


def surface_base(face):  # pragma: no cover - GUI
    """({(i, j): pole}, {(i, j): unit normal}) of a patch, or ValueError (trimmed, not a B-spline)."""
    from foamcad.cad import surface_edit as se  # noqa: PLC0415

    try:
        s = se.surface_of(face)
    except se.SurfaceEditError as exc:
        raise ValueError(str(exc)) from None
    return se.grid_of(s), PoleNormals(s)


class PoleNormals(Mapping):
    """{(i, j): unit normal} of a patch at the foot of each pole, worked out on the first read.

    BUG-2578: projecting every pole onto the patch took 236 ms for the pavilion's 2 x 98 top face, twice, when
    Edit Surface opened; only a Normal drag or an Along-normal move reads a normal.
    """

    def __init__(self, surface):
        self._surface, self._normals = surface, None

    def _all(self):
        if self._normals is None:
            s, self._normals = self._surface, {}
            for i, row in enumerate(s.getPoles(), 1):
                for j, pole in enumerate(row, 1):
                    n = s.normal(*s.parameter(pole))
                    self._normals[(i, j)] = (n.x, n.y, n.z)
        return self._normals

    def __getitem__(self, key):
        return self._all()[key]

    def __iter__(self):
        return iter(self._all())

    def __len__(self):
        return len(self._all())


def curve_base(edge):  # pragma: no cover - GUI
    curve = edge.Curve
    if curve.TypeId != "Part::GeomBSplineCurve":
        curve = edge.toNurbs().Edges[0].Curve
    return {(i + 1,): (p.x, p.y, p.z) for i, p in enumerate(curve.getPoles())}


@functools.cache  # one class per session: PySide never unregisters a deleted Qt subclass (BUG-204)
def _lifetime_class():  # pragma: no cover - GUI
    QtCore = _qt()

    class Lifetime(QtCore.QObject):
        def __init__(self, parent, session):
            super().__init__(parent)
            self.session = session

        def eventFilter(self, watched, event):
            if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide):
                self.session.close()
            return False

    return Lifetime


def attach(dock, session):  # pragma: no cover - GUI
    """Close *session* when the panel closes or is replaced."""
    dock._foamcad_pole_lifetime = _lifetime_class()(dock, session)
    dock.installEventFilter(dock._foamcad_pole_lifetime)
    dock._foamcad_pole_session = session
    import FoamApp  # noqa: PLC0415

    document = FoamApp.ActiveDocument

    def view_closed():
        """F-13-6: the form stays while its document has another view, but no click reaches it any more."""
        if session.filter is None or document not in FoamApp.listDocuments().values():
            return
        session.close()
        from .options_host import report_status  # noqa: PLC0415

        report_status(dock, tr("The view this tool was opened in is closed. Type the values, or open the tool again "
                               "to work in the view that is left."))

    session.viewport.destroyed.connect(lambda *_a: _qt().QTimer.singleShot(0, view_closed))
    return session


__all__ = ["MODES", "PICK_RADIUS_PX", "PoleSession", "attach", "constrain", "curve_base", "drop_partners",
           "format_poles", "groups", "merged", "nearest", "parse_poles", "PoleNormals", "surface_base"]
