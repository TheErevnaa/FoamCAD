# SPDX-License-Identifier: LGPL-2.1-or-later
"""Transient parameter handles. Only options widgets are changed, never a model.

The options host owns commit, preview and cancellation. This adapter is reusable
across tools and deliberately does not introduce another geometry path.
"""
import re
import time
from math import atan2, cos, degrees, isfinite, pi, radians, sin, sqrt, tan
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


SCALES = {'mm': 1., 'cm': 10., 'm': 1000., 'in': 25.4, 'ft': 304.8,
          'deg': 1., 'rad': 180. / 3.141592653589793}


_AXIS = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}


def choice_box(widget):
    """BUG-2591: the combo that holds a choice field's text. A direction field is a CompositeField
    (options_host._direction_widget) whose axis combo is ``_foamcad_combo``; a plain choice is its own combo."""
    combo = getattr(widget, '_foamcad_combo', None)
    return widget if combo is None else combo


def direction_vector(widget):
    """BUG-2591: a direction field's unit vector (Flip applied), or None for a plain choice or an unpicked one."""
    combo = getattr(widget, '_foamcad_combo', None)
    if combo is None:
        return None
    from .options_host import direction_value
    try:
        return direction_value(combo.currentText(), getattr(widget, '_foamcad_vector', None),
                               widget._foamcad_flip.isChecked())
    except ValueError:  # "Picked" with nothing picked yet
        return None


_AXIS_COLORS = {
    'X': (0.92, 0.18, 0.16),
    'Y': (0.22, 0.78, 0.24),
    'Z': (0.20, 0.42, 0.95),
}
_HANDLE_VIEW_FRACTION = .052
_ROTATION_RING_VIEW_FRACTION = .08
_ROTATION_RING_RADIUS = _ROTATION_RING_VIEW_FRACTION / _HANDLE_VIEW_FRACTION
_ROTATION_LABEL_OFFSETS = {
    'X': (1.78, .22, 0.0),
    'Y': (2.03, -.22, 0.0),
    'Z': (2.28, .22, 0.0),
}
# These bases match CAD.DATUM.CREATE's datum frames.  In particular XZ's
# normal is -Y and YZ's normal is +X; using world axes here makes a rotated
# datum's axis handle disagree with the local axis used by the operation.
_DATUM_BASES = {
    'XY': (_AXIS['X'], _AXIS['Y'], _AXIS['Z']),
    'XZ': (_AXIS['X'], _AXIS['Z'], (0, -1, 0)),
    'YZ': ((0, 0, -1), _AXIS['Y'], _AXIS['X']),
}


#: Tool ids whose handles follow a datum's own frame and hinge (Datum tool round).
_DATUM_TOOLS = ('Datum', 'Datum Edit')
_SKIN_TOOLS = ('SurfaceOffset', 'SurfaceThicken')
_DATUM_TYPES = frozenset((
    'App::Plane', 'App::Line', 'Part::DatumPlane', 'Part::DatumLine', 'Part::DatumPoint',
    'PartDesign::Plane', 'PartDesign::Line', 'PartDesign::Point',
    'Part::DatumLocalCoordinateSystem', 'Part::LocalCoordinateSystem',
    'PartDesign::CoordinateSystem',
))


def is_datum_like(obj):
    """True for a datum-like object: origin plane/axis, datum plane/line/point, legacy datum Part::Plane."""
    type_id = getattr(obj, 'TypeId', '')
    if type_id in _DATUM_TYPES:
        return True
    if type_id == 'Part::Plane':
        names = (str(getattr(obj, 'Name', '') or ''), str(getattr(obj, 'Label', '') or ''))
        return any(n.lower().startswith('datumplane') for n in names)
    return False


def mute_picks(coin, objects):
    """Make each object's 3D display unpickable while a handle sits over it.

    Returns (root, node) pairs for ``restore_picks``. Only the picking changes:
    the object stays visible and selected.
    """
    muted = []
    for obj in objects:
        root = getattr(getattr(obj, 'ViewObject', None), 'RootNode', None)
        if root is None:
            continue
        style = coin.SoPickStyle()
        style.style = coin.SoPickStyle.UNPICKABLE
        # Override: datum planes set their own SHAPE_ON_TOP pick style below this node.
        style.setOverride(True)
        root.insertChild(style, 0)
        muted.append((root, style))
    return muted


#: BUG-3106: how near (viewport pixels) a press must be to a handle's arrow to be the arrow's.
ARROW_PICK_PX = 10.0


def segment_distance(point, a, b) -> float:
    """Distance from 2D *point* to the segment *a*-*b* (pixels; pure)."""
    (px, py), (ax, ay), (bx, by) = point, a, b
    dx, dy = bx - ax, by - ay
    span = dx * dx + dy * dy
    t = 0.0 if span == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / span))
    return ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5


def _log_unbound():
    """BUG-2631: a dragger callback registered straight on the dragger runs from C++ without the interpreter
    lock (a real release faulted in PyObject_Malloc), so a view without addDraggerCallback leaves the handle
    unbound -- not draggable, never a crash."""
    try:
        import FoamApp
        FoamApp.Console.PrintLog("[FoamCAD] handle not bound: the view has no addDraggerCallback (BUG-2631)\n")
    except Exception:  # noqa: BLE001 - headless without FoamApp: nothing to log to
        pass


def on_top_pick_style(coin):
    """A pick style under which a handle wins the press over geometry in front of it (BUG-2608)."""
    style = coin.SoPickStyle()
    style.style = coin.SoPickStyle.SHAPE_ON_TOP
    return style


def release_grab(view, draggers):
    """BUG-4714: let go of the view's event grab before a dragger of ``draggers`` leaves the scene.

    Coin's SoHandleEventAction keeps its grabber as a bare pointer and traverses it first on every event. A
    dragger grabs on its first motion while active, and a second press on it clears its own "grabbing" mark
    while the grab stays; its release and its destructor then leave the grab in place, so the next mouse
    event in the view traversed the freed dragger (0xC0000005 in SoAction::traverse)."""
    if view is None:
        return
    try:
        action = view.getViewer().getSoEventManager().getHandleEventAction()
        grabber = action.getGrabber()
        if grabber is None:
            return
        held = int(grabber.this)
        if any(d is not None and int(d.this) == held for d in draggers):
            action.releaseGrabber()
    except Exception:  # noqa: BLE001 - the view or its viewer is gone: nothing grabs any more
        pass


def _shaft_core(coin, bar):
    """BUG-5063: an unseen rod inside an arrow's square bar. Coin's cube tests a ray against each face apart, so one
    that meets an edge head-on can miss both: a press exactly on the shaft's centre line picked what lies behind."""
    core = coin.SoSeparator()
    unseen = coin.SoDrawStyle()
    unseen.style = coin.SoDrawStyle.INVISIBLE  # still picked
    turn = coin.SoRotationXYZ()
    turn.axis, turn.angle = coin.SoRotationXYZ.Z, pi / 2  # a cylinder stands on +Y, the bar lies along X
    rod = coin.SoCylinder()
    rod.radius, rod.height = bar.height.getValue() / 2, bar.width.getValue()
    for node in (unseen, turn, rod):
        core.addChild(node)
    return core


def single_head(coin, dragger):
    """BUG-3543: a Translate1 dragger's arrow with one head, along its +X; returns the SoScale nodes that turn it
    (``head_scale``). The parts are copies: Coin shares the stock ones between draggers."""
    turns = []
    for name in ('translator', 'translatorActive'):
        part = dragger.getPart(name, False).copy()
        part.setName('')  # a new dragger finds its stock part by name, and would find this copy
        arrow = part.getChild(part.getNumChildren() - 1)
        arrow.removeChild(arrow.getNumChildren() - 1)  # the bar, the +X cone, the -X cone
        arrow.addChild(_shaft_core(coin, arrow.getChild(0)))
        turn = coin.SoScale()
        part.insertChild(turn, 0)
        dragger.setPart(name, part)
        turns.append(turn)
    return turns


def restore_picks(muted):
    for root, style in muted:
        try:
            index = root.findChild(style)
            if index >= 0:
                root.removeChild(index)
        except Exception:  # noqa: BLE001 - the object may be gone already
            pass


def datum_handle_frame(placement, vector_type=None):
    """``(origin, x, y, z)`` of a datum's world pose: its origin and local axes in world coordinates.

    ``placement`` is any Placement-like object (``Base`` and ``Rotation.multVec``).
    ``vector_type`` builds the unit vectors the rotation is applied to (the
    FoamCAD Vector in the GUI); without it plain tuples are passed through.
    """
    def unit(v):
        return vector_type(*v) if vector_type else v
    return (placement.Base,) + tuple(placement.Rotation.multVec(unit(_AXIS[k])) for k in 'XYZ')


def _xyz(v):
    return (float(v[0]), float(v[1]), float(v[2])) if isinstance(v, (tuple, list)) \
        else (float(v.x), float(v.y), float(v.z))


def nearest_point_on_line(point, line_point, direction):
    """The point of the line (``line_point``, ``direction``) nearest ``point``, as an (x, y, z) tuple."""
    p, a, d = _xyz(point), _xyz(line_point), _xyz(direction)
    length = (d[0] ** 2 + d[1] ** 2 + d[2] ** 2) ** .5
    if length < 1e-12:
        raise ValueError(tr('hinge direction is zero'))
    d = tuple(c / length for c in d)
    t = sum((p[i] - a[i]) * d[i] for i in range(3))
    return tuple(a[i] + d[i] * t for i in range(3))


_LOCAL_HINGE = re.compile(r'^([XY])(?:\s|\(|$)')


def fallback_hinge(frame, text):
    """``(point, unit direction)`` for a datum-relative hinge choice, else None.

    ``frame`` is ``datum_handle_frame``'s result. "X"/"Y" are the datum's own axes
    through its origin, "World X/Y/Z" the world axes through the same origin.
    """
    origin, fx, fy, _fz = frame
    label = str(text or '').strip().upper()
    if label.startswith('WORLD') and label.split()[-1] in _AXIS:
        return _xyz(origin), _AXIS[label.split()[-1]]
    match = _LOCAL_HINGE.match(label)
    if match:
        axis = _xyz(fx if match.group(1) == 'X' else fy)
        length = sum(c * c for c in axis) ** .5
        return _xyz(origin), tuple(c / length for c in axis)
    return None


def _line_of_reference(doc, text):
    """A straight edge ("Obj.EdgeN") or datum/origin line object as ``(point, direction)``; None otherwise."""
    name, _, sub = str(text or '').strip().partition('.')
    obj = doc.getObject(name) if doc is not None else None
    if obj is None:
        return None
    if sub.startswith('Edge'):
        edge = obj.getSubObject(sub)
        if edge is None or len(edge.Vertexes) != 2 or 'Line' not in type(edge.Curve).__name__:
            return None
        a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        return _xyz(a), _xyz(b - a)
    if sub or getattr(obj, 'TypeId', '') not in ('App::Line', 'Part::DatumLine', 'PartDesign::Line'):
        return None
    origin, _x, _y, z = datum_handle_frame(world_placement(obj))
    return _xyz(origin), _xyz(z)


def resolve_hinge(doc, text, datum, frame):
    """Hinge ``(point, direction)`` in world coordinates, or None.

    Prefers ``foamcad.cad.datum_ops.hinge_line``; before that module exists, or
    when it cannot take the text, the datum-relative and edge/line fallbacks apply.
    """
    try:
        from foamcad.cad.datum_ops import hinge_line
        point, direction = hinge_line(doc, text, datum)
        return _xyz(point), _xyz(direction)
    except Exception:  # noqa: BLE001 - module not built yet or not a hinge
        pass
    try:
        return fallback_hinge(frame, text) or _line_of_reference(doc, text)
    except Exception:  # noqa: BLE001
        return None


#: BUG-4263: tools whose handle stands on a typed centre (tool id -> its X/Y/Z point field).
CENTRE_FIELDS = {'Hole': 'position'}


def follows_typed_centre(choice) -> bool:
    """Whether the handle follows the typed centre for the form's Centre choice (pure): it does for the picked
    point (or a form without the choice); Face centre and From edges do not use the typed point."""
    return choice in ('', 'Picked point')


def hole_centre_point(choice, typed, face=None, edges=(), distances=()):
    """BUG-4418: where the Hole preview puts the centre for the Centre choice, in the face's Shape frame: the
    typed point for Picked point, the facade's face middle for Face centre (``hole.face_frame``), the point at
    the two distances for From edges (``hole.centre_from_edges``). None when it cannot be placed yet (no face,
    an edge missing, a centre off the face): the handle then stays where it is."""
    if follows_typed_centre(choice):
        return typed
    if face is None:
        return None
    import FoamApp  # noqa: PLC0415
    from foamcad.cad.hole import centre_from_edges, face_frame  # noqa: PLC0415
    try:
        if choice == 'Face centre':
            point = face_frame(face)[0]
            return FoamApp.Vector(point.x, point.y, point.z)
        if choice == 'From edges' and len(edges) == 2 and all(edge is not None for edge in edges):
            return FoamApp.Vector(*centre_from_edges(face, edges, distances))
    except Exception:  # noqa: BLE001 - the preview names the problem; the handle just stays
        return None
    return None


def hole_element(ref):  # pragma: no cover - reads the document in a GUI session
    """BUG-4418: the subshape ``"Obj.FaceN"`` names, in its object's Shape frame, and the placement taking that
    frame to the world (as the handle's own pick does); (None, None) for an empty or stale reference."""
    import FoamApp  # noqa: PLC0415
    name, _, sub = str(ref or '').strip().partition('.')
    doc = FoamApp.ActiveDocument
    obj = doc.getObject(name) if doc is not None and name and sub else None
    if obj is None:
        return None, None
    try:
        return obj.Shape.getElement(sub), world_placement(obj).multiply(own_placement(obj).inverse())
    except Exception:  # noqa: BLE001
        return None, None


#: BUG-4418: Hole form fields besides the X/Y/Z centre that move the preview hole (the handle follows them).
HOLE_CENTRE_INPUTS = ('centre', 'face', 'edge1', 'edge2', 'edge1_distance', 'edge2_distance')


def _field_text(pair):
    """BUG-4418: the first reference a dock pick box shows (``(widget, units)``), '' when empty."""
    try:
        return str(pair[0].text()).split(',')[0].strip() if pair else ''
    except Exception:  # noqa: BLE001
        return ''


def _field_number(pair):
    """BUG-4418: a dock spin box's value in its own unit (mm for the Hole edge distances), 0 when absent."""
    try:
        return float(pair[0].value()) if pair else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _choice_text(pair):
    """Data or text of a dock choice (``(widget, units)``), '' when it has neither."""
    widget = pair[0] if pair else None
    for getter in ('currentData', 'currentText'):
        try:
            value = getattr(widget, getter)()
        except Exception:  # noqa: BLE001
            continue
        if value not in (None, ''):
            return str(value)
    return ''


_PILL_FILTER = None


def _pill_filter(QtCore, pill, handler, parent):
    """An event filter that forwards to ``pill.<handler>(event)``.

    The class is defined once and holds the pill weakly. A class defined per
    pill is kept by Shiboken for the session, and its closure kept every pill,
    handle, options dock and field alive with it."""
    global _PILL_FILTER
    import weakref
    if _PILL_FILTER is None:
        class PillFilter(QtCore.QObject):
            def eventFilter(self, watched, event):
                pill = self.pill_ref()
                return bool(pill is not None and getattr(pill, self.handler)(event))
        _PILL_FILTER = PillFilter
    item = _PILL_FILTER(parent)
    item.pill_ref = weakref.ref(pill)
    item.handler = handler
    return item


def watch_outside_presses(owner, on, handler='_outside_event'):
    """D9 C06 (BUG-3018): while *owner*'s value box has the focus, every press in the application reaches
    ``owner.<handler>(event)`` first, so a click on a panel label (which takes no focus) or on the canvas accepts
    the typed value. The filter is held in ``owner._outside_filter`` and removed with ``on=False``."""
    item = getattr(owner, '_outside_filter', None)
    try:
        from . import event_dispatch  # BUG-2662: the one shared application filter
        from .options_host import _qt
        QtCore, _QtGui, QtWidgets = _qt()
        app = QtWidgets.QApplication.instance()
    except Exception:  # noqa: BLE001 - no Qt: nothing to watch
        return
    if item is not None:
        owner._outside_filter = None
        try:
            if app is not None:
                event_dispatch.remove(app, item)
            item.deleteLater()
        except RuntimeError:
            pass
    if on and app is not None:
        owner._outside_filter = _pill_filter(QtCore, owner, handler, None)
        event_dispatch.install(app, owner._outside_filter, (QtCore.QEvent.MouseButtonPress,))


def left_for_another_program(QtCore, event) -> bool:
    """BUG-5064: whether a value box loses the keyboard in focus-out *event* because another program came in front.
    The user has not left the box then: its window keeps the box as its focus widget and gives it the keyboard back."""
    from .options_host import _qt
    return (event.reason() == QtCore.Qt.ActiveWindowFocusReason
            and _qt()[2].QApplication.activeWindow() is None)


def pressed_inside(widget, event) -> bool:
    """Whether mouse *event* (any receiver) lands inside *widget*."""
    try:
        point = event.globalPosition().toPoint() if hasattr(event, 'globalPosition') else event.globalPos()
        return widget.isVisible() and widget.rect().contains(widget.mapFromGlobal(point))
    except (AttributeError, RuntimeError, TypeError):
        return False


def datum_axis_direction(axis, plane=None, rotation=None, vector_type=None, basis=None):
    """Map a Datum local axis into world coordinates for its handle.

    ``rotation`` is used for a selected-face/support frame.  For an explicit
    datum plane, the same local basis as the CAD handler is used first.  The
    function is pure apart from the supplied vector constructor, which keeps
    direction semantics testable without Coin or a GUI session.
    """
    key = str(axis or 'Z').upper()
    if key not in _AXIS:
        raise ValueError(tr('axis must be X, Y or Z'))
    if basis is not None:
        vector = basis['XYZ'.index(key)]
        if vector_type and not isinstance(vector, vector_type):
            return vector_type(vector.x, vector.y, vector.z)
        return vector
    if rotation is not None and plane is None:
        vector = vector_type(*_AXIS[key]) if vector_type else _AXIS[key]
        return rotation.multVec(vector)
    basis = _DATUM_BASES.get(str(plane or 'XY').upper())
    if basis is None:
        raise ValueError(tr('plane must be XY, XZ or YZ'))
    vector = basis['XYZ'.index(key)]
    return vector_type(*vector) if vector_type else vector


def face_attachment_axes(face):
    """Return the local XYZ basis FoamCAD uses for a planar FlatFace support."""
    u0, u1, v0, v1 = face.ParameterRange
    u, v = (u0 + u1) / 2, (v0 + v1) / 2
    normal = face.normalAt(u, v)
    du, _ = face.tangentAt(u, v)
    du.normalize()
    if abs(float(du.z)) > 1.0 - 1.0e-7:
        frame_x = du.cross(normal)
    else:
        frame_x = du
    frame_x.normalize()
    frame_y = normal.cross(frame_x)
    frame_y.normalize()
    return frame_x, frame_y, normal


def parameter_value(start, delta, unit='mm', minimum=-1e6, maximum=1e6):
    value = start + delta / SCALES[unit]
    if not isfinite(value):
        raise ValueError(tr('Handle produced a non-finite dimension'))
    return max(minimum, min(maximum, value))


#: A1-07: a dragged length rounds to this many mm, an angle to this many degrees (0 turns it off). FoamCAD
#: preferences DragIncrementLength / DragIncrementAngle under Mod/FoamCAD; Ctrl held during the drag bypasses.
DRAG_INCREMENT_DEFAULTS = {'length': .5, 'angle': 1.0}
_DRAG_INCREMENT_KEYS = {'length': 'DragIncrementLength', 'angle': 'DragIncrementAngle'}
#: A1-07: seconds between two pick queries for a vertex/edge under the cursor during one drag.
_SNAP_PICK_INTERVAL = .05


def snap_increment(value, increment):
    """A1-07: *value* rounded to a multiple of *increment*; unchanged when the increment is 0 or less."""
    increment = float(increment or 0.0)
    if increment <= 0 or not isfinite(value):
        return value
    return round(float(value) / increment) * increment


def followed_travel(value, anchor_value, unit='mm', share=1.0, kind='length') -> float:
    """BUG-3555: how far (mm along its arrow) a length handle stands from its pick: the value's change since
    the pick, times the share of a drag the value takes, as the drag moved it. 0 for other kinds (an angle
    ring turns in place, a number's handle length is not mm) or with no anchor value."""
    if kind != 'length' or anchor_value is None:
        return 0.0
    try:
        travel = (float(value) - float(anchor_value)) * SCALES.get(unit, 1.0) * float(share)
    except (TypeError, ValueError):
        return 0.0
    return travel if isfinite(travel) else 0.0


def increment_value(value, unit, increment, minimum=-1e6, maximum=1e6):
    """A1-07 / BUG-3558: a dragged *value* in *unit* rounded to *increment* (mm or deg), within the limits."""
    scale = SCALES.get(unit, 1.0)
    return max(minimum, min(maximum, snap_increment(float(value) * scale, increment) / scale))


def snap_to_point(baseline, origin, axis, point, unit='mm'):
    """A1-07: the field value that puts the handle at *point*'s projection on the drag axis.

    *origin* is where the handle stood at *baseline* (model mm); the result is in the field's *unit*.
    """
    length = sqrt(sum(float(a) * float(a) for a in axis))
    if length <= 0:
        return baseline
    travel = sum((float(p) - float(o)) * float(a) for p, o, a in zip(point, origin, axis)) / length
    return baseline + travel / SCALES.get(unit, 1.0)


#: A1-07 (round B): a vertex/edge snap pulls the value only from within this fraction of the handle's size;
#: farther points (the body's own far edges under the cursor) would make the drag jump. Seen live on build 2:
#: a 60 px drag on a box top jumped to -20 mm, through the solid.
SNAP_REACH = 0.25


def snap_in_reach(value, snapped, reach) -> bool:
    """A1-07: whether a snap to *snapped* may replace the dragged *value* (both in the field's unit)."""
    return reach > 0 and abs(float(snapped) - float(value)) <= reach


def snap_target(infos, element_point=None):
    """A1-07: the snap point among view pick rows (``getObjectsInfo``): a vertex first, else an edge point.

    ``element_point(object, component)`` may return a vertex's exact point; the pick's own x/y/z otherwise.
    """
    for wanted in ('Vertex', 'Edge'):
        for info in infos or ():
            component = str(info.get('Component', '') or '') if isinstance(info, dict) else ''
            if not info.get('Object') or not component.startswith(wanted):
                continue
            exact = element_point(info['Object'], component) if element_point and wanted == 'Vertex' else None
            if exact is not None:
                return tuple(float(c) for c in exact)
            try:
                return float(info['x']), float(info['y']), float(info['z'])
            except (KeyError, TypeError, ValueError):
                continue
    return None


def drag_increment(kind):  # pragma: no cover - reads preferences
    """A1-07: the drag increment of a field kind (mm or deg), 0 when off or the kind has none."""
    default = DRAG_INCREMENT_DEFAULTS.get(kind)
    if default is None:
        return 0.0
    try:
        import FoamApp
        return float(FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").GetFloat(
            _DRAG_INCREMENT_KEYS[kind], default))
    except Exception:  # noqa: BLE001
        return default


def _ctrl_held():  # pragma: no cover - GUI
    from .options_host import _qt
    QtCore, QtGui, _ = _qt()
    try:
        return bool(QtGui.QGuiApplication.keyboardModifiers() & QtCore.Qt.ControlModifier)
    except Exception:  # noqa: BLE001
        return False


def drag_event_position(dragger):  # pragma: no cover - GUI
    """A1-07 (round B): where the drag event is, in viewport pixels (Coin's origin, as ``getObjectsInfo``
    takes them), or None. The OS cursor (``getCursorPos``) is not the drag: a synthetic or remote drag leaves
    it elsewhere, and the snap then took whatever edge sat under it."""
    try:
        event = dragger.getEvent()
        position = event.getPosition() if event is not None else None
        return (int(position[0]), int(position[1])) if position is not None else None
    except Exception:  # noqa: BLE001 - no event, no snap
        return None


def _snap_point_under_cursor(owner):  # pragma: no cover - GUI
    """A1-07: the vertex/edge point under the drag event's position, queried at most every
    _SNAP_PICK_INTERVAL for the same position. None without a drag position.

    A read-only pick query (no selection change), so picking is never blocked; the handle's own nodes are
    not document objects and never come back as a snap point.
    """
    at = getattr(owner, '_snap_at', None)
    if at is None:
        return None
    now = time.monotonic()
    cached = getattr(owner, '_snap_cache', None)
    if cached is not None and cached[2] == at and now - cached[0] < _SNAP_PICK_INTERVAL:
        return cached[1]
    point = None
    try:
        view = owner.view
        infos = list(view.getObjectsInfo(at) or ())
        import FoamApp
        document = FoamApp.ActiveDocument

        def element_point(name, component):
            obj = document.getObject(name) if document is not None else None
            vertex = obj.getSubObject(component) if obj is not None else None
            at = getattr(vertex, 'Point', None)
            return (at.x, at.y, at.z) if at is not None else None

        point = snap_target(infos, element_point)
    except Exception:  # noqa: BLE001 - no snap is the safe answer
        point = None
    owner._snap_cache = (now, point, at)
    return point


def snapped_drag_value(owner, field, value, unit, minimum, maximum):  # pragma: no cover - GUI
    """A1-07: the dragged *value* after a vertex/edge snap (length) or the increment; Ctrl bypasses both."""
    if field.kind not in DRAG_INCREMENT_DEFAULTS or _ctrl_held():
        return value
    if field.kind == 'length' and getattr(owner, 'grab_point', None) is not None:
        point = _snap_point_under_cursor(owner)
        direction = getattr(owner, 'direction', None)
        if point is not None and direction is not None:
            axis = (direction.x, direction.y, direction.z)
            snapped = snap_to_point(owner.baseline, owner.grab_point, axis, point, unit)
            reach = SNAP_REACH * float(getattr(owner, 'scale', 0.0) or 0.0) / SCALES.get(unit, 1.0)
            if snap_in_reach(value, snapped, reach):
                return max(minimum, min(maximum, snapped))
    return increment_value(value, unit, drag_increment(field.kind), minimum, maximum)


def no_travel(travel, scale) -> bool:
    """BUG-5061: whether a drag stands where it began: under a thousandth of the handle's size (a fraction of a pixel,
    the rounding of Coin's own floats)."""
    return abs(travel) <= 1e-3 * abs(scale)


def flip_through_zero(owner, travel, unit, clamped):
    """Pad/Pocket size handle: dragging back past zero reverses the direction.

    A size that cannot be negative (minimum > 0) has a "Reverse direction" box
    beside it; the unclamped drag value below zero ticks (or unticks) that box
    and keeps the magnitude, so one arrow pushes the feature either way. Returns
    the value to show.
    """
    flip = owner.dock._foamcad_fields.get('reversed')
    start = getattr(owner, 'flip_start', None)
    if (flip is None or start is None or owner.fields[owner.name].minimum <= 0.0
            or owner.name not in ('length', 'depth')):
        return clamped
    raw = owner.baseline + travel / SCALES[unit]
    box = flip[0]
    box.setChecked(start != (raw < 0.0))
    return max(owner.dock._foamcad_fields[owner.name][0].minimum(), abs(raw)) if raw < 0.0 else clamped


#: Box dimensions and their axes; any other axis comes from the field itself.
_DIMENSION_AXES = {'length': 'X', 'width': 'Y', 'height': 'Z'}
#: ``x``, ``dx``, ``position_x``, ``centre_y``, ``pad_zmin`` (min points down the axis).
_NAME_AXIS = re.compile(r'(?:^|_)d?([xyz])(min|max)?$')
#: ``X``, ``Offset X``, ``+X padding``, ``-Z padding``.
_LABEL_AXIS = re.compile(r'(?:^|\s)([+-]?)([XYZ])(?=\s|$)')


def field_axis(field):
    """In-canvas drag axis of a length field as (x, y, z), or None (BUG-070).

    From the field's own ``axis`` metadata, else a box dimension's axis, else
    an axis named by the field name or label, so every X/Y/Z length field of
    every tool drags along the axis it is labelled with. None leaves the
    handle on the selection normal (distances, thicknesses, offsets).
    """
    if getattr(field, 'kind', 'length') != 'length':
        return None
    name = str(getattr(field, 'name', '') or '')
    text = str(getattr(field, 'axis', '') or '') or _DIMENSION_AXES.get(name, '')
    if not text:
        match = _NAME_AXIS.search(name.lower())
        if match:
            text = ('-' if match.group(2) == 'min' else '') + match.group(1)
        else:
            match = _LABEL_AXIS.search(str(getattr(field, 'label', '') or ''))
            text = match.group(1) + match.group(2) if match else ''
    if not text or text.lstrip('+-').upper() not in _AXIS:
        return None
    sign = -1 if text.startswith('-') else 1
    return tuple(sign * v for v in _AXIS[text.lstrip('+-').upper()])


def dimensions(fields):
    """Only quantities with meaningful geometric dimensions get handles.

    Lengths and angles, and numbers given a ``handle_scale`` (SM-45: tension);
    never a tolerance, nor the deviation a result may have (BUG-4901).
    """
    return tuple(f for f in fields if f.enabled and 'tolerance' not in f.name
                 and f.name not in ('deflection', 'merge_gap', 'max_deviation')  # BUG-3573: a fuzzy gap has no place in the canvas
                 and f.name not in ('sensor_height', 'scale_bar_length')  # M7 D-B063-8: not a model distance
                 and (f.kind in ('length', 'angle')
                      or (f.kind == 'number' and getattr(f, 'handle_scale', 0) > 0)))


def at_floor(field, value) -> bool:
    """BUG-5153: whether a size that must be above zero sits at its floor, where it makes nothing."""
    return field.kind == 'length' and 0 < field.minimum <= 0.001 and value <= field.minimum * 1.5


def next_enabled_choice(chooser, shown=None):
    """Index of the next enabled item after the current one in a dimension chooser, or None (BUG-4166).

    ``shown``, when given, is the set of field names the form shows now (row visible, group open); an item for
    any other field is skipped too: a field in a collapsed group stays enabled in the chooser.
    """
    count, current = chooser.count(), chooser.currentIndex()
    for step in range(1, count):
        index = (current + step) % count
        item = chooser.model().item(index)
        if item is not None and not item.isEnabled():
            continue
        if shown is not None and chooser.itemData(index) not in shown:
            continue
        return index
    return None


def handle_world_scale(camera, radius_fraction=_HANDLE_VIEW_FRACTION):
    """Return a readable handle radius from the camera's visible world height."""
    try:
        if hasattr(camera, 'height'):
            world_height = float(camera.height.getValue())
        else:
            angle = float(camera.heightAngle.getValue())
            distance = float(camera.focalDistance.getValue())
            world_height = 2.0 * distance * tan(angle / 2.0)
    except Exception:
        return 1.0
    return max(.001, world_height * float(radius_fraction))


#: A1-08: a parameter handle's radius as a fraction of the visible world height (its long-standing size).
_PARAMETER_HANDLE_FRACTION = .045
#: BUG-4631: an arrow keeps at least this share of its length on screen, growing up to READABLE_CAP times.
READABLE_SHARE, READABLE_CAP = .6, 2.0


def readable_scale(base, direction, view_direction, share=READABLE_SHARE, cap=READABLE_CAP) -> float:
    """BUG-4631: a linear handle's size *base*, grown when *direction* points into the screen so its drawn length
    keeps ``share`` of the full one (up to ``cap`` times). End-on arrows stay capped: the oblique-view button and
    the round-face silhouette cover those."""
    d, v = _xyz(direction), _xyz(view_direction)
    dl, vl = sum(c * c for c in d) ** .5, sum(c * c for c in v) ** .5
    if dl < 1e-12 or vl < 1e-12:
        return base
    cos = sum(a * b for a, b in zip(d, v)) / (dl * vl)
    sin = max(0.0, 1.0 - cos * cos) ** .5
    return base if sin >= share else base * min(cap, share / max(sin, 1e-6))


def needs_rescale(old, new, tolerance=.1) -> bool:
    """A1-08: whether a handle drawn at world scale *old* should be re-sized to *new* (a >10 % zoom)."""
    old, new = float(old), float(new)
    return old <= 0 or new <= 0 or abs(new / old - 1.0) > float(tolerance)


def rescaled_translation(translation, old, new) -> tuple:
    """A1-08: a dragger's local translation re-expressed at scale *new*, keeping its world travel."""
    factor = float(old) / float(new)
    return tuple(float(value) * factor for value in translation)


#: BUG-3715: an angle ring is turned at least this far toward the camera (sin of ~20 degrees). Coin's rotate disc
#: projects the pointer onto the disc's plane; seen almost edge-on, a few pixels crossed most of that plane and a
#: 10 px Draft drag ran the angle to its 89.999 limit, so the reading depended on how the body sat in the view.
ANGLE_DISC_MIN_FACING = .34


def facing_disc_normal(normal, view_direction, limit=ANGLE_DISC_MIN_FACING) -> tuple:
    """BUG-3715: the normal an angle ring is drawn about: *normal* itself unless the ring would be seen nearly
    edge-on (``|normal . toward camera| < limit``); then tilted toward the camera just to *limit*, keeping the
    side of the camera it faced, so the turn keeps its sense and the ring stays close to its hinge plane."""
    n = [float(c) for c in normal]
    w = [-float(c) for c in view_direction]   # toward the camera
    for vector in (n, w):
        length = sqrt(sum(c * c for c in vector))
        if length <= 1e-12:
            return tuple(float(c) for c in normal)
        vector[:] = [c / length for c in vector]
    a = sum(x * y for x, y in zip(n, w))
    if abs(a) >= limit:
        return tuple(n)
    p = [x - a * y for x, y in zip(n, w)]
    length = sqrt(sum(c * c for c in p))
    side = 1.0 if a >= 0 else -1.0
    keep = sqrt(1.0 - limit * limit)
    return tuple(x / length * keep + y * side * limit for x, y in zip(p, w))


#: BUG-3715: an angle handle drag applies one degree per this many pixels the pointer travels along the ring.
#: The dragger's own turn is the pointer's angle about the ring centre, so a ring a few dozen pixels across (or
#: foreshortened) ran 2 -> 44 degrees on a 15 px drag; the travel along the ring does not depend on its size.
ANGLE_DRAG_PX_PER_DEGREE = 2.5


def _turned(vector, axis, angle_deg) -> tuple:
    """*vector* turned *angle_deg* about the unit *axis* (Rodrigues)."""
    a = radians(angle_deg)
    k, v = axis, vector
    dot = sum(x * y for x, y in zip(k, v))
    cross = (k[1] * v[2] - k[2] * v[1], k[2] * v[0] - k[0] * v[2], k[0] * v[1] - k[1] * v[0])
    return tuple(v[i] * cos(a) + cross[i] * sin(a) + k[i] * dot * (1 - cos(a)) for i in range(3))


def ring_drag_degrees(project, centre, axis, start, from_deg, to_deg,
                      px_per_degree=ANGLE_DRAG_PX_PER_DEGREE, step_deg=5.0) -> float:
    """BUG-3715: the angle a ring drag applies while the dragger turns from *from_deg* to *to_deg*: the on-screen
    length (``project``: world point -> pixel) of the arc the grabbed point *start* sweeps about *axis* through
    *centre*, *px_per_degree* pixels a degree, signed as the dragger turned."""
    span = float(to_deg) - float(from_deg)
    length = sqrt(sum(c * c for c in axis))
    if abs(span) < 1e-12 or length <= 1e-12:
        return 0.0
    axis = tuple(float(c) / length for c in axis)
    arm = tuple(float(s) - float(c) for s, c in zip(start, centre))
    steps = max(1, int(abs(span) / step_deg + .999999))
    pixels = []
    for i in range(steps + 1):
        turned = _turned(arm, axis, float(from_deg) + span * i / steps)
        pixels.append(tuple(project(tuple(float(c) + t for c, t in zip(centre, turned))))[:2])
    travel = sum(sqrt((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) for a, b in zip(pixels, pixels[1:]))
    return travel / float(px_per_degree) * (1.0 if span > 0 else -1.0)


def pill_takes_key(text, ctrl_or_alt=False) -> bool:
    """BUG-2366: a key typed in the view while a dimension handle is up starts the value in its box.

    A digit, a decimal point or a sign, with no Ctrl/Alt. It wins over the stock single-key view
    accelerators (0-6), which otherwise eat the digit before the box sees it.
    """
    return bool(text) and len(text) == 1 and text in "0123456789.-+" and not ctrl_or_alt


def reach_shift(points, size, margin, anchor=None):
    """Pixel shift ``(dx, dy)`` that brings every screen point inside the view (BUG-109).

    Zero when all already sit ``margin`` inside ``size``. When the span cannot
    fit, ``anchor`` (default the first point) is centred instead.
    """
    shift = []
    for axis in (0, 1):
        values = [float(p[axis]) for p in points]
        low, high, extent = min(values), max(values), float(size[axis])
        if high - low > extent - 2 * margin:
            centre = float((anchor or points[0])[axis])
            shift.append(extent / 2.0 - centre if not margin <= centre <= extent - margin else 0.0)
        elif low < margin:
            shift.append(margin - low)
        elif high > extent - margin:
            shift.append(extent - margin - high)
        else:
            shift.append(0.0)
    return tuple(shift)


#: PLAN-024 2-B: in-canvas labels keep this many pixels between each other and from what they avoid ...
LABEL_GAP = 6
#: ... stay this far inside the view ...
LABEL_MARGIN = 8
#: ... and sit this far from the point they label (one step of the search ring).
LABEL_REACH = 16
#: A handle's anchor is kept this far (a fraction of the shorter view side) inside the view (BUG-2809).
ANCHOR_MARGIN = .15
#: Two handles that point away from each other start their arrows this many handle radii out from the
#: anchor, so on a thin part the two arrows do not overlap (BUG-2808).
ARROW_GAP = 1.4


def rects_overlap(a, b, gap=0.0) -> bool:
    """Whether rectangles ``(x, y, w, h)`` *a* and *b* come closer than *gap* pixels."""
    return not (a[0] + a[2] + gap <= b[0] or b[0] + b[2] + gap <= a[0]
                or a[1] + a[3] + gap <= b[1] or b[1] + b[3] + gap <= a[1])


def _clamp_rect(x, y, w, h, size, margin):
    return (max(margin, min(x, size[0] - w - margin)), max(margin, min(y, size[1] - h - margin)))


def _clamp_point(point, size, margin):
    return (max(margin, min(point[0], size[0] - margin)), max(margin, min(point[1], size[1] - margin)))


def layout_labels(anchors, sizes, size, obstacles=(), fixed=None, gap=LABEL_GAP, margin=LABEL_MARGIN,
                  reach=LABEL_REACH):
    """Top-left corners of in-canvas labels laid out in screen space (PLAN-024 2-B, BUG-2808, BUG-2882).

    ``anchors`` are the labelled points (view pixels, top-left origin; an off-screen anchor is brought to the
    view's edge), ``sizes`` the label sizes, ``size`` the view's. A label the user dragged aside has its corner in
    ``fixed`` and keeps it (inside the view). Every other label takes the first spot of a ring around its anchor
    (up-right first, then the other corners, widening) that is inside the view and at least ``gap`` from every
    label already placed and from every ``obstacles`` rectangle (the value pill, the handle arrows and letters).
    When the view is too crowded for that, the nearest free spot at least ``gap`` from the other labels is used,
    over an obstacle if it must: labels never overprint each other.
    """
    count = len(anchors)
    fixed = list(fixed or [None] * count)
    placed = [None] * count
    taken = []
    for i in range(count):
        if fixed[i] is not None:
            w, h = sizes[i]
            placed[i] = _clamp_rect(fixed[i][0], fixed[i][1], w, h, size, margin)
            taken.append(placed[i] + (w, h))
    order = sorted((i for i in range(count) if placed[i] is None), key=lambda i: (anchors[i][1], anchors[i][0]))
    for i in order:
        (ax, ay), (w, h) = _clamp_point(anchors[i], size, margin), sizes[i]

        def free(x, y, avoid=True):
            rect = (x, y, w, h)
            return (not any(rects_overlap(rect, other, gap) for other in taken)
                    and not (avoid and any(rects_overlap(rect, other, gap) for other in obstacles)))

        chosen = None
        for ring in (1, 2, 3, 4, 6, 9):
            d = reach * ring
            for dx, dy in ((d, -h - d), (d, d), (-w - d, -h - d), (-w - d, d),
                           (d, -h / 2.0), (-w - d, -h / 2.0), (-w / 2.0, -h - d), (-w / 2.0, d)):
                x, y = _clamp_rect(ax + dx, ay + dy, w, h, size, margin)
                if free(x, y):
                    chosen = (x, y)
                    break
            if chosen is not None:
                break
        if chosen is None:
            spots = [(x, y) for y in range(int(margin), int(size[1] - h - margin) + 1, 4)
                     for x in range(int(margin), int(size[0] - w - margin) + 1, 8)]
            spots.sort(key=lambda p: (p[0] - ax - reach) ** 2 + (p[1] - ay) ** 2)
            chosen = (next((p for p in spots if free(*p)), None) or next((p for p in spots if free(*p, avoid=False)), None)
                      or _clamp_rect(ax + reach, ay - h - reach, w, h, size, margin))
        placed[i] = chosen
        taken.append(chosen + (w, h))
    return placed


def leader_end(anchor, rect):
    """The point of label *rect* nearest its *anchor*: where the leader line from the anchor meets the label."""
    x, y, w, h = rect
    return (max(x, min(anchor[0], x + w)), max(y, min(anchor[1], y + h)))


#: Pad and Pocket: the size fields whose handles ride on the extruded end along the profile normal.
_EXTRUDE_SIZES = {'Pad': ('length', 'length2'), 'Pocket': ('depth', 'depth2')}


def handle_sides(tool, values):
    """The handles of a two-sided tool, one per side along the normal (BUG-2812, BUG-2882).

    ``((field, sign, share), ...)``: *sign* +1 is the tool's direction, -1 the other side; *share* is the part of
    the field's value the handle stands at (half of a symmetric pad's length each way; Pull's Both sides pulls the
    whole distance each way). Empty for a one-sided tool: its single handle needs no entry.
    """
    if tool in _EXTRUDE_SIZES:
        size, second = _EXTRUDE_SIZES[tool]
        end = str(values.get('end_condition') or 'Dimension')
        if end == 'Two Sides':
            return ((size, 1, 1.0), (second, -1, 1.0))
        if end == 'Symmetric' or (end == 'Dimension' and values.get('symmetric')):
            return ((size, 1, .5), (size, -1, .5))
        return ()
    if tool == 'Pull' and values.get('symmetric') and str(values.get('mode') or 'Planar') in ('Planar', 'Surface'):
        size = values.get('size', 'distance')
        return ((size, 1, 1.0), (size, -1, 1.0))
    return ()


def handle_letters(captions):
    """A distinct letter per handle shown together (BUG-2883: both Thicken offsets showed "O").

    ``captions`` is ``[(label, mirror), ...]`` in handle order. A handle takes the first letter of the first word
    of its label not taken yet ("First Offset" F, "Second Offset" S; "Length" L, "Second length" S); the mirror of
    a field on the other side takes its field's letter with a prime (Pull Both sides: D and D′).
    """
    letters = []
    for label, mirror in captions:
        words = [w for w in str(label).split() if w[:1].isalnum()] or ['?']
        if mirror:
            base = next((l for (other, m), l in zip(captions, letters) if other == label and not m),
                        words[0][0].upper())
            letter = base + '′'
        else:
            letter = next((w[0].upper() for w in words if w[0].upper() not in letters), None)
            if letter is None:
                letter = words[0][0].upper() + str(len(letters) + 1)
        letters.append(letter)
    return tuple(letters)


def typed_value(widget, units, text):
    """The number typed *text* gives the field *widget* (arithmetic, units, parameter names; PLAN-021 2C.5).

    ValueError when it is not a finite value inside the field's range."""
    from . import number_box
    number = number_box.plain(widget, text)
    try:
        val = float(number)
    except ValueError:
        evaluate = getattr(widget, '_evaluate', None)
        if evaluate is not None:
            val = float(evaluate(text))
        else:
            import FoamApp
            converted = FoamApp.Units.Quantity(number).getValueAs(units.currentText() if units else '')
            val = float(getattr(converted, 'Value', converted))
    if not isfinite(val) or not widget.minimum() <= val <= widget.maximum():
        raise ValueError(tr('value outside dimension range'))
    return val


def refusal(widget, units, text):
    """Why *text* is not taken: the number cannot be read (F-14-6), or what the field allows."""
    from . import number_box
    return number_box.problem(widget, text) or range_message(widget, units)


def range_message(widget, units):
    try:
        return tr('Enter a value from %.4g to %.4g %s') % (widget.minimum(), widget.maximum(),
                                                            units.currentText() if units else '')
    except (TypeError, ValueError, RuntimeError, AttributeError):
        return tr('Enter a finite value in compatible units within the dimension range')


def frame_placement(obj):
    """The world pose of the frame `obj`'s Shape is in: its ancestors', without its own placement."""
    own = getattr(obj, 'Placement', None)
    return world_placement(obj) if own is None else world_placement(obj).multiply(own.inverse())


def own_placement(obj):
    """BUG-5138: ``obj.Placement``; the identity for what has none (a Mirror or pattern group)."""
    placement = getattr(obj, 'Placement', None)
    if placement is None:
        import FoamApp
        placement = FoamApp.Placement()
    return placement


def world_placement(obj):
    """Resolve an occurrence's world pose through its owning assemblies."""
    if getattr(obj, 'TypeId', '') not in ('App::Link', 'Assembly::AssemblyLink'):
        getter = getattr(obj, 'getGlobalPlacement', None)
        if callable(getter):
            return getter()
    placement = getattr(obj, 'Placement', None)
    if placement is None:  # BUG-5177: a folder (a Symmetry / Pattern group) moves nothing
        import FoamApp  # noqa: PLC0415

        return FoamApp.Placement()
    seen = {id(obj)}
    current = obj
    while True:
        parents = [parent for parent in getattr(current, 'InList', ())
                   if getattr(parent, 'TypeId', '') == 'Assembly::AssemblyObject'
                   and current in getattr(parent, 'Group', ())]
        if not parents:
            return placement
        if len(parents) != 1 or id(parents[0]) in seen:
            raise ValueError(tr('ambiguous or cyclic assembly ancestry'))
        parent = parents[0]
        seen.add(id(parent))
        placement = parent.Placement.multiply(placement)
        current = parent


def move_handle_pivot(obj):
    """Return the world-space pivot used by Placement rotation."""
    return world_placement(obj).Base


def move_fields_pivot(fields, parent_placement, vector_type, frame='Local'):
    """Map Move's exact XYZ fields to the displayed world-space pivot."""
    values = []
    for name in ('position_x', 'position_y', 'position_z'):
        widget, units = fields[name]
        unit = units.currentText() if units is not None else 'mm'
        values.append(float(widget.value()) * SCALES[unit])
    point = vector_type(*values)
    return point if frame == 'World' else parent_placement.multVec(point)


def face_under(obj, point):
    """*obj*'s face drawn at world *point* in the active view (its name, or the face itself when *obj* is reached
    through a part or a link: `face_from_hit`), or "" (BUG-2349).

    A whole-body click keeps only its point; the view's own pick at that point names the face it fell on,
    so the anchor snaps onto that one face instead of every face of the body.
    """
    from foamcad.cad.pick_anchor import face_from_hit
    try:
        import FoamGui
        view = FoamGui.ActiveDocument.ActiveView
        hits = view.getObjectsInfo(tuple(view.getPointOnViewport(point))) or ()
    except Exception:  # noqa: BLE001 - no view or no pick: no name
        return ""
    for hit in hits:
        face = face_from_hit(obj, hit)
        if face is not None:
            return face
    return ""


def selection_pick(entry):
    """``(subelement names, picked points)`` of one selection entry.

    getSelectionEx drops the point of a whole-object entry; the complete
    selection keeps it (a triple click stores its click point, ISSUE-26).
    Tree and programmatic selections store exactly (0, 0, 0): no pick.
    """
    names = list(getattr(entry, 'SubElementNames', ()) or ())
    picked = list(getattr(entry, 'PickedPoints', ()) or ())
    if names or picked:
        return names, picked
    try:
        import FoamGui
        for item in FoamGui.Selection.getCompleteSelection():
            if (item.DocumentName, item.ObjectName) != (entry.DocumentName, entry.ObjectName):
                continue
            if any(getattr(item, 'SubElementNames', ()) or ()):
                continue
            points = [p for p in (getattr(item, 'PickedPoints', ()) or ())
                      if p.x != 0 or p.y != 0 or p.z != 0]
            return [], points[:1]
    except Exception:  # noqa: BLE001 - no GUI selection: no pick
        pass
    return [], []


def _selection_with_picks(entries):
    """``(doc, object, subelements, points)`` per entry, points as tuples.

    What a handle drag must put back: Coin's dragger can clear the selection on
    release, and restoring names alone loses the click point (ISSUE-26).
    """
    captured = []
    for entry in entries:
        names, picked = selection_pick(entry)
        captured.append((entry.DocumentName, entry.ObjectName, tuple(names),
                         tuple((p.x, p.y, p.z) for p in picked)))
    return tuple(captured)


def _cfd_box(dock, selected):
    """World box of the bodies a CFD region is sized around, as its command sizes it."""
    tool = getattr(dock, '_foamcad_tool_id', '')
    bodies = [entry.Object for entry in selected]
    if tool == 'Overset Volume':
        bodies = bodies[1:]  # the first pick is the background
    elif tool in ('Rotating Region', 'Porous Region'):
        bodies = bodies[:1]
    elif tool not in ('Enclosure', 'Refinement Volume'):
        return None
    box = None
    for obj in bodies:
        shape = getattr(obj, 'Shape', None)
        if shape is None or shape.isNull():
            continue
        box = shape.BoundBox if box is None else box.united(shape.BoundBox)
    if box is None:
        return None
    return (box.XMin, box.YMin, box.ZMin), (box.XMax, box.YMax, box.ZMax)


def refinement_flow(dock):
    """Refinement Volume's flow as a signed axis ('+x', '-z'...), or None.

    A picked face/edge reference snaps to the nearest axis exactly as the
    facade does (`foamcad.cfd.domain.snap_axis`); Reverse flips the sign.
    """
    fields = dock._foamcad_fields
    choice = choice_box(fields['flow_axis'][0]).currentText() if 'flow_axis' in fields else 'None'
    if choice == 'Reference':
        try:
            import FoamApp
            from foamcad.cfd.domain import snap_axis
            from foamcad.direct.pull_result import resolve_direction
            vector = resolve_direction(FoamApp.ActiveDocument, fields['flow_ref'][0].text().strip())
            choice, _off = snap_axis((vector.x, vector.y, vector.z))
        except Exception:  # noqa: BLE001 - nothing usable picked yet
            return None
    if choice[-1:].lower() not in ('x', 'y', 'z'):
        return None
    reverse = fields.get('reverse_flow')
    if reverse is not None and reverse[0].isChecked():
        choice = ('+' if choice.startswith('-') else '-') + choice[-1]
    return choice if choice[:1] in '+-' else '+' + choice


def _handle_point(owner):
    point = getattr(owner, 'handle_point', None)
    try:
        return point() if callable(point) else owner.position
    except (AttributeError, KeyError, TypeError):
        return owner.position


_POINTER = {'filter': None, 'widget': None, 'count': 0, 'pos': None, 'modifiers': 0}


def _view_widget():
    """The 3D view's viewport widget, or None."""
    import FoamGui
    from .input_context import current_tab
    from .options_host import _qt
    _, _, QtWidgets = _qt()
    try:
        area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
        sub = current_tab(area) if area is not None else None
        view = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
        return view.viewport() if view is not None else None
    except Exception:
        return None


def track_pointer():
    """Remember where the mouse last pressed or released in the 3D view (see untrack_pointer)."""
    from .options_host import _qt, _event_filter
    QtCore, _, _ = _qt()
    if _POINTER['count']:
        _POINTER['count'] += 1
        return
    widget = _view_widget()
    if widget is None:
        return
    mouse = (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease)

    def watch(_watched, event):
        if event.type() in mouse:
            _POINTER['pos'] = event.position().toPoint() if hasattr(event, 'position') else event.pos()
            _POINTER['modifiers'] = event.modifiers()
        return False

    _POINTER['widget'] = widget
    _POINTER['filter'] = _event_filter(watch, widget)
    widget.installEventFilter(_POINTER['filter'])
    _POINTER['count'] = 1


def untrack_pointer():
    if not _POINTER['count']:
        return
    _POINTER['count'] -= 1
    if _POINTER['count']:
        return
    widget, tracker = _POINTER['widget'], _POINTER['filter']
    _POINTER.update(filter=None, widget=None, pos=None)
    try:
        widget.removeEventFilter(tracker)
        tracker.setParent(None)
    except Exception:
        pass


def apply_on_release(dock):
    """PLAN-021 2B.5: releasing a drag applies it, one undo step, for a tool that applies on leaving.

    Queued: the release is still being handled by Coin. The form decides (``leave``): a Done-only tool
    keeps the dragged value pending, a refused preview is not applied.
    """
    leave = getattr(dock, '_foamcad_leave', None)
    if leave is None or not getattr(dock, '_foamcad_auto_apply', True):
        return  # BUG-2608: a Done-only tool (Thicken, ...) keeps the dragged value pending; nothing to leave
    from .options_host import _qt
    _qt()[0].QTimer.singleShot(0, lambda: leave("drag_release"))


def pass_click_through(view, only=None, element=None):
    """Select what lies behind a handle that was clicked, not dragged (BUG-297).

    The handle's Coin geometry takes the press, so FoamCAD never sees the pick. Ray-pick
    everything under the last click point and select the nearest selectable element as a
    plain click does (Ctrl or Shift adds / removes), once the release event is through. Returns
    False, and touches nothing, when nothing selectable is behind the handle, or when ``only`` (object names)
    is given and the nearest thing behind is not one of them. With ``element`` (a sub-element kind, e.g. ``'Face'``)
    only such elements count: an edge or vertex in front of the face is passed over (BUG-4714).
    """
    import FoamGui
    widget, pos = _POINTER['widget'], _POINTER['pos']
    if widget is None or pos is None or not hasattr(view, 'getObjectsInfo'):
        return False
    ratio = widget.devicePixelRatioF()
    try:
        infos = view.getObjectsInfo((round(pos.x() * ratio), round((widget.height() - pos.y()) * ratio - 1))) or []
    except Exception:
        return False
    hit = next((i for i in infos if i.get('Object')
                and (element is None or str(i.get('Component', '')).startswith(element))), None)
    if hit is None or (only is not None and hit['Object'] not in only):
        return False
    from .options_host import _qt
    QtCore = _qt()[0]
    document, name, sub = hit.get('Document'), hit['Object'], hit.get('Component', '')
    point = (hit.get('x', 0.0), hit.get('y', 0.0), hit.get('z', 0.0))
    add = bool(_POINTER['modifiers'] & (QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier))

    def select():
        # After the release event: FoamCAD's own handling of it, which sees only the handle,
        # clears the selection once this callback has returned.
        if add:
            held = [e for e in FoamGui.Selection.getSelectionEx()
                    if e.ObjectName == name and sub in (e.SubElementNames or ('',))]
            if held:
                FoamGui.Selection.removeSelection(document, name, sub)
                return
        else:
            FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(document, name, sub, *point)

    QtCore.QTimer.singleShot(0, select)
    return True



def _final(receipt):
    try:
        from .options_host import _final_result  # noqa: PLC0415 - commands.receipt_result with a fallback
    except ImportError:
        return getattr(receipt, 'result', None)
    return _final_result(receipt)


def _refused(result) -> bool:
    if result is None:
        return True
    if hasattr(result, 'succeeded'):
        return not (result.succeeded or getattr(result, 'needs_review', False))
    return False


def reference_signal(widget):
    """The signal a direction/flow reference field changes on (lane 3A).

    A read-only pick box (PLAN-021 2C.1) is only ever filled by ``setText`` when a reference is picked or
    cleared, so it never emits ``editingFinished``: follow its ``textChanged``. A typed reference keeps
    ``editingFinished``, so the arrow does not rebuild on every keystroke. None when the widget has neither.
    """
    read_only = getattr(widget, "isReadOnly", None)
    name = "textChanged" if callable(read_only) and read_only() else "editingFinished"
    return getattr(widget, name, None)


def reshow_after_commit(result, reshow, final=_final):
    """Bring the pill back only when the commit was refused (PLAN-021 2D sites for 2B).

    ``result`` is what the dock's apply returned: None or a failed result is a synchronous refusal (re-show
    now); a pending Receipt re-shows from its done-callback only when its final result did not succeed, so the
    pill does not reappear while the command runs or linger while a succeeded form retires.
    """
    if hasattr(result, 'add_done_callback') and hasattr(result, 'done'):
        result.add_done_callback(lambda done: _refused(final(done)) and reshow())
        return
    if _refused(result):
        reshow()

class FloatingDimensionPill:
    """In-viewport floating HUD dimension pill (GP5).

    A semi-transparent, frameless overlay positioned near the 3D handle / cursor
    that shows the live dimension name, current value, and units.
    Supports single-key numeric input, Enter to preview, Ctrl+Enter to commit,
    Esc to revert, and Tab to cycle handles.
    """

    _drag_filter = None
    _drag_start = None
    _camera_timer = None
    _camera_key = None
    _anchor = None
    _anchor_screen = None
    _offset = None

    def __init__(self, owner):
        self.owner = owner  # ParameterHandle or MoveTriadHandle
        self.dock = getattr(owner, "dock", None)
        self.view = getattr(owner, "view", None)
        self.initial_value = 0.0
        self.current_value = 0.0
        self.widget = None
        self.label = None
        self.line_edit = None
        self.units_label = None
        self.frame_button = None
        self._key_filter = None
        self._viewport_filter = None
        self._viewport_widget = None
        self._drag_filter = None
        self._drag_start = None
        self._camera_timer = None
        self._camera_key = None
        self._anchor = None
        self._anchor_screen = None
        self._offset = None  # the user's drag, relative to the anchor
        self._view_typing = False  # BUG-3035: a value is being typed from the 3D view
        self._outside_filter = None  # D9 C06: a press outside the box takes typed text
        self._setup_ui()

    def _setup_ui(self):
        try:
            from .options_host import _qt

            QtCore, QtGui, QtWidgets = _qt()
        except Exception:
            return

        if QtWidgets.QApplication.instance() is None:
            return

        parent = None
        gl_widget = None
        if self.view is not None:
            get_viewer = getattr(self.view, "getViewer", None)
            if callable(get_viewer):
                try:
                    viewer = get_viewer()
                    if viewer is not None:
                        get_gl = getattr(viewer, "getGLWidget", None)
                        if callable(get_gl):
                            gl_widget = get_gl()
                            parent = gl_widget
                except Exception:
                    pass

        if parent is None and hasattr(self.view, "graphicsView"):
            # The tool's own view. The search below finds none when the window has no active view at this moment
            # or shows two canvases: the box then sat on the main window, never heard the view's keys, and Enter
            # in the view was dropped.
            try:
                gl_widget = parent = self.view.graphicsView().viewport()
            except (AttributeError, RuntimeError):
                pass

        if parent is None:
            # The native View3DViewerPy exposes Coin managers, not getGLWidget.
            # Resolve the active MDI canvas instead of parenting over status/docks.
            try:
                import FoamGui
                from .input_context import is_model_viewport
                window = FoamGui.getMainWindow()
                area = window.findChild(QtWidgets.QMdiArea)
                active = area.activeSubWindow() if area is not None else None
                scope = active or window
                canvases = [item for item in scope.findChildren(QtWidgets.QWidget)
                            if item.isVisible() and is_model_viewport(item)]
                if len(canvases) == 1:
                    gl_widget = parent = canvases[0]
            except (AttributeError, RuntimeError):
                pass

        if parent is None and self.dock is not None:
            try:
                parent = self.dock.window()
            except Exception:
                pass

        try:
            self.widget = QtWidgets.QWidget(parent)
            self.widget.setObjectName("FoamCADFloatingPill")
            if parent is None:
                self.widget.setWindowFlags(
                    QtCore.Qt.FramelessWindowHint | QtCore.Qt.ToolTip
                )
            self.widget.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
            from .canvas_theme import themed  # BUG-4633: light in the Light theme
            self.widget.setStyleSheet(themed("""
                QWidget#FoamCADFloatingPill {
                    background-color: rgba(%(panel)s, 230);
                    border: 1.5px solid rgba(%(border)s, 210);
                    border-radius: 6px;
                }
                QLabel {
                    color: %(accent)s;
                    font-family: 'Segoe UI', sans-serif;
                    font-size: 11px;
                    font-weight: bold;
                    background: transparent;
                }
                QLineEdit {
                    background-color: rgba(%(field)s, 140);
                    color: %(value)s;
                    border: 1px solid rgba(%(border)s, 120);
                    border-radius: 3px;
                    padding: 1px 4px;
                    font-family: 'Segoe UI', monospace;
                    font-size: 12px;
                    font-weight: bold;
                    min-width: 65px;
                }
                QLineEdit:focus {
                    border: 1.5px solid %(focus)s;
                    background-color: rgba(%(field)s, 200);
                }
                QLabel#FoamCADPillUnits {
                    color: %(soft)s;
                    font-family: 'Segoe UI', sans-serif;
                    font-size: 11px;
                    background: transparent;
                }
            """))
            layout = QtWidgets.QVBoxLayout(self.widget)
            layout.setSizeConstraint(QtWidgets.QLayout.SetFixedSize)
            layout.setContentsMargins(6, 3, 6, 3)
            layout.setSpacing(3)

            value_row = QtWidgets.QHBoxLayout()
            value_row.setSpacing(4)

            self.label = QtWidgets.QLabel("", self.widget)
            self.line_edit = QtWidgets.QLineEdit(self.widget)
            self.line_edit.setObjectName("FoamCADFloatingPillValue")
            self.label.setBuddy(self.line_edit)  # screen readers announce the dimension name (Q22)
            # M7 D-B023-6: a press on a pill button (Done, Cancel...) gives click focus along its parents; with
            # the view taking it the box lost focus, took its text and redrew the pill under the press, so the
            # click never reached Done. The pill passes such focus to its own box, which keeps it.
            self.widget.setFocusPolicy(QtCore.Qt.ClickFocus)
            self.widget.setFocusProxy(self.line_edit)
            self.units_label = QtWidgets.QLabel("", self.widget)
            self.units_label.setObjectName("FoamCADPillUnits")

            value_row.addWidget(self.label)
            value_row.addWidget(self.line_edit)
            value_row.addWidget(self.units_label)
            layout.addLayout(value_row)

            controls = QtWidgets.QHBoxLayout()
            controls.setSpacing(3)
            for label, callback in (("Preview", self.apply_input_preview),
                                    ("Done", self.commit),
                                    ("Cancel", self.cancel),
                                    ("Next axis", self.cycle_dimension)):
                button = QtWidgets.QToolButton(self.widget)
                button.setObjectName("FoamCADPill" + label.replace(" ", ""))  # untranslated lookup key
                button.setText(tr(label))
                button.setAccessibleName(tr("{label} active tool").format(label=tr(label)))
                button.setMinimumHeight(28)
                button.clicked.connect(callback)
                controls.addWidget(button)
            if getattr(self.owner, 'frame_widget', None) is not None:
                self.frame_button = QtWidgets.QToolButton(self.widget)
                self.frame_button.setAccessibleName('Change move frame')
                self.frame_button.clicked.connect(self.toggle_frame)
                controls.addWidget(self.frame_button)
                self.refresh_frame()
            layout.addLayout(controls)

            self._QtCore = QtCore
            self._key_filter = _pill_filter(QtCore, self, '_key_event', self.widget)
            self.line_edit.installEventFilter(self._key_filter)
            self.line_edit.textEdited.connect(self._typed_live)

            # A press on the pill belongs to the pill: without this the
            # release reached the viewport as an empty click and ended the
            # tool (TI-A-02). Pressing the label or background drags the pill
            # clear of the model (TI-A-11).
            self.widget.setAttribute(QtCore.Qt.WA_NoMousePropagation, True)
            self.widget.setCursor(QtCore.Qt.SizeAllCursor)
            self.line_edit.setCursor(QtCore.Qt.IBeamCursor)

            self._drag_filter = _pill_filter(QtCore, self, '_drag_event', self.widget)
            for target in (self.widget, self.label, self.units_label):
                target.installEventFilter(self._drag_filter)

            # Follow the camera (TI-A-08): Coin sensors run outside the
            # interpreter lock, so poll the camera while the pill is shown.
            self._camera_timer = QtCore.QTimer(self.widget)
            self._camera_timer.setInterval(60)
            self._camera_timer.timeout.connect(self._follow_camera)

            if gl_widget is not None:
                self._viewport_filter = _pill_filter(QtCore, self, '_viewport_event', gl_widget)
                # Keys go to the focused viewer, not its render surface, so
                # watch both (TI-F-007).
                targets = [gl_widget]
                viewer = gl_widget.parentWidget()
                while viewer is not None and not viewer.inherits('Gui::View3DInventorViewer'):
                    viewer = viewer.parentWidget()
                if viewer is not None:
                    targets.append(viewer)
                self._viewport_widget = targets
                for target in targets:
                    target.installEventFilter(self._viewport_filter)

            self.widget.hide()
        except Exception:
            self.widget = None

    def _key_event(self, event):
        QtCore = self._QtCore
        if event.type() == QtCore.QEvent.KeyPress:
            key = event.key()
            modifiers = event.modifiers()
            if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                if modifiers & QtCore.Qt.ControlModifier:
                    self.commit()
                else:
                    self.enter()
                return True
            elif key == QtCore.Qt.Key_Escape:
                # D9 C10 (BUG-3128): with a host form, one Esc closes the tool; the typed text and the preview go
                # with it, a running drag is cancelled first (BUG-4419, options_host.escape). Without one the
                # handle's own layers stay.
                if getattr(self.dock, '_foamcad_escape', None) is not None or not self.owner_consumes_escape():
                    self.escape()
                return True
            elif key == QtCore.Qt.Key_Tab:
                # A1-04: Tab takes the typed text before moving to the next dimension
                if not self.take_typed_text():
                    return True
                self.cycle_dimension()
                return True
        elif event.type() == QtCore.QEvent.FocusIn:
            watch_outside_presses(self, True)
            self._select_on_focus(event)
        elif event.type() == QtCore.QEvent.FocusOut:
            if left_for_another_program(QtCore, event):
                return False
            watch_outside_presses(self, False)
            self._view_typing = False
            self.take_typed_text(refocus=False)  # A1-04: leaving the box takes its text
        return False

    def _select_on_focus(self, event):
        if event.reason() in (self._QtCore.Qt.MouseFocusReason, self._QtCore.Qt.TabFocusReason,
                              self._QtCore.Qt.BacktabFocusReason):  # BUG-3569: typing replaces the value
            self._QtCore.QTimer.singleShot(0, self.line_edit.selectAll)

    def _outside_event(self, event):
        """D9 C06 (BUG-3018): a press anywhere outside the box (a panel label takes no focus) takes its text."""
        if (event.type() == self._QtCore.QEvent.MouseButtonPress and self.widget is not None
                and self.line_edit is not None and (self._pending_text() or self.line_edit.isModified())
                and not pressed_inside(self.widget, event)):
            self.take_typed_text(refocus=False)
        return False

    def _drag_event(self, event):
        QtCore = self._QtCore
        kind = event.type()
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            self._drag_start = (event.globalPosition().toPoint(), self.widget.pos())
            return True
        if kind == QtCore.QEvent.MouseMove and self._drag_start is not None:
            origin, start = self._drag_start
            self.widget.move(start + event.globalPosition().toPoint() - origin)
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and self._drag_start is not None:
            moved = self.widget.pos() != self._drag_start[1]
            self._drag_start = None
            if moved:
                self._remember_offset()
            else:  # BUG-3824: a click on the caption goes to the value, not to the view under it
                self.line_edit.setFocus(QtCore.Qt.MouseFocusReason)
            return True
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease,
                    QtCore.QEvent.MouseButtonDblClick):
            return True
        return False

    def _viewport_event(self, event):
        QtCore = self._QtCore
        if getattr(self.owner, 'parked', False):
            return False  # BUG-4327: no dimension on screen, so no box takes the view's keys
        if event.type() == QtCore.QEvent.ShortcutOverride:
            # BUG-2366: a digit is the value, not the stock view accelerator (0-6: Std_ViewIsometric ...
            # Std_ViewBottom "5"). Accepting the override delivers it as the KeyPress below instead.
            held = bool(event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier))
            if pill_takes_key(event.text(), held):
                event.accept()
                return True
            return False
        if event.type() == QtCore.QEvent.KeyPress:
            key = event.key()
            modifiers = event.modifiers()
            if not (modifiers & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier)):
                if key == QtCore.Qt.Key_Space:
                    return False
                text = event.text()
                if pill_takes_key(text, False):
                    if self._view_typing and self.widget.isVisible():
                        # BUG-3035: keys sent before the box took the focus still reach the view; each one
                        # continues the value instead of starting it again (a burst kept only its last digit)
                        self.line_edit.insert(text)
                        return True
                    self.show()
                    self.line_edit.setFocus()
                    self.line_edit.setText(text)
                    self.line_edit.setModified(True)  # typed (setText clears the mark)
                    self._typed_live(text)
                    self._view_typing = True
                    return True
                elif key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                    if self.widget and self.widget.isVisible():
                        self.enter()
                        return True
                elif key == QtCore.Qt.Key_Escape:
                    # As in the pill (BUG-4189): with a host form one Esc closes the tool (D9 C10); an Esc sent to
                    # the view only reverted the typed text and a second Esc closed it. Without one, one layer.
                    if self.widget and self.widget.isVisible():
                        if getattr(self.dock, '_foamcad_escape', None) is not None or not self.owner_consumes_escape():
                            self.escape()
                        return True
        return False

    def set_label(self, text):
        if self.label is not None:
            self.label.setText(str(text))

    def set_units(self, text):
        text = str(text)
        old = self.units_label.text() if self.units_label is not None else ''
        if old and old != text and old in SCALES and text in SCALES and SCALES[text]:
            # N9-12: a unit change converts the value Esc restores, or Esc would
            # put back 10 in for 10 mm.
            self.initial_value = self.initial_value * SCALES[old] / SCALES[text]
        if self.units_label is not None:
            self.units_label.setText(text)

    def set_initial_value(self, val):
        self.initial_value = float(val)

    def set_value(self, val, force=False):
        """Show *val*. Typed-but-unapplied text is kept, except when the handle
        drives (a drag is the newer edit) or ``force`` says the value is final
        (N9-12: the pill kept a stale typed value after a drag, and Enter then
        applied it over the drag)."""
        self.current_value = float(val)
        if self.line_edit is None:
            return
        from .options_host import _has_keyboard
        # BUG-5062: kept is what was typed; the box a drag left the keyboard in shows every value set after it
        if (force or getattr(self.owner, 'moving', False) or not self.line_edit.isModified()
                or not _has_keyboard(self.line_edit)):
            self.line_edit.setText(self._shown(self.current_value))

    def show(self):
        if self.widget is not None:
            self.widget.adjustSize()
            self.widget.show()
            self.widget.raise_()
            if self._camera_timer is not None and not self._camera_timer.isActive():
                self._camera_timer.start()

    def hide(self):
        self._view_typing = False
        if self.widget is not None:
            self.widget.hide()
        if self._camera_timer is not None:
            self._camera_timer.stop()

    def _camera_state(self):
        try:
            camera = self.view.getCameraNode()
            parent = self.widget.parentWidget()
            return (tuple(camera.position.getValue()),
                    tuple(camera.orientation.getValue().getValue()),
                    float(camera.height.getValue()) if hasattr(camera, 'height')
                    else float(camera.heightAngle.getValue()),
                    (parent.width(), parent.height()) if parent is not None else None)
        except Exception:
            return None

    def _follow_camera(self):
        if self.widget is None or not self.widget.isVisible() or self._drag_start is not None:
            return
        if getattr(getattr(self.owner, 'layer', None), 'parent', None) is not None:
            return  # CanvasLabels.tick follows the camera for the handle, its labels and this box
        key = self._camera_state()
        if key is not None and key != self._camera_key:
            self._camera_key = key
            rescale = getattr(self.owner, 'rescale', None)
            if rescale is not None:  # A1-08: the handle keeps its on-screen size; no polling of its own
                try:
                    rescale()
                except Exception:  # noqa: BLE001 - a stale size never blocks the pill
                    pass
            self.update_position(self._anchor)

    def _remember_offset(self):
        if self.widget is not None and self._anchor_screen is not None:
            position = self.widget.pos()
            self._offset = (position.x() - self._anchor_screen[0],
                            position.y() - self._anchor_screen[1])

    def close(self):
        watch_outside_presses(self, False)
        if self._viewport_filter is not None:
            try:
                for target in self._viewport_widget or ():
                    target.removeEventFilter(self._viewport_filter)
                self._viewport_filter.deleteLater()
            except Exception:
                pass
            self._viewport_filter = None
            self._viewport_widget = None
        if self._camera_timer is not None:
            try:
                self._camera_timer.stop()
            except RuntimeError:
                pass
            self._camera_timer = None
        if self.widget is not None:
            try:
                self.widget.hide()
                self.widget.deleteLater()
            except Exception:
                pass
            self.widget = None

    def _field_name(self):
        return (getattr(self.owner, "name", None)
                or getattr(self.owner, "active_name", None)
                or getattr(self, "field_name", None))

    def _field_pair(self):
        # ParameterHandle.fields contains OptionField descriptions, whereas
        # MoveTriadHandle.fields contains widgets. The dock is authoritative.
        return getattr(self.dock, "_foamcad_fields", {}).get(self._field_name())

    def apply_input_preview(self, refocus=True):
        if self.line_edit is None:
            return False
        text = self.line_edit.text().strip()
        self._view_typing = False
        try:
            pair = self._field_pair()
            if pair is None:
                raise ValueError(tr('no active dimension'))
            widget, units = pair
            val = typed_value(widget, units, text)
            widget.setValue(val)
            note_typed(self.dock, self._field_name())
            self.current_value = widget.value()
            self.line_edit.setText(self._shown(self.current_value))
            self.set_units(units.currentText() if units else "")
            if self.dock and hasattr(self.dock, "_foamcad_request_preview"):
                self.dock._foamcad_request_preview()
            self.line_edit.selectAll()
            self.line_edit.setToolTip(tr('Exact value'))
            return True
        except (ValueError, TypeError, RuntimeError):
            message = tr('Enter a finite value in compatible units within the dimension range')
            try:
                message = refusal(*self._field_pair(), text)
            except TypeError:
                pass
            self.line_edit.setToolTip(message)
            if refocus:  # leaving the box with bad text never pulls the focus back
                self.line_edit.setFocus()
                self.line_edit.selectAll()
            # C2-host: explain beside the control and in the prompt; Done is
            # refused until a value changes (the host clears it then).
            invalid = getattr(self.dock, '_foamcad_set_invalid', None)
            if invalid is not None:
                invalid(message)
            return False

    def enter(self):
        """Enter applies the value in the box: typed text and the shown value alike (PLAN-021 A1-03).

        One Enter is one commit, as in SpaceClaim; the preview already follows the value while it is
        dragged or typed (TI-F-007's two-step Enter lost the typed value when the tool closed between).
        D5: a box nothing was typed into asks for a value first (the form's ``_foamcad_enter``).
        """
        self.commit(enter=True)

    def _typed_live(self, text):
        """BUG-5167: the panel and the preview follow each digit, as they do for one typed in the panel's own field;
        they kept the old value until Enter. Text that is no value yet ("-", "1.") waits."""
        try:
            widget, units = self._field_pair()
            value = typed_value(widget, units, text.strip())
            widget.setValue(value)
            if abs(widget.value() - value) > 1e-9:
                return  # out of range: Enter refuses it with the reason
        except (TypeError, ValueError, RuntimeError):
            return
        self.current_value = widget.value()
        note_typed(self.dock, self._field_name())
        if hasattr(self.dock, "_foamcad_request_preview"):
            self.dock._foamcad_request_preview()

    def take_typed_text(self, refocus=True):
        """Take what was typed into the box: text that differs from the value is applied (False when it is not
        a valid value); text typed equal to the value (1 over a 1 mm default) applies nothing but is noted as the
        user's edit, as Enter's ``commit`` does, so a click outside commits it under D5 (BUG-4187, R12-A)."""
        if self.line_edit is None:
            return True
        if self._pending_text():
            return self.apply_input_preview(refocus=refocus)
        if self.line_edit.isModified():
            note_typed(self.dock, self._field_name())
            self.line_edit.setText(self._shown(self.current_value))  # "2." left as "2"; clears the mark
        return True

    def _box(self):
        return (self._field_pair() or (None,))[0]

    def _shown(self, value):
        from . import number_box
        return number_box.shown(self._box(), value)

    def _pending_text(self):
        text = self.line_edit.text().strip()
        from . import number_box
        if text == self._shown(self.current_value):
            return False
        try:
            return abs(float(number_box.plain(self._box(), text)) - float(self.current_value)) > 1e-9
        except (TypeError, ValueError):
            return bool(text)

    def commit(self, enter=False):
        # The shown text is rounded to 4 significant digits; re-parsing it would
        # replace a dragged 16.435 with 16.43 (N9-12). Only typed text is applied.
        if self.line_edit is not None and self._pending_text() and not self.apply_input_preview():
            return
        if self.line_edit is not None and self.line_edit.isModified():
            note_typed(self.dock, self._field_name())  # the shown value typed again is a typed value too
        apply = getattr(self.dock, "_foamcad_enter", None) if enter and self.dock else None
        self.hide()
        if self.dock and hasattr(self.dock, "_foamcad_apply"):
            # A refused commit keeps the tool open (invalid or stale preview): the pill comes back so
            # the value can be corrected (N9-12). A pending Receipt decides when it is done (lane 2D).
            reshow_after_commit((apply or self.dock._foamcad_apply)(), self._reshow_if_open)

    def _reshow_if_open(self):
        try:
            if (self.widget is not None and not getattr(getattr(self, 'owner', None), 'closed', False)
                    and not getattr(getattr(self, 'owner', None), 'parked', False) and self.dock.isVisible()):
                self.show()
        except RuntimeError:
            pass

    def cancel(self):
        self.hide()
        if self.dock and hasattr(self.dock, "_foamcad_close"):
            self.dock._foamcad_close()

    def refresh_frame(self):
        if self.frame_button is not None:
            frame = choice_box(self.owner.frame_widget).currentText()
            self.frame_button.setText(tr("Frame: {frame}").format(frame=frame))
            self.frame_button.setToolTip(tr('Cycle Move XYZ and axes through Local, World, and Reference'))

    def toggle_frame(self):
        frame_widget = getattr(self.owner, 'frame_widget', None)
        if frame_widget is None:
            return
        frames = ('Local', 'World', 'Reference')
        desired = frames[(frames.index(choice_box(frame_widget).currentText()) + 1) % len(frames)]
        choice_box(frame_widget).setCurrentText(desired)

    def revert_pending(self):
        """Esc in the field: typed text that was never applied goes back to the shown value."""
        if self.line_edit is None or not self._pending_text():
            return False
        self.line_edit.setText(self._shown(self.current_value))
        self.line_edit.selectAll()
        return True

    def escape(self):
        """One Esc closes one layer of the host form (typed text, pending value, then the tool)."""
        layer = getattr(self.dock, '_foamcad_escape', None) if self.dock is not None else None
        if layer is None:
            self.revert_or_cancel()
            return
        try:
            layer()
        except RuntimeError:  # the form was deleted under the box
            pass

    def owner_consumes_escape(self):
        consume = getattr(getattr(self, 'owner', None), 'consume_escape', None)
        return bool(consume()) if callable(consume) else False

    def revert_or_cancel(self):
        if self.line_edit is None:
            return
        # One Esc reverts the typed text and cancels the tool together, as in
        # SpaceClaim/Discovery (TI-A-29); nothing was committed.
        self.current_value = float(self.initial_value)
        self.line_edit.setText(self._shown(self.initial_value))
        self.cancel()

    def cycle_dimension(self):
        chooser = getattr(self.owner, "chooser", None)
        if chooser is not None and chooser.count() > 1:
            # BUG-4166: only a dimension the panel shows; Pull's hidden second side (or Pattern's spacing2) left
            # the box reading that field's 0 while the panel held the typed value
            # R12-A: and only one on screen; Pull's Wall thickness (Advanced) and Pattern's Spacing 2 (Second
            # direction) sit in collapsed groups, which never disable their chooser items
            on_screen = getattr(self.dock, '_foamcad_fields_on_screen', None) if self.dock is not None else None
            next_idx = next_enabled_choice(chooser, on_screen() if callable(on_screen) else None)
            if next_idx is not None:
                chooser.setCurrentIndex(next_idx)
            pair = self._field_pair()
            if pair is not None:  # the box keeps the focus, so only a forced value replaces the typed text
                self.set_value(pair[0].value(), force=True)
        elif hasattr(self.owner, "fields") and len(self.owner.fields) > 1:
            keys = list(self.owner.fields.keys())
            curr = getattr(self.owner, "active_name", None)
            if curr in keys:
                next_key = keys[(keys.index(curr) + 1) % len(keys)]
            else:
                next_key = keys[0]
            self.owner.active_name = next_key
            self.field_name = next_key
            label = next_key[-1].upper() if next_key != 'rotation' else 'Rotation'
            self.set_label(label)
            pair = self.owner.fields[next_key]
            unit_text = pair[1].currentText() if pair[1] else (
                'deg' if next_key == 'rotation' else 'mm')  # i18n-ok: unit symbols the scale table reads
            self.set_units(unit_text)
            val = pair[0].value()
            self.set_initial_value(val)
            self.set_value(val)

    def _handle_screen_points(self, pos_3d, ax, ay, parent):
        """Widget-space points along the grabbable arrow, anchor first."""
        points = [(ax, ay)]
        owner = getattr(self, 'owner', None)
        direction = getattr(owner, 'direction', None)
        scale = getattr(owner, 'scale', None)
        if direction is None or scale is None or parent is None or not hasattr(pos_3d, 'x'):
            return points
        ratio = parent.devicePixelRatioF()
        gap = getattr(owner, 'arrow_gap', 0.0) or 0.0
        try:
            for k in (gap - 1.3, gap - 0.65, gap + 0.65, gap + 1.3, gap + 2.2):
                sx, sy = self.view.getPointOnScreen(float(pos_3d.x + direction.x * k * scale),
                                                    float(pos_3d.y + direction.y * k * scale),
                                                    float(pos_3d.z + direction.z * k * scale))
                points.append((round(float(sx) / ratio), round(parent.height() - (float(sy) + 1) / ratio)))
        except Exception:
            pass
        return points

    def _other_arrow_points(self):
        """BUG-5130: widget-space points along the arrows of the tool's other dimensions."""
        owner = getattr(self, 'owner', None)
        layer = getattr(owner, 'layer', None)
        points = []
        for handle in (layer.handles() if getattr(layer, 'parent', None) is not None else ()):
            if handle is owner:
                continue
            centre, _tip = handle.arrow_points()
            points += [layer.screen(centre + handle.direction * (k * handle.scale)) for k in (-1.2, -.6, 0, .6, 1.2)]
        return [p for p in points if p is not None]

    def update_position(self, pos_3d=None):
        if pos_3d is not None:
            self._anchor = pos_3d
        else:
            pos_3d = self._anchor  # BUG-3544: a call without a point keeps the pill beside the last anchor
        if not self.widget or not self.widget.isVisible() or self._drag_start is not None:
            return
        screen_pos = None
        if pos_3d is not None and hasattr(self.view, "getPointOnScreen"):
            try:
                if hasattr(pos_3d, 'x'):
                    screen_pos = self.view.getPointOnScreen(float(pos_3d.x), float(pos_3d.y), float(pos_3d.z))
                elif isinstance(pos_3d, (tuple, list)):
                    screen_pos = self.view.getPointOnScreen(float(pos_3d[0]), float(pos_3d[1]), float(pos_3d[2]))
                else:
                    screen_pos = self.view.getPointOnScreen(pos_3d)
            except Exception:
                try:
                    screen_pos = self.view.getPointOnScreen(pos_3d)
                except Exception:
                    pass
        if screen_pos is None and hasattr(self.view, "getPointOnViewport") and pos_3d is not None:
            try:
                screen_pos = self.view.getPointOnViewport(pos_3d)
            except Exception:
                pass

        parent = self.widget.parentWidget()
        if screen_pos is not None:
            # Coin uses bottom-left physical pixels; Qt uses top-left logical
            # pixels. Match View3DInventorViewer::toQPoint in the native viewer.
            ratio = parent.devicePixelRatioF() if parent is not None else 1.0
            x = round(float(screen_pos[0])/ratio)
            y = (round(parent.height()-(float(screen_pos[1])+1)/ratio)
                 if parent is not None else int(screen_pos[1]))
            self._anchor_screen = (x, y)
            if self._offset is not None:
                x, y = pill_spot((x + self._offset[0], y + self._offset[1]),
                                 (self.widget.width(), self.widget.height()),
                                 None if parent is None else (parent.width(), parent.height()), near=False)
            else:
                # Beside the handle, clear of its grip (N9-12) and, where the view has room, of the body being
                # edited (BUG-3544, D8): the box never sits over the part it changes.
                x, y = pill_spot((x, y), (self.widget.width(), self.widget.height()),
                                 None if parent is None else (parent.width(), parent.height()),
                                 self._handle_screen_points(pos_3d, x, y, parent), self._model_rect(parent),
                                 others=self._other_arrow_points())
            self.widget.move(x, y)
        elif parent is not None and self._anchor_screen is None:
            # Nothing to sit beside yet: the corner. Once placed, a point that cannot be projected leaves the
            # pill where it is rather than jumping to the corner (BUG-3544).
            x = parent.width() - self.widget.width() - 30
            y = 30
            self.widget.move(max(10, x), max(10, y))

    def _model_rect(self, parent):
        """BUG-3544: the edited body's bound box on screen, (left, top, right, bottom) in the pill's parent pixels,
        or None (no body, no projection)."""
        owner = getattr(self, 'owner', None)
        obj = getattr(owner, 'target', None) or getattr(owner, 'edited_object', None)
        shape = getattr(obj, 'Shape', None)
        if shape is None or parent is None or not hasattr(self.view, 'getPointOnScreen'):
            return None
        try:
            if shape.isNull():
                return None
            import FoamApp
            box = shape.BoundBox
            outer = frame_placement(obj)  # Shape already has its own placement
            ratio = parent.devicePixelRatioF()
            xs, ys = [], []
            for cx in (box.XMin, box.XMax):
                for cy in (box.YMin, box.YMax):
                    for cz in (box.ZMin, box.ZMax):
                        point = outer.multVec(FoamApp.Vector(cx, cy, cz))
                        sx, sy = self.view.getPointOnScreen(float(point.x), float(point.y), float(point.z))
                        xs.append(float(sx) / ratio)
                        ys.append(parent.height() - (float(sy) + 1) / ratio)
            return min(xs), min(ys), max(xs), max(ys)
        except Exception:  # noqa: BLE001 - a deleted or unprojectable body: place by the handle alone
            return None

    def placement(self):
        """BUG-3544: where the pill is, for ui_state: shown, its rectangle in its parent (the 3D view's pixels) and
        on the desktop, the handle anchor it sits beside, and the edited body's box it keeps clear of."""
        widget = getattr(self, 'widget', None)
        if widget is None:
            return None
        try:
            from .options_host import _qt
            QtCore = _qt()[0]
            parent = widget.parentWidget()
            corner = widget.mapToGlobal(QtCore.QPoint(0, 0))
            model = self._model_rect(parent) if widget.isVisible() else None
            return {'objectName': widget.objectName(),
                    'value_box': self.line_edit.objectName() if self.line_edit is not None else None,
                    'visible': widget.isVisible(),
                    'rect': [widget.x(), widget.y(), widget.width(), widget.height()],
                    'global_rect': [corner.x(), corner.y(), widget.width(), widget.height()],
                    'parent': parent.objectName() if parent is not None else None,
                    'anchor': list(self._anchor_screen) if self._anchor_screen is not None else None,
                    'dragged': self._offset is not None,
                    'model_rect': None if model is None else [round(v) for v in model]}
        except RuntimeError:  # the widget was deleted under the tool
            return None


def pill_spot(anchor, size, area, keep_clear=(), avoid=None, near=True, margin=10, gap=40, others=()):
    """Where the floating pill goes (BUG-3544, owner D8: the value box stays next to the geometry).

    *anchor* is the handle's pixel, *size* the pill's, *area* the view's (None: no clamp). With ``near`` False the
    anchor is the user's dragged spot and is only kept inside the view. Otherwise the first of these that fits:
    a corner 40 px from the handle clear of its grip points *keep_clear* and of *avoid* (the edited body's screen
    box: left, top, right, bottom); the nearest side just outside that box, level with the handle; a corner clear
    of the grip only (a body that fills the view leaves no room); the first corner. A spot that is also clear of
    *others*, the points of the tool's other arrows, comes before all of these (BUG-5130).
    """
    x, y = int(round(anchor[0])), int(round(anchor[1]))
    width, height = size

    def clamp(px, py):
        if area is None:
            return int(px), int(py)
        return (int(max(margin, min(px, area[0] - width - margin))),
                int(max(margin, min(py, area[1] - height - margin))))

    if not near:
        return clamp(x, y)

    def off(points, px, py):
        return not any(px - 6 <= qx <= px + width + 6 and py - 6 <= qy <= py + height + 6 for qx, qy in points)

    def off_grip(px, py):
        return off(keep_clear, px, py)

    def off_body(px, py):
        if avoid is None:
            return True
        left, top, right, bottom = avoid
        return px + width + 6 < left or px - 6 > right or py + height + 6 < top or py - 6 > bottom

    def clear(px, py):
        return off_grip(px, py) and off_body(px, py)

    # Above and right of the handle, clear of the face it drives. At an edge the clamp used to push the pill over
    # the handle it labels, hiding the grip (N9-12): try the other corners.
    corners = [clamp(*spot) for spot in ((x + gap, y - height - gap), (x - width - gap, y - height - gap),
                                         (x + gap, y + gap), (x - width - gap, y + gap),
                                         (x + gap, y - height - 3 * gap), (x + gap, y + 3 * gap))]
    sides = []
    if avoid is not None:
        left, top, right, bottom = (int(round(v)) for v in avoid)
        sides = sorted((clamp(*spot) for spot in ((right + 16, y - height // 2), (left - width - 16, y - height // 2),
                                                  (x - width // 2, top - height - 16), (x - width // 2, bottom + 16))),
                       key=lambda spot: abs(spot[0] + width / 2 - x) + abs(spot[1] + height / 2 - y))
    for rest in ((others, ()) if others else ((),)):
        for spots, fits in ((corners, clear), (sides, clear), (corners, off_grip)):
            for spot in spots:
                if fits(*spot) and off(rest, *spot):
                    return spot
    return corners[0]

def _copy_cursor(on):
    """D1: the "+" cursor while a Ctrl-drag moves a copy. True when the application cursor was set or put back."""
    try:
        from .options_host import _qt
        QtCore, _, QtWidgets = _qt()
        if on:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.DragCopyCursor)
        else:
            QtWidgets.QApplication.restoreOverrideCursor()
        return True
    except Exception:  # noqa: BLE001 - no Qt (unit tests): the cursor is supplementary
        return False


def ctrl_drag_copy(dock):
    """Ctrl held as a handle drag starts: copy, not move (SpaceClaim Ctrl-drag, ISSUE-24; owner D1, BUG-3559).

    Pull switches Result to Copy face; Move ticks its copy option. Returns
    True when a copy option was set. The modifier is the press's own (``track_pointer``): a press sent to the
    view carries it without the application's keyboard state. The copy lasts this run only (``per_run_fields``).
    """
    try:
        from .options_host import _qt
        QtCore, _, QtWidgets = _qt()
        held = QtWidgets.QApplication.keyboardModifiers()
        pressed = _POINTER['modifiers'] if _POINTER['count'] else None
        if not (held & QtCore.Qt.ControlModifier or (pressed and pressed & QtCore.Qt.ControlModifier)):
            return False
        fields = getattr(dock, '_foamcad_fields', {})
        tool = getattr(dock, '_foamcad_tool_id', '')
        if tool == 'Pull' and 'result_policy' in fields:
            choice = fields['result_policy'][0]
            index = choice_box(choice).findText('Copy face')
            if index >= 0:
                choice_box(choice).setCurrentIndex(index)
                dock._foamcad_per_run = {'result_policy'}
                return True
        elif tool == 'Move' and 'copy' in fields and not fields['copy'][0].isHidden():
            fields['copy'][0].setChecked(True)
            return True
    except Exception:
        pass
    return False


def note_typed(dock, name):
    """D5 / BUG-3932: a value typed into an in-canvas box is the user's edit of field *name*, as in the panel. The
    spin box has no focus then, so the form would not see it: Enter and a click outside took it for a default."""
    note = getattr(dock, '_foamcad_note_edit', None)
    if note is not None and name:
        note(name)


_CANVAS_STYLE = """
QFrame#%(name)s { background-color: rgba(%(panel)s, 215); border: 1px solid rgba(%(border)s, 170);
                  border-radius: 4px; }
QLabel { color: %(text)s; background: transparent; }
QLineEdit { background-color: rgba(%(field)s, 130); color: %(value)s; border: 1px solid rgba(%(border)s, 110);
            border-radius: 2px; padding: 0px 2px; }
QLineEdit:focus { border: 1px solid %(focus)s; }
"""

_OVERLAY = None


def _overlay_class(QtWidgets):
    """The leader/letter overlay widget class, defined once; it holds its layer weakly (see ``_pill_filter``)."""
    global _OVERLAY
    if _OVERLAY is None:
        class CanvasOverlay(QtWidgets.QWidget):
            def paintEvent(self, _event):
                ref = getattr(self, 'layer_ref', None)
                layer = ref() if ref is not None else None
                if layer is not None:
                    layer.paint(self)
        _OVERLAY = CanvasOverlay
    return _OVERLAY


def _weak_call(obj, method):
    """A slot that calls ``obj.<method>()`` without keeping *obj* alive."""
    import weakref
    ref = weakref.ref(obj)

    def call(*_):
        target = ref()
        if target is not None:
            getattr(target, method)()
    return call


class _CanvasLabel:
    """One handle's in-canvas label (PLAN-024 2-B): caption, value box and unit, a Qt widget in the stock UI font.

    It is picked like any widget: dragged aside by its frame or caption (it stays where it is put, relative to its
    handle), and typed into like the panel field (D9: Enter commits, a click outside or Tab accepts, Esc closes, an
    invalid value is refused with the reason shown). ``layout_labels`` keeps it off every other label.
    """

    def __init__(self, layer, key, parent, QtCore, QtWidgets):
        self.layer, self.key, self.handle = layer, key, None
        self._QtCore = QtCore
        self._drag = None
        self._outside_filter = None
        self.shown = ''
        self.frame = QtWidgets.QFrame(parent)
        self.frame.setObjectName('FoamCADCanvasLabel_' + key)
        self.frame.setFont(QtWidgets.QApplication.font())
        from .canvas_theme import themed  # BUG-4633
        self.frame.setStyleSheet(themed(_CANVAS_STYLE, name=self.frame.objectName()))
        self.frame.setAttribute(QtCore.Qt.WA_NoMousePropagation, True)
        self.frame.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.frame.setCursor(QtCore.Qt.SizeAllCursor)
        row = QtWidgets.QHBoxLayout(self.frame)
        row.setContentsMargins(5, 2, 5, 2)
        row.setSpacing(4)
        self.caption = QtWidgets.QLabel('', self.frame)
        self.edit = QtWidgets.QLineEdit(self.frame)
        self.edit.setObjectName('FoamCADCanvasLabelValue_' + key)
        self.edit.setCursor(QtCore.Qt.IBeamCursor)
        self.edit.setFixedWidth(self.edit.fontMetrics().horizontalAdvance('-00000.000') + 10)
        self.caption.setBuddy(self.edit)
        self.units = QtWidgets.QLabel('', self.frame)
        for item in (self.caption, self.edit, self.units):
            row.addWidget(item)
        self._drag_filter = _pill_filter(QtCore, self, '_drag_event', self.frame)
        for item in (self.frame, self.caption, self.units):
            item.installEventFilter(self._drag_filter)
        self._key_filter = _pill_filter(QtCore, self, '_key_event', self.edit)
        self.edit.installEventFilter(self._key_filter)
        self.frame.hide()

    def pair(self):
        handle = self.handle
        return getattr(getattr(handle, 'dock', None), '_foamcad_fields', {}).get(getattr(handle, 'name', None))

    def update(self, caption, value, unit):
        self.caption.setText(caption + ':')
        self.units.setText(unit)
        from .options_host import _has_keyboard
        from . import number_box
        text = number_box.shown((self.pair() or (None,))[0], value)
        if not (_has_keyboard(self.edit) and self.pending()):
            self.edit.setText(text)
        self.shown = text
        self.frame.adjustSize()

    def pending(self):
        text = self.edit.text().strip()
        if text == self.shown:
            return False
        try:
            from . import number_box
            box = (self.pair() or (None,))[0]
            return abs(float(number_box.plain(box, text)) - float(number_box.plain(box, self.shown))) > 1e-12
        except (TypeError, ValueError):
            return bool(text)

    def apply(self):
        """Take the typed text into the field, as the panel field would; False, with the reason shown, if refused."""
        pair = self.pair()
        try:
            if pair is None:
                raise ValueError(tr('no active dimension'))
            widget, units = pair
            widget.setValue(typed_value(widget, units, self.edit.text().strip()))
            note_typed(self.handle.dock, self.handle.name)
            from . import number_box
            self.shown = number_box.shown(widget, widget.value())
            self.edit.setText(self.shown)
            self.edit.setToolTip('')
            dock = self.handle.dock
            if hasattr(dock, '_foamcad_request_preview'):
                dock._foamcad_request_preview()
            return True
        except (ValueError, TypeError, RuntimeError):
            message = refusal(*pair, self.edit.text().strip()) if pair else tr('no active dimension')
            self.edit.setToolTip(message)
            invalid = getattr(getattr(self.handle, 'dock', None), '_foamcad_set_invalid', None)
            if invalid is not None:
                invalid(message)
            return False

    def _key_event(self, event):
        QtCore = self._QtCore
        kind = event.type()
        if kind == QtCore.QEvent.KeyPress:
            key = event.key()
            if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                if self.pending() and not self.apply():
                    return True
                if self.edit.isModified():
                    note_typed(self.handle.dock, self.handle.name)  # the shown value typed again is typed too
                pill = getattr(self.layer.main, 'pill', None)
                if pill is not None:
                    pill.commit(enter=True)  # Enter commits one undo step, as in the pill and the panel
                return True
            if key == QtCore.Qt.Key_Escape:
                self.edit.setText(self.shown)
                pill = getattr(self.layer.main, 'pill', None)
                if pill is not None:
                    pill.escape()
                return True
            if key in (QtCore.Qt.Key_Tab, QtCore.Qt.Key_Backtab) and self.pending():
                self.apply()  # Tab only accepts the value
        elif kind == QtCore.QEvent.MouseButtonPress and not self.edit.hasFocus():
            # From a panel widget the press activates the view's window first, which gives the GL canvas the
            # keyboard and the box never sees FocusIn: claim it once the press is through.
            QtCore.QTimer.singleShot(0, _weak_call(self, 'claim'))
        elif kind == QtCore.QEvent.FocusIn:
            self._focused_at = time.monotonic()
            watch_outside_presses(self, True)
            if event.reason() == QtCore.Qt.MouseFocusReason:  # BUG-3569: typing replaces the value
                QtCore.QTimer.singleShot(0, self.edit.selectAll)
        elif kind == QtCore.QEvent.FocusOut:
            if left_for_another_program(QtCore, event):
                return False
            now = time.monotonic()
            if now - self._focused_at < .25 and now - self._reclaimed_at > 1.0 and self._view_took_focus():
                self._reclaimed_at = now
                # Focusing a widget in the 3D view's window re-activates that window, and the view then takes the
                # keyboard for its GL canvas (View3DInventor::focusInEvent). The click was for this box: take it
                # back once the window is active, as the second click of a person would.
                QtCore.QTimer.singleShot(0, _weak_call(self, 'refocus'))
                return False
            watch_outside_presses(self, False)
            if self.pending():
                self.apply()
        return False

    _focused_at = 0.0
    _reclaimed_at = 0.0

    def _view_took_focus(self):
        from .options_host import _qt
        focus = _qt()[2].QApplication.focusWidget()
        while focus is not None:
            if 'View3DInventor' in focus.metaObject().className():
                return True
            focus = focus.parentWidget()
        return False

    def claim(self):
        try:
            if not self.edit.hasFocus():
                self.refocus()
        except RuntimeError:
            pass

    def refocus(self):
        try:
            if self.frame.isVisible():
                self.edit.setFocus(self._QtCore.Qt.MouseFocusReason)
                self.edit.selectAll()
        except RuntimeError:
            pass

    def _outside_event(self, event):
        """D9 C06: a press anywhere outside the label (a panel label, the canvas) accepts the typed value."""
        if (event.type() == self._QtCore.QEvent.MouseButtonPress and self.pending()
                and not pressed_inside(self.frame, event)):
            self.apply()
        return False

    def _drag_event(self, event):
        QtCore = self._QtCore
        kind = event.type()
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            self._drag = (event.globalPosition().toPoint(), self.frame.pos())
            return True
        if kind == QtCore.QEvent.MouseMove and self._drag is not None:
            origin, start = self._drag
            self.frame.move(start + event.globalPosition().toPoint() - origin)
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and self._drag is not None:
            moved = self.frame.pos() != self._drag[1]
            self._drag = None
            if moved:
                self.layer.dragged(self)
            else:  # BUG-3824: a click on the caption goes to the value, not to the view under it
                self.refocus()
            return True
        return kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease,
                        QtCore.QEvent.MouseButtonDblClick)

    def close(self):
        watch_outside_presses(self, False)
        try:
            self.frame.hide()
            self.frame.deleteLater()
        except RuntimeError:
            pass


class CanvasLabels:
    """The in-canvas labels, leaders and handle letters of one parameter handle and its companions (PLAN-024 2-B).

    Replaces the Coin SoText2 labels (BUG-2808, 2810, 2811, 2883): the labels are Qt widgets over the 3D view, laid
    out in screen space (``layout_labels``) a minimum gap apart, clear of the value pill and of the arrows, on
    screen, each joined to its handle by a leader; the letters and leaders are painted by Qt on a mouse-transparent
    overlay.
    """

    def __init__(self, main):
        self.main = main
        self.entries = {}
        self.offsets = {}  # labels the user dragged aside: key -> offset from the anchor
        self.leaders = []
        self.letters = []
        self.parent = self.overlay = self.timer = None
        self._key = None
        self._anchors = {}
        try:
            from .options_host import _qt
            QtCore, _QtGui, QtWidgets = _qt()
            pill = getattr(main, 'pill', None)
            parent = pill.widget.parentWidget() if getattr(pill, 'widget', None) is not None else None
            if parent is None:
                return
            import weakref
            self._qt = (QtCore, QtWidgets)
            self.parent = parent
            self.overlay = _overlay_class(QtWidgets)(parent)
            self.overlay.setObjectName('FoamCADCanvasLabelLeaders')
            self.overlay.layer_ref = weakref.ref(self)
            self.overlay.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
            self.overlay.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
            self.overlay.hide()
            self.timer = QtCore.QTimer(self.overlay)
            self.timer.setInterval(60)
            self.timer.timeout.connect(_weak_call(self, 'tick'))
            self.timer.start()
        except Exception:  # noqa: BLE001 - no Qt view (offscreen tests): no labels
            self.parent = self.overlay = self.timer = None

    def handles(self):
        main = self.main
        if main is None or getattr(main, 'closed', True):
            return []
        return [h for h in [main] + list(getattr(main, 'companions', ()) or ())
                if not getattr(h, 'closed', False) and getattr(h, 'dragger', None) is not None]

    def screen(self, point):
        """View pixels (top-left origin, logical) of world *point*, or None."""
        try:
            x, y = self.main.view.getPointOnScreen(float(point.x), float(point.y), float(point.z))
            ratio = self.parent.devicePixelRatioF()
            return (float(x) / ratio, self.parent.height() - (float(y) + 1) / ratio)
        except Exception:  # noqa: BLE001 - a stub or closing view
            return None

    def _hide(self):
        for entry in self.entries.values():
            entry.frame.hide()
        self.leaders, self.letters = [], []
        if self.overlay is not None:
            self.overlay.hide()

    def refresh(self):
        if self.parent is None:
            return
        try:
            self._refresh()
        except RuntimeError:  # the view was closed under the labels
            self.parent = None

    def _refresh(self):
        QtCore, QtWidgets = self._qt
        handles = self.handles()
        pill = getattr(getattr(self.main, 'pill', None), 'widget', None)
        pill_shown = pill is not None and pill.isVisible()
        labelled = [h for h in handles if not (pill_shown and h is self.main)]  # D8 (BUG-3542): one value box
        keys = [h.name + ('_other' if getattr(h, 'mirror', False) else '') for h in labelled]
        for key in [k for k in self.entries if k not in keys]:
            self.entries.pop(key).close()
        anchors, letters, obstacles = [], [], []
        size = (self.parent.width(), self.parent.height())
        metrics = self.overlay.fontMetrics()
        for handle in handles:
            centre, tip = handle.arrow_points()
            anchor, at = self.screen(centre), self.screen(tip)
            if anchor is None or at is None:
                self._hide()
                return
            if handle in labelled:
                anchors.append(anchor)
            for k in (-1.2, -.6, .6, 1.2):
                p = self.screen(centre + handle.direction * (k * handle.scale))
                if p is not None:
                    obstacles.append((p[0] - 6, p[1] - 6, 12, 12))
            obstacles.append((anchor[0] - 6, anchor[1] - 6, 12, 12))
            letter = getattr(handle, 'letter', None) or ''
            w, h = metrics.horizontalAdvance(letter) + 6, metrics.height() + 2
            letters.append((at, letter))
            obstacles.append((at[0] - w / 2.0, at[1] - h / 2.0, w, h))
        if pill_shown:
            g = pill.geometry()
            obstacles.append((g.x(), g.y(), g.width(), g.height()))
        sizes, fixed = [], []
        for handle, key, anchor in zip(labelled, keys, anchors):
            entry = self.entries.get(key)
            if entry is None:
                entry = self.entries[key] = _CanvasLabel(self, key, self.parent, QtCore, QtWidgets)
            entry.handle = handle
            widget, units = handle.dock._foamcad_fields[handle.name]
            field = handle.fields[handle.name]
            caption = tr(field.label) + (tr(' (other side)') if getattr(handle, 'mirror', False) else '')
            unit = units.currentText() if units else {'angle': 'deg', 'number': ''}.get(field.kind, 'mm')
            entry.update(caption, widget.value(), unit)
            hint = entry.frame.sizeHint()
            sizes.append((hint.width(), hint.height()))
            if entry._drag is not None:
                fixed.append((entry.frame.x(), entry.frame.y()))
            elif key in self.offsets:
                fixed.append((anchor[0] + self.offsets[key][0], anchor[1] + self.offsets[key][1]))
            else:
                fixed.append(None)
        placed = layout_labels(anchors, sizes, size, obstacles, fixed)
        self.leaders = []
        self._anchors = {}
        for key, anchor, corner, (w, h) in zip(keys, anchors, placed, sizes):
            entry = self.entries[key]
            if entry._drag is None:
                entry.frame.setGeometry(int(round(corner[0])), int(round(corner[1])), w, h)
            entry.frame.show()
            entry.frame.raise_()
            self._anchors[key] = anchor
            g = entry.frame.geometry()
            self.leaders.append((anchor, leader_end(anchor, (g.x(), g.y(), g.width(), g.height()))))
        self.letters = letters
        self.overlay.setGeometry(0, 0, size[0], size[1])
        self.overlay.show()
        self.overlay.lower()
        self.overlay.update()
        if pill_shown:
            pill.raise_()

    def dragged(self, entry):
        """A label put down by the user keeps its place relative to its handle."""
        anchor = self._anchors.get(entry.key)
        if anchor is not None:
            self.offsets[entry.key] = (entry.frame.x() - anchor[0], entry.frame.y() - anchor[1])
        self.refresh()

    def paint(self, widget):
        from .options_host import _qt
        QtCore, QtGui, QtWidgets = _qt()
        painter = QtGui.QPainter(widget)
        try:
            painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
            from .canvas_theme import colours, light_theme  # BUG-4641: black leaders in the Light theme
            leader = [int(c) for c in colours(light_theme())["border"].split(",")]
            painter.setPen(QtGui.QPen(QtGui.QColor(*leader, 210), 1.2))
            for (ax, ay), (bx, by) in self.leaders:
                painter.drawLine(QtCore.QPointF(ax, ay), QtCore.QPointF(bx, by))
            font = QtGui.QFont(QtWidgets.QApplication.font())
            font.setBold(True)
            metrics = QtGui.QFontMetricsF(font)
            for (x, y), letter in self.letters:
                if not letter:
                    continue
                path = QtGui.QPainterPath()
                path.addText(QtCore.QPointF(x - metrics.horizontalAdvance(letter) / 2.0,
                                            y + metrics.ascent() / 2.0 - 1), font, letter)
                painter.strokePath(path, QtGui.QPen(QtGui.QColor(0, 0, 0, 220), 3.0))
                painter.fillPath(path, QtGui.QColor(255, 236, 64))
        finally:
            painter.end()

    def _state(self):
        try:
            camera = self.main.view.getCameraNode()
            camera_key = (tuple(camera.position.getValue()), tuple(camera.orientation.getValue().getValue()),
                          float(camera.height.getValue()) if hasattr(camera, 'height')
                          else float(camera.heightAngle.getValue()))
        except Exception:  # noqa: BLE001
            camera_key = None
        pill = getattr(getattr(self.main, 'pill', None), 'widget', None)
        try:
            pill_key = (pill.isVisible(), pill.x(), pill.y(), pill.width(), pill.height()) if pill is not None else None
            return camera_key, pill_key, (self.parent.width(), self.parent.height())
        except RuntimeError:
            return None

    def tick(self):
        """Follow the camera, the pill and the view size (Coin sensors run outside the interpreter lock)."""
        main = self.main
        if self.parent is None or main is None or getattr(main, 'closed', True):
            return
        if any(getattr(h, 'moving', False) for h in [main] + list(main.companions)):
            return  # the drag itself refreshes the labels
        key = self._state()
        if key is None or key == self._key:
            return
        if key[0] is None:
            return  # BUG-4194: the view is closing or closed; refreshing would call into the dead view
        camera_moved = self._key is None or key[0] != self._key[0] or key[2] != self._key[2]
        self._key = key
        if camera_moved:
            main.camera_moved()
        else:
            self.refresh()

    def close(self):
        for entry in self.entries.values():
            entry.close()
        self.entries = {}
        self.leaders, self.letters = [], []
        if self.timer is not None:
            try:
                self.timer.stop()
            except RuntimeError:
                pass
            self.timer = None
        if self.overlay is not None:
            try:
                self.overlay.hide()
                self.overlay.deleteLater()
            except RuntimeError:
                pass
            self.overlay = None
        self.parent = None
        self.main = None


class ParameterHandle:
    def __init__(self, dock, fields):
        from pivy import coin
        import FoamApp
        import FoamGui
        from .options_host import _qt
        _, _, QtWidgets = _qt()
        self.coin = coin
        self.dock = dock
        self.fields = {f.name: f for f in dimensions(fields)}
        self.view = FoamGui.activeDocument().activeView()
        self.pill = FloatingDimensionPill(self)
        self.layer = CanvasLabels(self)  # PLAN-024 2-B: Qt labels, leaders and letters over the view
        track_pointer()
        self.root = self.view.getSceneGraph()
        camera = self.view.getCameraNode()
        self.scale = handle_world_scale(camera, _PARAMETER_HANDLE_FRACTION)  # A1-08: perspective too
        self.group = None
        self.dragger = None
        self.closed = False
        self.moving = False
        self.position = FoamApp.Vector()
        self.normal = FoamApp.Vector(0, 0, 1)
        self.local_rotation = FoamApp.Rotation()
        self.parent_rotation = FoamApp.Rotation()
        self.support_axes = None
        self.edited_object = None  # BUG-3544: the pill keeps clear of this body on screen
        selected = FoamGui.Selection.getSelectionEx()
        if selected:
            entry = selected[0]
            obj = entry.Object
            self.edited_object = obj
            global_placement = world_placement(obj)
            self.local_rotation = global_placement.Rotation
            self.parent_rotation = frame_placement(obj).Rotation
            shape = getattr(obj, 'Shape', None)
            # Shape already includes the object's placement, but not ancestors.
            parent = frame_placement(obj)
            sub = None
            names = []
            if shape is not None and not shape.isNull():
                # Read subshapes in the object's Shape frame explicitly. Selection
                # wrappers may already include ancestor transforms for assemblies.
                # The handle sits on the pick, not the body centre (TD-L6-010).
                from foamcad.cad.pick_anchor import face_normal_at, pick_anchor
                names, picked = selection_pick(entry)
                self.position, sub = pick_anchor(
                    shape, names[0] if names else '',
                    parent.inverse().multVec(picked[0]) if picked else None,
                    near=face_under(obj, picked[0]) if picked and not names else '', walk=False)
            if sub is not None:
                if sub.ShapeType == 'Face':
                    self.support_axes = face_attachment_axes(sub)
                    self.normal = face_normal_at(sub, self.position)
                elif sub.ShapeType == 'Edge':
                    # BUG-4629: out of the corner along the faces' bisector, the way a round or chamfer grows;
                    # M7 O2: a face's normal when the bisector would lie along the edge on screen (iso view).
                    from foamcad.cad.pick_anchor import edge_handle_direction
                    view = self._view_direction()
                    if view is not None:
                        view = parent.inverse().Rotation.multVec(view)
                    self.normal = edge_handle_direction(shape, sub, self.position, view) or self.normal
            elif shape is not None and getattr(dock, '_foamcad_tool_id', '') in _SKIN_TOOLS and shape.Faces:
                # BUG-5171: a surface picked whole goes along its own first face's normal, not up
                from foamcad.cad.pick_anchor import face_normal_at
                self.normal = face_normal_at(shape.Faces[0], self.position)
            self.position = parent.multVec(self.position)
            self._shape_parent = parent  # BUG-4263: a typed Hole centre is in this Shape frame
            if sub is not None and sub.ShapeType == 'Face':
                self._picked_face = sub  # BUG-4631: a round face's radius may slide to its silhouette
            self.normal = parent.Rotation.multVec(self.normal)
            if sub is not None and sub.ShapeType == 'Face' and getattr(dock, '_foamcad_tool_id', '') == 'Pull':
                from foamcad.direct.pull_result import _sketch_normal
                self.normal = _sketch_normal(obj) or self.normal  # BUG-5131: where the Pull goes, however it was drawn
            if self.support_axes is not None:
                self.support_axes = tuple(
                    parent.Rotation.multVec(axis) for axis in self.support_axes
                )
            # A datum picked whole is moved along its own frame, not the pick point (D7).
            self._datum_obj = None
            if (getattr(dock, '_foamcad_tool_id', '') in _DATUM_TOOLS and is_datum_like(obj)
                    and (not names or dock._foamcad_tool_id == 'Datum Edit')):
                self._datum_obj = obj
                self._apply_datum_frame()
        if getattr(dock, '_foamcad_tool_id', '') in _DATUM_TOOLS and not isinstance(self, _CompanionHandle):
            # A datum plane is drawn over a wide area around its origin, where its
            # own handle sits; picked first, it swallowed every press on the arrow.
            self._muted_picks = mute_picks(
                coin, [e.Object for e in selected if is_datum_like(e.Object)])
        self._cfd_box = _cfd_box(dock, selected)
        if self.normal.Length < 1e-9:
            self.normal = FoamApp.Vector(0, 0, 1)
        self.normal.normalize()
        # BUG-2645: made in the container they go into; made in the dock and moved there, the chooser's popup list
        # (polished by addItem) was polished again against the window's style sheet
        self.chooser = QtWidgets.QComboBox(dock.widget())
        self.chooser.setAccessibleName('Dimension to drag')
        self.chooser.setObjectName('FoamCADHandleChooser')  # W7-X1: ui_state names it; input_pointer picks it
        for field in self.fields.values():
            self.chooser.addItem(tr("Drag: {label}").format(label=tr(field.label)), field.name)
        dock.widget().layout().insertWidget(0, self.chooser)
        self.oblique_button = QtWidgets.QPushButton(tr('Switch to Oblique View'), dock.widget())
        self.oblique_button.setToolTip(tr("Handle axis points toward the camera. Switch to isometric view for "
                                          "clear dragging."))
        self.oblique_button.setVisible(False)
        def _set_oblique():
            # viewIsometric animates the camera, so the axis is still end-on
            # when it returns; re-check as the camera settles or the button
            # stays up over a handle that is already usable (LIVE-006).
            try:
                from .options_host import _qt
                QtCore = _qt()[0]
                self.view.viewIsometric()  # BUG-4927: the handle's own view, not a second one in front
                self.rebuild()
                for delay in (250, 600, 1200):
                    QtCore.QTimer.singleShot(delay, self.refresh_oblique)
            except Exception:
                pass
        self.oblique_button.clicked.connect(_set_oblique)
        dock.widget().layout().insertWidget(1, self.oblique_button)
        self.chooser.currentIndexChanged.connect(self.rebuild)
        cfd_choices = ('up_axis', 'shape', 'clearance_mode') if self._cfd_box else ()
        datum_choices = ('hinge', 'reference', 'mode') if self._is_datum_tool() else ()
        side_choices = ('end_condition',) + (('mode',) if getattr(dock, '_foamcad_tool_id', '') == 'Pull' else ())
        for key in ('axis', 'flow_axis', 'plane', 'direction') + cfd_choices + datum_choices + side_choices:
            axis_pair = dock._foamcad_fields.get(key)
            if axis_pair and hasattr(axis_pair[0], 'currentIndexChanged'):
                axis_pair[0].currentIndexChanged.connect(self.rebuild)
        for key in ('direction_ref', 'flow_ref'):
            reference_pair = dock._foamcad_fields.get(key)
            signal = reference_signal(reference_pair[0]) if reference_pair else None
            if signal is not None:
                signal.connect(self.rebuild)  # the arrow and preview turn when the reference is picked or cleared
        for key in ('reverse_flow', 'uniform', 'symmetric', 'reverse'):
            check_pair = dock._foamcad_fields.get(key)
            if check_pair and hasattr(check_pair[0], 'toggled'):
                check_pair[0].toggled.connect(self.rebuild)
        flip = dock._foamcad_fields.get('reversed')
        if flip and hasattr(flip[0], 'toggled'):
            flip[0].toggled.connect(self._reversed_changed)  # Pad/Pocket: the arrow turns with Reverse
        centre = dock._foamcad_fields.get(CENTRE_FIELDS.get(getattr(dock, '_foamcad_tool_id', ''), ''))
        if centre and getattr(centre[0], '_foamcad_parts', None) and hasattr(centre[0], 'valueChanged'):
            centre[0].valueChanged.connect(self._centre_changed)  # BUG-4263: the handle follows a typed centre
            for key in HOLE_CENTRE_INPUTS:  # BUG-4418: ... and the Centre choice, the face, the edges
                widget = (dock._foamcad_fields.get(key) or (None,))[0]
                for signal in ('currentIndexChanged', 'textChanged', 'valueChanged'):
                    if hasattr(widget, signal):
                        getattr(widget, signal).connect(self._centre_changed)
                        break
        for name in self.fields:
            widget, units = dock._foamcad_fields[name]
            widget.valueChanged.connect(self.sync)
            if units:
                # N9-12: currentIndexChanged fires before the host's
                # convert-on-unit-change slot, so sync read the old number with the
                # new unit; currentTextChanged is connected after it.
                units.currentTextChanged.connect(self.sync)
        self.rebuild()

    _datum_obj = None
    _datum_frame = None
    _unhinged_position = None
    #: BUG-4327: no dimension of the form is on screen, so there is no handle, box or chooser.
    parked = False

    def _apply_on_screen(self):
        """BUG-4327: offer only the dimensions the form shows (row shown, group open: ``fields_on_screen``). Their
        chooser items are enabled, the others disabled, and the current one moves to a shown one without a signal.
        True when one is shown."""
        model = self.chooser.model()
        on_screen = getattr(self.dock, '_foamcad_fields_on_screen', None)
        shown = None
        if callable(on_screen):
            try:
                shown = on_screen()
            except Exception:  # noqa: BLE001 - a form being torn down: keep the items as they are
                shown = None
        if shown is not None:
            # BUG-5184: a value the tool takes from a pick (greyed) has no arrow
            taken = getattr(self.dock, '_foamcad_taken', ())
            for index in range(self.chooser.count()):
                name = self.chooser.itemData(index)
                model.item(index).setEnabled(name in shown and name not in taken)
        current = self.chooser.currentIndex()
        if current >= 0 and model.item(current).isEnabled():
            return True
        other = next((i for i in range(self.chooser.count()) if model.item(i).isEnabled()), None)
        if other is None:
            return False
        blocked = self.chooser.blockSignals(True)
        self.chooser.setCurrentIndex(other)
        self.chooser.blockSignals(blocked)
        return True

    def _offered(self):
        """The dimensions the chooser offers now (enabled items)."""
        model = self.chooser.model()
        return {self.chooser.itemData(i) for i in range(self.chooser.count()) if model.item(i).isEnabled()}

    def refresh_available(self, before=None):
        """BUG-4327: a field was shown or hidden, or a group opened or closed: the handle moves to a shown
        dimension, parks when none is shown, and comes back when one is.
        BUG-4353: a dimension the change has just put on screen (Sweep's Thin wall ticked: Wall thickness) takes the
        handle, as the field the user has just turned on; before, the handle stayed on Helix pitch. ``before``: what
        was offered before the change (``set_available`` enables its item first). Not mid-drag: the dragged
        dimension keeps the handle while its value shows or hides another."""
        if self.closed:
            return
        before = self._offered() if before is None else before
        name = self.chooser.currentData()
        if not self._apply_on_screen():
            self.rebuild()
            return
        model = self.chooser.model()
        revealed = next((i for i in range(self.chooser.count())
                         if model.item(i).isEnabled() and self.chooser.itemData(i) not in before), None)
        if (revealed is not None and revealed != self.chooser.currentIndex() and not self.moving
                and not self._first_revealed_holds(revealed)):
            blocked = self.chooser.blockSignals(True)
            self.chooser.setCurrentIndex(revealed)
            self.chooser.blockSignals(blocked)
        if revealed is not None:
            self._note_revealed(self.chooser.itemData(revealed))
        if self.parked or self.chooser.currentData() != name:
            self.rebuild()

    #: BUG-4608: the dimensions shown by the change being handled now (one event-loop turn)
    _revealed_now = frozenset()

    def _first_revealed_holds(self, index):
        """BUG-4608: one change that shows several dimensions field by field (Fillet Constant -> Variable shows
        Start radius, then End radius; back to Constant, Radius, then Vertex setback) gives the handle to the
        first of them in the form, the primary one, not to the last shown."""
        current = self.chooser.currentIndex()
        return self.chooser.currentData() in self._revealed_now and 0 <= current < index

    def _note_revealed(self, name):
        if not self._revealed_now:
            from .options_host import _qt
            _qt()[0].QTimer.singleShot(0, self._forget_revealed)
        self._revealed_now = self._revealed_now | {name}

    def _forget_revealed(self):
        self._revealed_now = frozenset()

    def _is_datum_tool(self):
        return getattr(self.dock, '_foamcad_tool_id', '') in _DATUM_TOOLS

    def _apply_datum_frame(self):
        """Put the handle on the datum's world pose: origin, normal = local Z, axes = local X, Y, Z."""
        import FoamApp
        origin, fx, fy, fz = datum_handle_frame(world_placement(self._datum_obj), FoamApp.Vector)
        self.position = FoamApp.Vector(origin)
        self.support_axes = (FoamApp.Vector(fx), FoamApp.Vector(fy), FoamApp.Vector(fz))
        self.normal = FoamApp.Vector(fz)
        self._datum_frame = (self.position, fx, fy, fz)

    def _attached_to_pick(self):
        """False when the Datum panel's Attach to is World/empty, so the pick is not its frame."""
        pair = self.dock._foamcad_fields.get('reference')
        return pair is None or _choice_text(pair).strip().lower() not in ('', 'world')

    def _hinge_axis(self, field):
        """``(point, direction)`` of the hinge an angle field rotates about, or None.

        Datum Edit: its Hinge choice. Datum: the straight edge or line among
        the Attach to references, in Angle mode only. The 'rotation' field is
        a spin about a local axis and never uses it.
        """
        import FoamApp
        if (not self._is_datum_tool() or field.kind != 'angle'
                or self.name != 'angle'):
            return None
        tool = self.dock._foamcad_tool_id
        fields = self.dock._foamcad_fields
        doc = FoamApp.ActiveDocument
        frame = self._datum_frame or (self._unhinged_position or self.position,
                                      FoamApp.Vector(1, 0, 0), FoamApp.Vector(0, 1, 0),
                                      FoamApp.Vector(0, 0, 1))
        if tool == 'Datum Edit':
            text = _choice_text(fields.get('hinge'))
            return resolve_hinge(doc, text, self._datum_obj, frame) if text else None
        if not _choice_text(fields.get('mode')).strip().lower().startswith('angle'):
            return None
        # W7-X35: since A2-02 the picks are in the References field ("Box.Face6, Box.Edge3"); Attach to only says
        # "Picked references" or World, so the ring found no hinge there and sat on the face's centre.
        picks = fields.get('references')
        text = picks[0].text() if picks and callable(getattr(picks[0], 'text', None)) else ''
        items = [part for part in str(text or '').split(',') if part.strip()]
        for item in items or _choice_text(fields.get('reference')).split(' + '):
            found = resolve_hinge(doc, item.strip(), self._datum_obj, frame) if item.strip() else None
            if found is not None:
                return found
        return None

    def set_available(self, name, visible):
        index = self.chooser.findData(name)
        if index < 0:
            return
        before = self._offered()  # BUG-4353: a dimension shown now takes the handle (refresh_available)
        item = self.chooser.model().item(index)
        item.setEnabled(visible)
        if not visible and self.chooser.currentIndex() == index:
            for other in range(self.chooser.count()):
                if self.chooser.model().item(other).isEnabled():
                    self.chooser.setCurrentIndex(other)
                    break
        elif visible and not self.chooser.model().item(self.chooser.currentIndex()).isEnabled():
            # The current dimension was hidden while no other was available
            # (Fillet's Variable hides Radius before showing Start/End).
            self.chooser.setCurrentIndex(index)
        if getattr(self.dock, '_foamcad_tool_id', '') == 'Refinement Volume' and not self._rebuild_pending:
            # Every available side has its own handle; one rebuild per burst.
            from .options_host import _qt
            self._rebuild_pending = True
            _qt()[0].QTimer.singleShot(0, self._deferred_rebuild)
        self.refresh_available(before)

    _rebuild_pending = False
    #: Refinement Volume's extra per-side handles (_CompanionHandle).
    companions = ()

    def _deferred_rebuild(self):
        self._rebuild_pending = False
        self.rebuild()

    def _build_companions(self):
        """One handle per other available side, each dragging its own field."""
        built = []
        for index in range(self.chooser.count()):
            name = self.chooser.itemData(index)
            if name == self.name or not self.chooser.model().item(index).isEnabled():
                continue
            if self._cfd_frame_for(name) is None:
                continue
            built.append(_CompanionHandle(self, name))
        self.companions = tuple(built)

    def _cfd_frame_for(self, name):
        current, self.name = self.name, name
        try:
            return self._cfd_frame()
        finally:
            self.name = current

    def end_on(self):
        """True when the drag axis points at the camera, so the handle is a dot."""
        import FoamApp
        direction = getattr(self, 'direction', None)
        if direction is None:
            return False
        try:
            view = self.view  # BUG-4920: the handle's own view, not the one in front
            if not hasattr(view, 'getViewDirection'):
                return False
            normal = FoamApp.Vector(direction)
            if normal.Length <= 1e-6:
                return False
            normal.normalize()
            return abs(normal.dot(view.getViewDirection())) > 0.92
        except Exception:
            return False

    def sync_pickable(self):
        """W7-X35: a linear handle seen end-on is a dot over the point the tool works at (an underlay's centre,
        where its scale picks go); it cannot be dragged along its axis from there, so it does not take the
        press from the picks under it. A ring (angle) faces the camera then and stays pickable."""
        style = getattr(self, 'pick_style', None)
        if style is None or self.closed:
            return
        end_on = self.fields[self.name].kind != 'angle' and self.end_on()
        style.style = self.coin.SoPickStyle.UNPICKABLE if end_on else self.coin.SoPickStyle.SHAPE_ON_TOP

    def _drawn_axis(self, direction, kind):
        """The handle's drawn axis: *direction*; an angle ring's turned toward the camera (BUG-3715)."""
        axis = (direction.x, direction.y, direction.z)
        if kind != 'angle':
            return axis
        try:
            return facing_disc_normal(axis, tuple(self.view.getViewDirection()))  # BUG-4920: its own view
        except Exception:  # noqa: BLE001 - no view: the hinge as it is
            return axis

    def reorient(self):
        """BUG-3715: after a camera move, an angle ring that would be seen edge-on turns toward the camera again
        (never mid-drag: the disc's plane is the drag's)."""
        if (self.closed or self.moving or getattr(self, 'axis_transform', None) is None
                or self.fields[self.name].kind != 'angle' or getattr(self, 'direction', None) is None):
            return
        c = self.coin
        self.axis_transform.rotation = c.SbRotation(c.SbVec3f(0, 0, 1),
                                                    c.SbVec3f(*self._drawn_axis(self.direction, 'angle')))

    def refresh_oblique(self):
        """Show the affordance only while the axis is actually end-on (LIVE-006)."""
        self.sync_pickable()
        button = getattr(self, 'oblique_button', None)
        if button is None or getattr(self, 'closed', False):
            return
        try:
            button.setVisible(self.end_on())
        except RuntimeError:
            pass

    def rebuild(self, *_):
        if self.closed:
            return
        from .options_host import _qt
        _, _, _ = _qt()
        import FoamApp
        c = self.coin
        self.remove()
        if not isinstance(self, _CompanionHandle):  # a companion drags one fixed field and has no chooser
            self.parked = not self._apply_on_screen()
            self.chooser.setVisible(not self.parked)
        self.name = self.chooser.currentData()
        if self.parked:
            # BUG-4327: Sweep armed showed a "Helix pitch" box and handle while Helix was collapsed
            return
        field = self.fields[self.name]
        if self._datum_obj is not None:
            try:  # re-read: an applied edit moved the datum
                self._apply_datum_frame()
            except Exception:  # noqa: BLE001 - datum deleted: keep the last frame
                pass
        elif self._unhinged_position is not None:
            self.position = self._unhinged_position
        self._unhinged_position = None
        datum_frame_pick = self._datum_obj is not None and self._attached_to_pick()
        # From the field's metadata (BUG-070); enclosure padding (IB-13) grows
        # outward from its face.
        axis = field_axis(field)
        direction = FoamApp.Vector(*axis) if axis else self.normal
        if axis:
            rotation = self.parent_rotation if self.name.startswith('position_') else self.local_rotation
            direction = rotation.multVec(direction)
        # Explicit axis option drives rotations/revolves rather than an inferred normal.
        pair = self.dock._foamcad_fields.get('axis')
        if pair and (field.kind == 'angle' or self.name in ('spacing', 'offset')):
            axis_name = choice_box(pair[0]).currentText()
            plane_pair = self.dock._foamcad_fields.get('plane')
            plane_name = choice_box(plane_pair[0]).currentText() if plane_pair else None
            if self.dock._foamcad_tool_id in _DATUM_TOOLS:
                datum_plane = (plane_name if plane_name in _DATUM_BASES and not datum_frame_pick
                               else None)
                direction = datum_axis_direction(
                    axis_name,
                    plane=datum_plane,
                    rotation=self.local_rotation if datum_plane is None else None,
                    vector_type=FoamApp.Vector,
                    basis=self.support_axes if datum_plane is None else None,
                )
            else:
                vector = direction_vector(pair[0])  # BUG-2591: a direction field (+X ... -Z, Picked, Flip)
                direction = FoamApp.Vector(*(vector or _AXIS.get(axis_name, _AXIS['Z'])))
            if self.dock._foamcad_tool_id == 'Move':
                direction = self.parent_rotation.multVec(direction)
        flow = self.dock._foamcad_fields.get('flow_axis')
        if flow and self.name in ('upstream', 'downstream', 'side'):
            value = choice_box(flow[0]).currentText()
            vector = {'x': (1,0,0), 'y': (0,1,0), 'z': (0,0,1)}[value[-1]]
            sign = (-1 if value.startswith('-') else 1) * (-1 if self.name == 'upstream' else 1)
            direction = FoamApp.Vector(*(sign * v for v in vector))
            if self.name == 'side':
                direction = FoamApp.Vector(*( (0,1,0) if value[-1] == 'x' else (1,0,0)))
        plane = self.dock._foamcad_fields.get('plane')
        if plane and self.name == 'offset':
            plane_name = choice_box(plane[0]).currentText()
            direction = datum_axis_direction(
                'Z', plane=plane_name, vector_type=FoamApp.Vector
            ) if plane_name in _DATUM_BASES and not datum_frame_pick else self.normal
        hinge = self._hinge_axis(field)
        if hinge is not None:  # the ring turns about the hinge, centred nearest the datum
            self._unhinged_position = self.position
            self.position = FoamApp.Vector(*nearest_point_on_line(self.position, hinge[0], hinge[1]))
            direction = FoamApp.Vector(*hinge[1])
        chosen = self._pull_direction()
        if chosen is not None:
            direction = chosen
        cfd = self._cfd_frame()
        if cfd is not None:  # on the face or wall the value moves (ISSUE-26)
            self.position = FoamApp.Vector(*cfd[0])
            direction = FoamApp.Vector(*cfd[1])
        extrude = self._extrude_direction()
        if extrude is not None:  # BUG-2812: Pad/Pocket sizes drag along the extrusion, not in the profile plane
            direction = extrude
        dent = self.dock._foamcad_fields.get('reverse')
        if self.name == 'height' and getattr(self.dock, '_foamcad_tool_id', '') == 'Dome' and dent and dent[0].isChecked():
            direction = -direction  # BUG-5149: a dent is dragged into the part
        self.side, self.share = self._side()
        if self.side < 0:  # the other side's handle (BUG-2812, BUG-2882)
            direction = -direction
        if field.kind != 'angle':
            if cfd is None:
                direction = self._silhouette(direction)
            self.scale = self._readable_scale(direction)

        self.direction = direction
        self._mark_anchor(field)
        self.refresh_oblique()

        self.group = c.SoSeparator()
        axis_group = c.SoAnnotation()
        # BUG-2608: the handle is drawn over the model (SoAnnotation), so it must be picked over it too; a body
        # (or one hidden under the preview, A1-06) between the camera and a handle took the press away from it.
        self.pick_style = on_top_pick_style(c)
        axis_group.addChild(self.pick_style)
        model = c.SoLightModel()
        model.model = c.SoLightModel.BASE_COLOR
        axis_group.addChild(model)
        handle_color = (0.95, 0.65, 0.12) if field.kind == 'angle' else (0.12, 0.82, 0.92)
        material = c.SoMaterial()
        material.diffuseColor.setValue(*handle_color)
        material.emissiveColor.setValue(*(component * .3 for component in handle_color))
        material.transparency.setValue(0.0)
        material.setOverride(True)
        axis_group.addChild(material)
        transform = c.SoTransform()
        transform.translation = (self.position.x, self.position.y, self.position.z)
        transform.scaleFactor = (self.scale, self.scale, self.scale)
        transform.rotation = c.SbRotation(c.SbVec3f(*( (0,0,1) if field.kind == 'angle' else (1,0,0))),
                                          c.SbVec3f(*self._drawn_axis(direction, field.kind)))
        axis_group.addChild(transform)
        self.axis_transform = transform
        self.dragger = c.SoRotateDiscDragger() if field.kind == 'angle' else c.SoTranslate1Dragger()
        self.heads = single_head(c, self.dragger) if field.kind != 'angle' else ()  # BUG-3543, BUG-4101
        axis_group.addChild(self.dragger)
        self.group.addChild(axis_group)
        # BUG-3228: first in the scene, so a press on the handle is the handle's before an edit mode's event
        # callback (the viewer's, near the front) sees it; the Sketcher took the arrow press for the start of a
        # box selection, which the next click on empty canvas finished (or it took the drag's release)
        self.root.insertChild(self.group, 0)
        self.sync_pickable()
        self.bind()
        if not isinstance(self, _CompanionHandle):
            if ((self._cfd_box is not None
                 and getattr(self.dock, '_foamcad_tool_id', '') == 'Refinement Volume')
                    or getattr(self.dock, '_foamcad_frame', None) is not None):
                self._build_companions()
            else:
                self._build_side_companions()
            self._mark_handles()
        self.sync()
        if hasattr(self, 'pill') and self.pill is not None:
            self.pill.set_label(tr(field.label))
            units = self.dock._foamcad_fields.get(self.name, (None, None))[1]
            unit_text = units.currentText() if units else {'angle': 'deg', 'number': ''}.get(field.kind, 'mm')
            self.pill.set_units(unit_text)
            val = self.dock._foamcad_fields[self.name][0].value()
            self.pill.set_initial_value(val)
            self.pill.set_value(val)
            self.pill.show()
            self.pill.update_position(self.shown_point if self.shown_point is not None else self.handle_point())

    def _pull_direction(self):
        """Pull's chosen Direction as the arrow axis (ISSUE-24), or None for the face normal.

        Signed to the face's outside exactly as the facade signs it
        (``pull_result._pull_vector``), so the dragged distance is the one applied.
        """
        import FoamApp
        pair = self.dock._foamcad_fields.get('direction')
        if getattr(self, 'name', None) != getattr(self.dock, '_foamcad_pull_size', 'distance') or pair is None:
            return None
        if getattr(self.dock, '_foamcad_tool_id', '') == 'Move':
            # BUG-3671: Move Face's chosen direction, unsigned: the facade moves every face that way by Distance
            vector = getattr(self.dock, '_foamcad_move_directions', {}).get(choice_box(pair[0]).currentText())
            return None if vector is None else FoamApp.Vector(*vector)
        if getattr(self.dock, '_foamcad_tool_id', '') != 'Pull':
            return None
        curve = getattr(self.dock, '_foamcad_pull_vector', None)
        if curve is not None:  # M7 O1: an open curve's Pull drags along its sweep direction, signed as applied
            return FoamApp.Vector(*curve())
        text = choice_box(pair[0]).currentText()
        if text in ('X', 'Y', 'Z'):
            vector = FoamApp.Vector(*_AXIS[text])
        elif text == 'Reference':
            ref = self.dock._foamcad_fields.get('direction_ref')
            try:
                from foamcad.direct.pull_result import resolve_direction
                vector = resolve_direction(FoamApp.ActiveDocument, ref[0].text().strip())
            except Exception:
                return None
        else:
            return None
        if vector is None or abs(vector.dot(self.normal)) < 1e-6:
            return None
        return vector if vector.dot(self.normal) > 0 else -vector

    def _side_values(self):
        values = {}
        for key in ('end_condition', 'mode'):
            pair = self.dock._foamcad_fields.get(key)
            if pair:
                values[key] = choice_box(pair[0]).currentText()
        pair = self.dock._foamcad_fields.get('symmetric')
        if pair and hasattr(pair[0], 'isChecked'):
            values['symmetric'] = bool(pair[0].isChecked())
        values['size'] = getattr(self.dock, '_foamcad_pull_size', 'distance')  # PLAN-037: Pull edge, Action Surface
        return values

    def _sides(self):
        """``handle_sides`` for the open tool and its End / Both sides choices."""
        return handle_sides(getattr(self.dock, '_foamcad_tool_id', ''), self._side_values())

    def _side(self):
        """``(sign, share)`` of this handle: its entry in ``_sides``, else one side at the whole value."""
        return next(((sign, share) for name, sign, share in self._sides() if name == self.name), (1, 1.0))

    def _extrude_direction(self):
        """Pad/Pocket size fields: the extrusion direction (profile normal or the chosen axis, Reverse applied)."""
        import FoamApp
        tool = getattr(self.dock, '_foamcad_tool_id', '')
        if self.name not in _EXTRUDE_SIZES.get(tool, ()):
            return None
        fields = self.dock._foamcad_fields
        text = choice_box(fields['direction'][0]).currentText() if 'direction' in fields else ''
        axis = text.lstrip('+-').upper()
        if axis in _AXIS:
            vector = FoamApp.Vector(*_AXIS[axis]) * (-1 if text.startswith('-') else 1)
        else:  # the profile normal (a reference direction also starts from it)
            vector = self.local_rotation.multVec(FoamApp.Vector(0, 0, 1))
        flip = fields.get('reversed')
        if flip is not None and flip[0].isChecked():
            vector = -vector
        return -vector if tool == 'Pocket' else vector

    def _build_side_companions(self):
        """A handle on the other side of a two-sided Pad, Pocket or Pull (BUG-2812, BUG-2882)."""
        sides = self._sides()
        if len(sides) < 2 or not any(name == self.name for name, _sign, _share in sides):
            return
        mine = self._side()
        built, seen = [], False
        for name, sign, share in sides:
            if name == self.name and (sign, share) == mine and not seen:
                seen = True
                continue
            if name not in self.fields:
                continue
            built.append(_CompanionHandle(self, name, sign, share, mirror=name == self.name))
        self.companions = tuple(built)

    def _mark_handles(self):
        """A distinct letter per handle (BUG-2883) and arrows pushed apart where two point away (BUG-2808)."""
        handles = [self] + list(self.companions)
        order = list(self.fields)
        ranked = sorted(handles, key=lambda h: (order.index(h.name) if h.name in order else len(order),
                                                bool(getattr(h, 'mirror', False))))
        letters = handle_letters([(h.fields[h.name].label, bool(getattr(h, 'mirror', False))) for h in ranked])
        for handle, letter in zip(ranked, letters):
            handle.letter = letter
        for handle in handles:  # BUG-4631: every linear arrow starts at its anchor on the surface, pointing out
            handle.arrow_gap = 0.0 if handle.fields[handle.name].kind == 'angle' else ARROW_GAP

    def _reversed_changed(self, *_):
        if self.moving or any(getattr(c, 'moving', False) for c in self.companions):
            self._rebuild_after_drag = True  # flip_through_zero ticks Reverse mid-drag; turn the arrow at release
        else:
            self.rebuild()

    _shape_parent = None
    _picked_face = None

    def _view_direction(self):
        import FoamApp
        try:
            return FoamApp.Vector(*tuple(self.view.getViewDirection())[:3])
        except Exception:  # noqa: BLE001 - a stub or closing view: no view direction
            return None

    def _readable_scale(self, direction):
        """BUG-4631: the view-height size, longer when the arrow points into the screen, so it never reads as a stub."""
        base = handle_world_scale(self.view.getCameraNode(), _PARAMETER_HANDLE_FRACTION)
        view = self._view_direction()
        return base if view is None else readable_scale(base, direction, view)

    def _silhouette(self, direction):
        """BUG-4631: a radius dragged on a round face's front points at the camera; it moves to the face's
        silhouette at the pick's height, where the same radial drag reads at full length. Returns the direction."""
        face, parent, view = self._picked_face, self._shape_parent, self._view_direction()
        if face is None or parent is None or view is None or isinstance(self, _CompanionHandle):
            return direction
        normal = type(direction)(self.normal)
        if direction.Length < 1e-12 or abs(direction.dot(normal)) < .999 * direction.Length * normal.Length:
            return direction  # the drag is not along the face normal (an axis, a datum, an extrusion)
        from foamcad.cad.pick_anchor import silhouette_point
        inverse = parent.inverse()
        try:
            slid = silhouette_point(face, inverse.multVec(self.position), inverse.Rotation.multVec(view))
        except Exception:  # noqa: BLE001 - OCCT refuses the point: the handle stays on the pick
            slid = None
        if slid is None:
            return direction
        sign = 1 if direction.dot(normal) > 0 else -1
        self.position, self.normal = parent.multVec(slid[0]), parent.Rotation.multVec(slid[1])
        return self.normal * sign

    def _centre_changed(self, *_):
        """BUG-4263: the Hole centre typed (or picked again) in X/Y/Z moves the handle there; before, it stayed
        on the first pick while the preview and the commit used the typed centre."""
        if self.closed or self.moving:
            return
        fields = self.dock._foamcad_fields
        pair = fields.get(CENTRE_FIELDS.get(getattr(self.dock, '_foamcad_tool_id', ''), ''))
        if pair is None:
            return
        import FoamApp
        choice = _choice_text(fields.get('centre'))
        typed = FoamApp.Vector(*(float(spin.value()) for spin in pair[0]._foamcad_parts))
        frame = self._shape_parent
        face = edges = None
        if not follows_typed_centre(choice):  # BUG-4418: Face centre / From edges, where the preview puts it
            face, frame = hole_element(_field_text(fields.get('face')))
            edges = tuple(hole_element(_field_text(fields.get(key)))[0] for key in ('edge1', 'edge2'))
        distances = tuple(_field_number(fields.get(key)) for key in ('edge1_distance', 'edge2_distance'))
        point = hole_centre_point(choice, typed, face, edges or (), distances)
        if point is None:
            return
        self.position = frame.multVec(point) if frame is not None else point
        self.rebuild()

    _rebuild_after_drag = False
    side = 1
    share = 1.0
    mirror = False
    letter = None
    arrow_gap = 0.0
    shown_point = None

    def arrow_points(self):
        """World ``(centre, tip)`` of the arrow as drawn: the label's anchor and where its letter goes."""
        base = self.shown_point if self.shown_point is not None else self.handle_point()
        direction = self.direction
        if self.moving and self.dragger is not None and self.fields[self.name].kind != 'angle':
            base = base + direction * (float(self.dragger.translation.getValue()[0]) * self.scale)
        centre = base + direction * (self.arrow_gap * self.scale)
        return centre, centre + direction * (1.8 * self.scale)

    def under_press(self, point):
        """BUG-3106: whether viewport pixel *point* (``getObjectsInfo``'s frame) is on this arrow."""
        try:
            a, b = (tuple(self.view.getPointOnViewport(p))[:2] for p in self.arrow_points())
        except Exception:  # noqa: BLE001 - no view or no arrow: not the arrow's press
            return False
        return segment_distance(point, a, b) <= ARROW_PICK_PX

    def camera_moved(self):
        """The camera moved: keep the handles' size and keep them on screen, then lay the labels out again."""
        if self.closed or self.moving or any(getattr(c, 'moving', False) for c in self.companions):
            return
        for handle in [self] + list(self.companions):
            try:
                handle.rescale()
                handle.reorient()
                handle.sync_pickable()
                point = handle._place()
            except Exception:  # noqa: BLE001 - a stale size never blocks the labels
                continue
            if handle is self and self.pill is not None:
                self.pill.update_position(point)
        self.layer.refresh()

    def bind(self):
        """Register drag callbacks through the view when it offers that API.

        Coin invokes dragger callbacks from C++ inside the Qt event loop, where
        the interpreter lock is not held. View3DInventorPy.addDraggerCallback
        takes the lock and keeps the callable alive; registering straight onto
        the dragger does neither. Every scripted drive already holds the lock,
        so only a live pointer drag faulted (LIVE-001).
        """
        self.bound = []
        add = getattr(getattr(self, 'view', None), 'addDraggerCallback', None)
        if add is not None:
            pairs = (('addStartCallback', self.on_start),
                     ('addMotionCallback', self.on_motion),
                     ('addFinishCallback', self.on_finish))
            try:
                for kind, method in pairs:
                    add(self.dragger, kind, method)
                    self.bound.append((kind, method))
                return
            except Exception:
                self.unbind()
        _log_unbound()  # BUG-2631: no lockless callbacks straight on the dragger; an unbound handle does not drag

    def unbind(self):
        """Drop view-held callback references so a stale dragger is never called."""
        bound, self.bound = getattr(self, 'bound', []), []
        try:
            remove = getattr(getattr(self, 'view', None), 'removeDraggerCallback', None)
        except Exception:  # noqa: BLE001 - the view was deleted before the dock (BUG-2417: RuntimeError, not
            # ReferenceError, "Cannot access attribute ... of deleted object")
            return
        if remove is None or getattr(self, 'dragger', None) is None:
            return
        for kind, method in bound:
            try:
                # removeDraggerCallback takes the same add* type name; a
                # remove* name is refused and the view kept the handle alive.
                remove(self.dragger, kind, method)
            except Exception:
                pass

    # The view's trampoline passes the dragger only; the static entry points
    # stay as they are because the offscreen tests drive them directly.
    def on_start(self, dragger):
        ParameterHandle.start(self, dragger)

    def on_motion(self, dragger):
        ParameterHandle.motion(self, dragger)

    def on_finish(self, dragger):
        ParameterHandle.finish(self, dragger)

    def turn_heads(self, value):
        """BUG-4101: the arrow's one head points the way the value pulls: back for a negative value, and back
        while a drag has ticked Reverse past zero (the arrow itself turns at release)."""
        sign = -1 if value < 0 else 1
        flip = self.dock._foamcad_fields.get('reversed')
        start = getattr(self, 'flip_start', None)
        if self.moving and flip is not None and start is not None and flip[0].isChecked() != start:
            sign = -sign
        for head in self.heads:
            head.scaleFactor = (sign, 1, 1)

    def _follows_face(self):
        """A planar Pull or Move Face offset moves the face, so the handle rides on it."""
        if getattr(self, 'name', None) != 'distance':
            return False
        if getattr(self.dock, '_foamcad_tool_id', '') not in ('Pull', 'Move'):
            return False
        mode = self.dock._foamcad_fields.get('mode')
        return mode is None or choice_box(mode[0]).currentText() == 'Planar'

    def _cfd_frame(self):
        """``(start, direction)`` from the live dock values for a CFD-region field, else None.

        A tool may supply its own frames: ``dock._foamcad_frame(handle, name)`` gives
        a field's ``(start, direction)`` or None (Thicken: one handle per skin).
        """
        own = getattr(self.dock, '_foamcad_frame', None)
        if own is not None and getattr(self, 'name', None) is not None:
            return own(self, self.name)
        box, name = getattr(self, '_cfd_box', None), getattr(self, 'name', None)
        if box is None or name is None:
            return None
        from foamcad.cad.pick_anchor import cfd_handle
        values = {}
        for key, (widget, units) in self.dock._foamcad_fields.items():
            if hasattr(choice_box(widget), 'currentText'):  # BUG-2591: a direction field reads its axis
                values[key] = choice_box(widget).currentText()
            elif hasattr(widget, 'isChecked'):
                values[key] = bool(widget.isChecked())
            elif hasattr(widget, 'value'):
                try:
                    unit = units.currentText() if units else 'mm'
                    values[key] = float(widget.value()) * SCALES.get(unit, 1.0)
                except (TypeError, ValueError):
                    pass
        if getattr(self.dock, '_foamcad_tool_id', '') == 'Refinement Volume':
            values['flow_axis'] = refinement_flow(self.dock) or ''
        try:
            return cfd_handle(getattr(self.dock, '_foamcad_tool_id', ''), name, values, box)
        except Exception:  # noqa: BLE001 - e.g. flow and up on one axis: keep the plain handle
            return None

    def _mark_anchor(self, field):
        """BUG-3555: the value the handle stood at on its pick; a rebuild on the same pick (after a drag) keeps it."""
        try:
            at = tuple(round(float(c), 6) for c in (self.position.x, self.position.y, self.position.z))
            if getattr(self, '_anchor_at', None) != (self.name, at):
                self._anchor_at = (self.name, at)
                self._anchor_value = float(self.dock._foamcad_fields[self.name][0].value())
        except (AttributeError, KeyError, TypeError, ValueError):
            self._anchor_at, self._anchor_value = None, None

    def handle_point(self):
        """Where the handle sits: on the pulled face, not at its start (TI-A-09)."""
        cfd = self._cfd_frame()
        if cfd is not None:
            import FoamApp
            start, direction = cfd
            if self.fields[self.name].kind == 'angle':  # BUG-4632: a ring turns about its frame's point
                return FoamApp.Vector(*start)
            widget, units = self.dock._foamcad_fields[self.name]
            offset = float(widget.value()) * SCALES.get(units.currentText() if units else 'mm', 1.0)
            return FoamApp.Vector(*start) + FoamApp.Vector(*direction) * offset
        extrude = self.name in _EXTRUDE_SIZES.get(getattr(self.dock, '_foamcad_tool_id', ''), ())
        if getattr(self, 'direction', None) is None:
            return self.position
        widget, units = self.dock._foamcad_fields[self.name]
        unit = units.currentText() if units else 'mm'
        if not (self._follows_face() or extrude):
            # BUG-3555: a size the handle does not ride a face for (a radius, a thickness, a cylinder's offset)
            # still moves the arrow by what the value moved since the pick, so it stays where the drag left it
            moved = followed_travel(widget.value(), getattr(self, '_anchor_value', None), unit, self.share,
                                    self.fields[self.name].kind)
            return self.position + type(self.position)(self.direction) * moved if moved else self.position
        offset = float(widget.value()) * SCALES.get(unit, 1.0)
        direction = type(self.position)(self.direction)
        return self.position + direction * (offset * self.share)

    def _place(self):
        point = self._on_screen(self.handle_point())
        self.shown_point = point
        arrow = point
        direction = getattr(self, 'direction', None)
        if direction is not None and self.arrow_gap:
            arrow = point + direction * (self.arrow_gap * self.scale)
        transform = getattr(self, 'axis_transform', None)
        if transform is not None:
            transform.translation = (arrow.x, arrow.y, arrow.z)
        return point

    def _on_screen(self, point):
        """BUG-2809: a handle whose point left the view (zoomed in on a face) is shown at the view's edge.

        It slides over the plane through *point* across its axis (the face it moves) to the view ray through
        the nearest pixel ``ANCHOR_MARGIN`` inside the view, so it can still be grabbed; the value is unchanged.
        """
        view, direction = getattr(self, 'view', None), getattr(self, 'direction', None)
        try:
            width, height = view.getSize()
            x, y = view.getPointOnScreen(float(point.x), float(point.y), float(point.z))
            if direction is None or (0 <= float(x) <= width and 0 <= float(y) <= height):
                return point  # still in view: the handle stays on its face (near an edge BUG-109 pans instead)
            margin = ANCHOR_MARGIN * min(width, height)
            cx, cy = (max(margin, min(float(x), width - margin)), max(margin, min(float(y), height - margin)))
            origin = view.getPointOnFocalPlane(int(round(cx)), int(round(cy)))
            camera = view.getCameraNode()
            if hasattr(camera, 'heightAngle'):  # perspective: the ray leaves the eye
                ray = origin - type(origin)(*camera.position.getValue())
            else:
                ray = type(origin)(view.getViewDirection())
            ray.normalize()
            normal = type(origin)(direction)
            across = ray.dot(normal)
            if abs(across) < 1e-6:  # the plane is edge-on: the nearest point of the ray
                return origin + ray * (point - origin).dot(ray)
            return origin + ray * ((point - origin).dot(normal) / across)
        except Exception:  # noqa: BLE001 - a stub or closing view: the handle stays at its point
            return point

    def _keep_reachable(self, point):
        """Pan, never zoom, so the arrow and its label stay on screen (BUG-109).

        A long pull carries the handle with the face; once it leaves the view
        it can no longer be grabbed. Runs only between drags (``sync`` returns
        early while moving), so Coin's dragger projection is never shifted
        mid-gesture.
        """
        view = getattr(self, 'view', None)
        direction = getattr(self, 'direction', None)
        # BUG-5159 / 5183: with no picked body (a grid's size, a radius typed before the picks) the handle sits on
        # nothing of the model, and following it moved the model out of the view
        edited = getattr(self, 'edited_object', False)
        if edited is None or edited is not False and not hasattr(edited, 'Shape'):
            return
        try:
            width, height = view.getSize()
            def screen(p):
                x, y = view.getPointOnScreen(float(p.x), float(p.y), float(p.z))
                return float(x), float(y)
            reach = tuple(k + getattr(self, 'arrow_gap', 0.0) for k in (-1.3, 0.0, 1.3, 2.2))
            if direction is None or self.fields[self.name].kind == 'angle':
                reach = (0.0,)
            ParameterHandle.restore_view(self)  # BUG-5152: from where the user's view was: a number put right comes back to it
            anchor = screen(point)
            points = [anchor] + [screen(point + direction * (k * self.scale))
                                 for k in reach if k]
            dx, dy = reach_shift(points, (width, height), min(width, height) * .06, anchor)
            if not dx and not dy:
                return
            if ParameterHandle._pan_loses_model(self, screen, (dx, dy), (width, height)):
                return
            def pixel(v):  # the binding takes C shorts
                return int(max(-32000, min(32000, round(v))))
            here = view.getPointOnFocalPlane(pixel(anchor[0]), pixel(anchor[1]))
            there = view.getPointOnFocalPlane(pixel(anchor[0] + dx), pixel(anchor[1] + dy))
            camera = view.getCameraNode()
            x, y, z = home = tuple(camera.position.getValue())
            camera.position.setValue(x + here.x - there.x, y + here.y - there.y,
                                     z + here.z - there.z)
            self._panned = (home, tuple(camera.position.getValue()))
        except Exception:  # a stub or closing view: the handle simply stays put
            return

    def _pan_loses_model(self, screen, shift, size) -> bool:
        """BUG-5152: whether the pan would push the edited body's middle off the screen (a far too large size)."""
        shape = getattr(getattr(self, 'edited_object', None), 'Shape', None)
        if shape is None or shape.isNull():
            return False
        obj = self.edited_object
        outer = world_placement(obj).multiply(own_placement(obj).inverse())
        x, y = screen(outer.multVec(shape.BoundBox.Center))
        inside = lambda u, v: 0 <= u <= size[0] and 0 <= v <= size[1]  # noqa: E731
        return inside(x, y) and not inside(x + shift[0], y + shift[1])

    def restore_view(self):
        """BUG-5152: take back this handle's own pan; a view the user has moved since is left alone."""
        panned, self._panned = getattr(self, '_panned', None), None
        if panned is None:
            return
        try:
            camera = self.view.getCameraNode()
            if all(abs(a - b) < 1e-4 for a, b in zip(tuple(camera.position.getValue()), panned[1])):
                camera.position.setValue(*panned[0])
        except Exception:  # noqa: BLE001 - a closing view
            pass

    def sync(self, *_):
        if self.closed or self.parked:  # BUG-4327: a parked handle shows nothing and pans nowhere
            return
        for companion in self.companions:
            companion.sync()
        widget, units = self.dock._foamcad_fields[self.name]
        layer = None if isinstance(self, _CompanionHandle) else getattr(self, 'layer', None)
        if self.moving:
            if layer is not None:
                layer.refresh()
            return
        shown, self._shown_value = getattr(self, '_shown_value', None), widget.value()
        if shown is not None and shown != self._shown_value:  # BUG-4632: opening a tool never moves the camera
            self._keep_reachable(self.handle_point())  # BUG-109 pans to the true point first
        point = self._place()  # BUG-2809: shown at the edge only if a camera move took it out of view
        if hasattr(self, 'pill') and self.pill is not None:
            self.pill.set_units(units.currentText() if units
                                else {'angle': 'deg', 'number': ''}.get(self.fields[self.name].kind, 'mm'))
            self.pill.set_value(widget.value())
            self.pill.update_position(point)
        self.baseline = widget.value()
        if self.dragger:
            if self.fields[self.name].kind == 'angle':
                self.dragger.rotation.setValue(self.coin.SbRotation())
            else:
                self.dragger.translation = (0, 0, 0)
                self.turn_heads(widget.value())
        if layer is not None:
            layer.refresh()

    @staticmethod
    def start(owner, dragger):
        if owner.closed or owner.dragger is None:
            return
        owner.moving = True
        owner.drag_cancelled = False
        if owner.name == 'distance':
            ctrl_drag_copy(owner.dock)
        # Coin's native dragger can clear/change the viewport selection on
        # mouse release. Preserve the selection that owns this tool so the
        # Options context does not disappear after a legitimate handle drag.
        try:
            import FoamGui
            owner._selection_at_grab = _selection_with_picks(
                FoamGui.Selection.getSelectionEx())
        except Exception:
            owner._selection_at_grab = None
        try:
            timer = getattr(owner.dock, '_foamcad_preview_timer', None)
            if timer is not None and timer.isActive():
                timer.stop()
        except Exception:
            pass
        owner.baseline = owner.dock._foamcad_fields[owner.name][0].value()
        flip = owner.dock._foamcad_fields.get('reversed')
        owner.flip_start = flip[0].isChecked() if flip is not None else None
        owner.origin = owner.amount(dragger)
        owner.last_amount = owner.origin
        owner.accumulated = 0.0
        owner.turned = 0.0
        owner.ring = owner.ring_frame(dragger) if owner.fields[owner.name].kind == 'angle' else None
        owner.dragged = False
        owner._snap_cache = None
        owner._snap_at = None
        try:  # A1-07: where the handle stood at the baseline, the origin of a vertex/edge snap
            grab = _handle_point(owner)
            owner.grab_point = (float(grab.x), float(grab.y), float(grab.z))
        except (AttributeError, TypeError, ValueError):
            owner.grab_point = None
        if hasattr(owner, 'pill') and owner.pill is not None:
            owner.pill.show()
            owner.pill.set_initial_value(owner.baseline)
            owner.pill.set_value(owner.baseline, force=True)
            owner.pill.update_position(_handle_point(owner))

    def cancel_drag(self):
        """Esc during a drag: put the field (and a flipped direction) back and
        ignore the rest of the gesture; the release then ends it (N9-12)."""
        self.drag_cancelled = True
        widget = self.dock._foamcad_fields[self.name][0]
        widget.setValue(self.baseline)
        flip = self.dock._foamcad_fields.get('reversed')
        if flip is not None and getattr(self, 'flip_start', None) is not None:
            flip[0].setChecked(self.flip_start)
        if getattr(self, 'pill', None) is not None:
            self.pill.set_value(self.baseline, force=True)

    def consume_escape(self):
        """Whether Esc was this handle's: first a drag in progress, then typed
        pill text that was never applied (PLAN-015 8.1: field, drag, preview,
        tool, in that order). False leaves Esc to the tool."""
        if self.closed:
            return False
        if self.moving:
            self.cancel_drag()
            return True
        pill = getattr(self, 'pill', None)
        return bool(pill is not None and pill.revert_pending())

    def amount(self, dragger):
        if self.fields[self.name].kind == 'angle':
            x, y, z, w = dragger.rotation.getValue().getValue()
            return degrees(2 * atan2(z, w))
        return float(dragger.translation.getValue()[0]) * self.scale

    ring = None
    turned = 0.0

    def ring_frame(self, dragger):
        """BUG-3715: ``(centre, axis, grabbed point)`` of an angle ring drag in world space, or None."""
        try:
            transform = self.axis_transform
            centre = tuple(float(c) for c in transform.translation.getValue())
            axis = transform.rotation.getValue().multVec(self.coin.SbVec3f(0, 0, 1))
            start = tuple(float(c) for c in dragger.getWorldStartingPoint())
            return centre, tuple(float(c) for c in axis), start
        except Exception:  # noqa: BLE001 - no frame: the dragger's own turn
            return None

    def ring_degrees(self, from_deg, to_deg):
        """BUG-3715: degrees applied while the ring turned *from_deg* -> *to_deg* (``ring_drag_degrees``)."""
        centre, axis, start = self.ring
        try:
            import FoamApp
            return ring_drag_degrees(lambda p: self.view.getPointOnViewport(FoamApp.Vector(*p)),
                                     centre, axis, start, from_deg, to_deg)
        except Exception:  # noqa: BLE001 - no view to measure on: the dragger's own turn
            return to_deg - from_deg

    def rescale(self):
        """A1-08: re-size the handle to the camera's visible height, so it keeps one on-screen size.

        Called from the pill's camera-change check (no polling of its own); never mid-drag, where the
        dragger's local units are the drag's. True when the size changed.
        """
        if self.closed or self.moving or getattr(self, 'axis_transform', None) is None:
            return False
        new = handle_world_scale(self.view.getCameraNode(), _PARAMETER_HANDLE_FRACTION)
        if self.fields[self.name].kind != 'angle' and getattr(self, 'direction', None) is not None:
            new = self._readable_scale(self.direction)
        if not needs_rescale(self.scale, new):
            return False
        old, self.scale = self.scale, new
        self.axis_transform.scaleFactor = (new, new, new)
        if self.dragger is not None and self.fields[self.name].kind != 'angle':
            self.dragger.translation = rescaled_translation(self.dragger.translation.getValue(), old, new)
        return True

    @staticmethod
    def motion(owner, dragger):
        if (owner.closed or not owner.moving or owner.dragger is None
                or getattr(owner, 'drag_cancelled', False)):
            return
        widget, units = owner.dock._foamcad_fields[owner.name]
        unit = units.currentText() if units else 'mm'
        current = owner.amount(dragger)
        delta = current - owner.last_amount
        if owner.fields[owner.name].kind == 'angle':
            delta = (delta + 180) % 360 - 180
            if getattr(owner, 'ring', None) is not None:  # BUG-3715: the pointer's travel along the ring
                turned = owner.turned
                owner.turned += delta
                delta = owner.ring_degrees(turned, owner.turned)
        owner.accumulated += delta
        owner.last_amount = current
        if abs(delta) > 1e-9:
            owner.dragged = True
        # BUG-5061: a click, or a drag back to where it began, is no travel: the value stays what it was, to the last
        # digit; the increment and a vertex under the pointer apply to a drag only
        still = no_travel(owner.accumulated, 1.0 if owner.fields[owner.name].kind == 'angle' else owner.scale)
        if still:
            owner.accumulated = 0.0
        travel = owner.accumulated / getattr(owner, 'share', 1.0)
        field = owner.fields[owner.name]
        if field.kind == 'number':  # SM-45: one handle length changes it by handle_scale
            travel = travel / owner.scale * field.handle_scale
        value = parameter_value(owner.baseline, travel,
                                unit, widget.minimum(), widget.maximum())
        value = flip_through_zero(owner, travel, unit, value)
        owner._snap_at = drag_event_position(dragger)  # A1-07: the snap looks where the drag is
        if not still:
            value = snapped_drag_value(owner, field, value, unit, widget.minimum(), widget.maximum())  # A1-07
        widget.setValue(value)
        owner.turn_heads(widget.value())  # BUG-4101: the head turns as the drag crosses zero, not at release
        if hasattr(owner, 'pill') and owner.pill is not None:
            owner.pill.set_value(value)
            owner.pill.update_position(_handle_point(owner))

    @staticmethod
    def finish(owner, dragger):
        if owner.closed or owner.dragger is None:
            return
        owner.motion(owner, dragger)
        owner.moving = False
        captured = getattr(owner, '_selection_at_grab', None)
        owner._selection_at_grab = None
        if captured is not None and not getattr(owner, 'dragged', True):
            # BUG-297: a click that did not drag is a pick of what lies behind the handle.
            if pass_click_through(owner.view):
                captured = None
        if captured is not None:
            from PySide6 import QtCore
            def restore_grab_selection():
                if owner.closed:
                    return
                import FoamGui
                current = _selection_with_picks(FoamGui.Selection.getSelectionEx())
                if current == captured:
                    return
                FoamGui.Selection.clearSelection()
                # ISSUE-26: restore the click point too; a CFD region tool
                # sized from a triple-clicked body reads it back (selection_pick).
                for document_name, object_name, subelements, points in captured:
                    for index, subelement in enumerate(subelements or ('',)):
                        point = points[index] if index < len(points) else None
                        if point is None:
                            FoamGui.Selection.addSelection(
                                document_name, object_name, subelement)
                        else:
                            FoamGui.Selection.addSelection(
                                document_name, object_name, subelement, *point)
            QtCore.QTimer.singleShot(0, restore_grab_selection)
        owner.sync()
        if hasattr(owner.dock, '_foamcad_request_preview'):
            owner.dock._foamcad_request_preview()
        if hasattr(owner, 'pill') and owner.pill is not None:
            val = owner.dock._foamcad_fields[owner.name][0].value()
            owner.pill.set_value(val, force=True)
            owner.pill.update_position(_handle_point(owner))
            if owner.pill.line_edit is not None:
                owner.pill.line_edit.selectAll()
        main = getattr(owner, 'main', owner)
        if getattr(main, '_rebuild_after_drag', False):
            main._rebuild_after_drag = False
            from PySide6 import QtCore
            QtCore.QTimer.singleShot(0, main.rebuild)
        if getattr(owner, 'dragged', False) and not getattr(owner, 'drag_cancelled', False):
            apply_on_release(owner.dock)

    def remove(self):
        self.moving = False
        companions, self.companions = self.companions, ()
        for companion in companions:
            companion.close()
        self.unbind()
        if hasattr(self, 'pill') and self.pill is not None:
            self.pill.hide()
        if self.group is not None:
            release_grab(getattr(self, 'view', None), (self.dragger,))  # BUG-4714
            try:
                if self.root is not None:
                    self.root.removeChild(self.group)
            except Exception:
                pass
        self.group = None
        self.dragger = None

    def close(self):
        if not getattr(self, 'closed', True) and not isinstance(self, _CompanionHandle):
            untrack_pointer()
        restore_picks(getattr(self, '_muted_picks', ()))
        self._muted_picks = ()
        self.closed = True
        self.moving = False
        if hasattr(self, 'oblique_button'):
            try:
                self.oblique_button.hide()
            except Exception:
                pass
        layer = None if isinstance(self, _CompanionHandle) else getattr(self, 'layer', None)
        if layer is not None:
            layer.close()
        if hasattr(self, 'pill') and self.pill is not None:
            self.pill.close()
            self.pill = None
        self.remove()


class _FixedChoice:
    """Stands in for the chooser: a companion always drags one field."""

    def __init__(self, name):
        self.name = name

    def currentData(self):
        return self.name


class _CompanionHandle(ParameterHandle):
    """A further Refinement Volume side handle beside the main one.

    Shares the main handle's dock, view and box; has no chooser or pill. A
    drag edits only its own field; on release the main handle switches to
    that field so its pill can take a typed value.
    """

    def __init__(self, main, name, side=1, share=1.0, mirror=False):
        self.main = main
        for key in ('coin', 'dock', 'fields', 'view', 'root', 'scale', 'normal',
                    'local_rotation', 'parent_rotation', 'support_axes', '_cfd_box', 'layer'):
            setattr(self, key, getattr(main, key, None))
        self.position = type(main.position)(main.position)
        self.chooser = _FixedChoice(name)
        self.pill = None
        self.group = self.dragger = None
        self.closed = False
        self.moving = False
        self._own_side = (side, share)
        self.mirror = mirror
        self.rebuild()

    def _side(self):
        return self._own_side

    def _keep_reachable(self, point):
        return  # only the main handle pans the view

    def on_start(self, dragger):
        self.start(self, dragger)

    def on_finish(self, dragger):
        self.finish(self, dragger)

    @staticmethod
    def start(owner, dragger):
        owner.main.moving = True  # the main handle must not pan mid-drag
        ParameterHandle.start(owner, dragger)

    @staticmethod
    def finish(owner, dragger):
        ParameterHandle.finish(owner, dragger)
        main = owner.main
        main.moving = False
        name = owner.name
        def focus():
            if main.closed:
                return
            index = main.chooser.findData(name)
            if index >= 0:
                main.chooser.setCurrentIndex(index)
        from .options_host import _qt
        _qt()[0].QTimer.singleShot(0, focus)


class MoveTriadHandle:
    """Local XYZ translation arrows and rotation rings for Move.

    The rings all edit Move's one exact ``rotation`` field.  Beginning a ring
    drag selects that ring's X/Y/Z entry in the existing ``axis`` control, so
    the viewport and form remain two views of the same preview parameters.
    """

    _NAMES = ('position_x', 'position_y', 'position_z')
    _AXES = (_AXIS['X'], _AXIS['Y'], _AXIS['Z'])

    def __init__(self, dock, fields, pick=None):
        from pivy import coin
        import FoamApp
        import FoamGui

        self.coin = coin
        self.dock = dock
        # BUG-5203: Move Face with Target Feature moves the feature by Move X/Y/Z, not the body to a position
        self.feature = move_target(dock) == 'Feature' and 'feature_x' in dock._foamcad_fields
        if self.feature:
            self._NAMES = ('feature_x', 'feature_y', 'feature_z')
        self.fields = {
            field.name: dock._foamcad_fields[field.name]
            for field in fields
            if field.name in self._NAMES + ('rotation',)
        }
        self.axis_widget = (dock._foamcad_fields.get('axis') or (None, None))[0]
        self.frame_widget = (dock._foamcad_fields.get('frame') or (None, None))[0]
        self.reference_widget = (dock._foamcad_fields.get('reference') or (None, None))[0]
        self._display_frame = choice_box(self.frame_widget).currentText() if self.frame_widget else 'Local'
        self.view = FoamGui.activeDocument().activeView()
        track_pointer()  # D1: the press that starts a drag says whether Ctrl is down
        self.root = self.view.getSceneGraph()
        camera = self.view.getCameraNode()
        self.scale = handle_world_scale(camera)
        self.groups = []
        self.pick_styles = {}
        self.rotation_pick_styles = []
        self.transforms = []
        self.draggers = {}
        self.rotation_draggers = set()
        self.dragger_axes = {}
        self.bound = []
        self._signals = []
        self.closed = False
        self.moving = False
        self.active_name = None
        self.position = FoamApp.Vector()
        self.parent_placement = None
        self.parent_rotation = FoamApp.Rotation()
        self.target = None
        selected = FoamGui.Selection.getSelectionEx()
        if selected:
            obj = selected[0].Object
            self.target = obj
            self.parent_placement = frame_placement(obj)
            self.parent_rotation = self.parent_placement.Rotation
            self.position = move_handle_pivot(obj)
        self._frame_pose = None if self.feature else self._selected_frame_pose()
        if selected:
            if self.feature:
                self._stand_on_pick(pick or selection_pick(selected[0]))
            else:
                self._anchor_on_pick(pick or selection_pick(selected[0]))
        self.pill = FloatingDimensionPill(self)
        self._build()
        if self.frame_widget is not None:
            self.frame_widget.currentIndexChanged.connect(self._frame_changed)
        if self.reference_widget is not None:
            self.reference_widget.currentIndexChanged.connect(self._frame_changed)
        for key in ('anchor_x', 'anchor_y', 'anchor_z'):
            pair = dock._foamcad_fields.get(key)
            if pair is not None:
                pair[0].valueChanged.connect(self._anchor_changed)

    def _selected_frame_pose(self):
        import FoamApp
        from foamcad.cad.reference_frames import frame_placement
        if getattr(self, 'target', None) is None:
            if self.frame_widget and choice_box(self.frame_widget).currentText() == 'World':
                return FoamApp.Placement() if hasattr(FoamApp, 'Placement') else None
            return self.parent_placement
        frame = choice_box(self.frame_widget).currentText() if self.frame_widget else 'Local'
        name = choice_box(self.reference_widget).currentText() if self.reference_widget else ''
        reference = self.target.Document.getObject(name) if name else None
        try:
            return frame_placement(self.target, frame, reference,
                                   FoamApp.Placement, FoamApp.Vector, FoamApp.Rotation)
        except ValueError:
            return self.parent_placement

    def _stand_on_pick(self, pick):
        """BUG-5203: the triad of a feature stands on the picked face; its arrows write only the translation."""
        names, picked = pick
        shape = getattr(self.target, 'Shape', None)
        if shape is None or shape.isNull():
            return
        from foamcad.cad.pick_anchor import pick_anchor
        point, _element = pick_anchor(
            shape, names[0] if names else '',
            self.parent_placement.inverse().multVec(picked[0]) if picked else None, walk=False)
        self.position = self._home = self.parent_placement.multVec(point)

    def _anchor_on_pick(self, pick):
        """Put the pivot on the picked face/edge/vertex (TD-L6-010).

        The anchor fields take the pick in target-local coordinates and the
        position fields the same point in the frame, so nothing moves until the
        user drags or types. A whole-body selection anchors on its click point
        (triple click), or on the bounding-box centre when it has none (a tree
        pick), with the Pivot choice showing which (ISSUE-26).
        """
        names, picked = pick
        shape = getattr(self.target, 'Shape', None)
        if (shape is None or shape.isNull()
                or not all(('anchor_' + key) in self.dock._foamcad_fields for key in 'xyz')
                or not all(name in self.fields for name in self._NAMES)):
            return
        from foamcad.cad.pick_anchor import pick_anchor
        point, element = pick_anchor(
            shape, names[0] if names else '',
            self.parent_placement.inverse().multVec(picked[0]) if picked else None,
            near=face_under(self.target, picked[0]) if picked and not names else '', walk=False)
        if element is None and names:
            return
        if element is None:
            pivot = (self.dock._foamcad_fields.get('pivot') or (None, None))[0]
            from foamcad.cad.pick_anchor import shape_box  # BUG-2349: remembered per shape
            on_body = picked and (point - shape_box(shape).Center).Length > 1e-9
            if pivot is not None:
                blocked = pivot.blockSignals(True)
                try:
                    if on_body:
                        if choice_box(pivot).findText('Picked point') < 0:
                            pivot.addItem(tr('Picked point'), 'Picked point')  # drawn translated, read back as the value
                            pivot.currentIndexChanged.connect(self._picked_pivot)
                            self._signals.append((pivot.currentIndexChanged, self._picked_pivot))
                        choice_box(pivot).setCurrentText('Picked point')
                    elif choice_box(pivot).findText('Centre') >= 0:
                        choice_box(pivot).setCurrentText('Centre')
                finally:
                    pivot.blockSignals(blocked)
        world = self.parent_placement.multVec(point)
        local = world_placement(self.target).inverse().multVec(world)
        self._picked_anchor = local
        if (self._anchor_local() - local).Length < 1e-9:
            return  # already anchored here (target switched back): keep typed values
        for key, coordinate in zip('xyz', (local.x, local.y, local.z)):
            widget, unit = self.dock._foamcad_fields['anchor_' + key]
            scale = SCALES[unit.currentText()] if unit else 1.0
            blocked = widget.blockSignals(True)
            try:
                widget.setValue(float(coordinate) / scale)
            finally:
                widget.blockSignals(blocked)
        if self._frame_pose is not None:
            self._set_fields_from_world(world)
        self.position = world
        # BUG-1100: the card was opened with the first field focused; what the tool filled in since is
        # not a typed edit, so the first Esc must cancel the tool, not undo the fill.
        rebase = getattr(self.dock, '_foamcad_rebase_field', None)
        if rebase is not None:
            for name in ('position_x', 'position_y', 'position_z',
                         'anchor_x', 'anchor_y', 'anchor_z', 'pivot'):
                pair = self.dock._foamcad_fields.get(name)
                if pair is not None:
                    rebase(pair[0])

    def _picked_pivot(self, *_):
        """Pivot 'Picked point' chosen again: back to the whole-body click point."""
        pivot = (self.dock._foamcad_fields.get('pivot') or (None, None))[0]
        local = getattr(self, '_picked_anchor', None)
        if self.closed or pivot is None or local is None or pivot.currentData() != 'Picked point':
            return
        for key, coordinate in zip('xyz', (local.x, local.y, local.z)):
            widget, unit = self.dock._foamcad_fields['anchor_' + key]
            widget.setValue(float(coordinate) / (SCALES[unit.currentText()] if unit else 1.0))

    def _anchor_local(self):
        import FoamApp
        values = []
        for key in ('anchor_x', 'anchor_y', 'anchor_z'):
            pair = self.dock._foamcad_fields.get(key)
            if pair is None:
                return FoamApp.Vector()
            widget, unit = pair
            values.append(float(widget.value()) *
                          (SCALES[unit.currentText()] if unit else 1.0))
        return FoamApp.Vector(*values)

    def _anchor_changed(self, *_):
        if self.closed or self.target is None or getattr(self, 'feature', False):
            return
        from foamcad.cad.reference_frames import world_placement
        world = world_placement(self.target).multVec(self._anchor_local())
        self._set_fields_from_world(world)
        self._sync_pivot_from_fields()
        if hasattr(self.dock, '_foamcad_request_preview'):
            self.dock._foamcad_request_preview()

    def _set_fields_from_world(self, world):
        point = self._frame_pose.inverse().multVec(world)
        for name, coordinate in zip(self._NAMES, (point.x, point.y, point.z)):
            widget, units = self.fields[name]
            scale = SCALES[units.currentText()] if units is not None else 1.0
            blocked = widget.blockSignals(True)
            try:
                widget.setValue(float(coordinate) / scale)
            finally:
                widget.blockSignals(blocked)

    def _frame_changed(self, *_):
        if self.closed or self.frame_widget is None or getattr(self, 'feature', False):
            return
        frame = choice_box(self.frame_widget).currentText()
        if frame == self._display_frame and self._selected_frame_pose() == getattr(self, '_frame_pose', None):
            return
        import FoamApp
        previous_pose = getattr(self, '_frame_pose', None)
        if previous_pose is None:
            previous_pose = self.parent_placement
        previous_point = FoamApp.Vector(*[
            float(self.fields[name][0].value()) *
            (SCALES[self.fields[name][1].currentText()] if self.fields[name][1] else 1.0)
            for name in self._NAMES])
        world = previous_point if self._display_frame == 'World' else previous_pose.multVec(previous_point)
        self._frame_pose = self._selected_frame_pose()
        if self._frame_pose is None:
            for name, coordinate in zip(self._NAMES, (world.x, world.y, world.z)):
                self.fields[name][0].setValue(coordinate)
        else:
            self._set_fields_from_world(world)
        self._display_frame = frame
        self.remove()
        self._build()
        if self.pill is not None:
            self.pill.refresh_frame()
            self.pill.show()
            self.pill.update_position(self.position)
        if hasattr(self.dock, '_foamcad_request_preview'):
            self.dock._foamcad_request_preview()

    def _build(self):
        c = self.coin
        # No target means no frame pose; the parent rotation is the identity then.
        rotation = self._frame_pose.Rotation if self._frame_pose is not None else self.parent_rotation
        for name, axis in zip(self._NAMES, self._AXES):
            if name not in self.fields:
                continue
            direction = rotation.multVec(cast_vector(axis))
            rgb = _AXIS_COLORS[name[-1].upper()]
            group, pick = self._overlay_group()
            transform = c.SoTransform()
            transform.translation = (self.position.x, self.position.y, self.position.z)
            transform.scaleFactor = (self.scale, self.scale, self.scale)
            transform.rotation = c.SbRotation(
                c.SbVec3f(1, 0, 0), c.SbVec3f(direction.x, direction.y, direction.z)
            )
            group.addChild(transform)
            self.transforms.append(transform)
            dragger = c.SoTranslate1Dragger()
            self._color_dragger(dragger, rgb)
            single_head(c, dragger)  # BUG-4101: one head, on the axis' + side
            group.addChild(dragger)
            self._add_axis_label(group, name[-1].upper(), rgb)
            # BUG-3235 (as BUG-3228): first in the scene, before the viewer's event callback that hands every event
            # to an edit mode first, so a press on an arrow is the arrow's
            self.root.insertChild(group, 0)
            self.groups.append(group)
            self.pick_styles[name] = pick
            self.draggers[dragger] = name
            self.dragger_axes[dragger] = name[-1].upper()
            self._bind(dragger)
            dragger.translation = (0, 0, 0)
            signal = self.fields[name][0].valueChanged
            signal.connect(self.sync)
            self._signals.append((signal, self.sync))
        if 'rotation' in self.fields and self.axis_widget is not None:
            for axis_name, axis in zip(('X', 'Y', 'Z'), self._AXES):
                direction = rotation.multVec(cast_vector(axis))
                rgb = _AXIS_COLORS[axis_name]
                group, pick = self._overlay_group()
                transform = c.SoTransform()
                transform.translation = (self.position.x, self.position.y, self.position.z)
                transform.scaleFactor = (self.scale, self.scale, self.scale)
                transform.rotation = c.SbRotation(
                    c.SbVec3f(0, 0, 1), c.SbVec3f(direction.x, direction.y, direction.z)
                )
                group.addChild(transform)
                self.transforms.append(transform)
                dragger = c.SoRotateDiscDragger()
                self._configure_rotation_dragger(dragger, rgb)
                group.addChild(dragger)
                self._add_axis_label(
                    group,
                    'R' + axis_name,
                    rgb,
                    _ROTATION_LABEL_OFFSETS[axis_name],
                )
                self.root.insertChild(group, 0)  # BUG-3235: a press on a ring is the ring's, as the arrows'
                self.groups.append(group)
                self.rotation_pick_styles.append(pick)
                self.draggers[dragger] = 'rotation'
                self.rotation_draggers.add(dragger)
                self.dragger_axes[dragger] = axis_name
                self._bind(dragger)
                dragger.rotation.setValue(c.SbRotation())
            signal = self.fields['rotation'][0].valueChanged
            signal.connect(self.sync)
            self._signals.append((signal, self.sync))
        self.sync()
        if self.pill is not None:
            self.active_name = self._NAMES[0] if self._NAMES[0] in self.fields else next(iter(self.fields), None)
            if self.active_name is not None:
                val = self.fields[self.active_name][0].value()
                self.pill.set_label((tr('Move') if getattr(self, 'feature', False) else self._display_frame)
                                    + ' ' + self.active_name[-1].upper())
                units = self.fields[self.active_name][1]
                self.pill.set_units(units.currentText() if units is not None else 'mm')
                self.pill.set_initial_value(val)
                self.pill.set_value(val)
                self.pill.show()
                self.pill.update_position(self.position)

    def _overlay_group(self):
        """Create an isolated handle branch rendered above preview solids."""
        c = self.coin
        group = c.SoAnnotation()
        pick = on_top_pick_style(c)  # the triad wins the press over the body it sits on (as BUG-2608)
        group.addChild(pick)
        model = c.SoLightModel()
        model.model = c.SoLightModel.BASE_COLOR
        group.addChild(model)
        return group, pick

    def _ring_material(self, rgb):
        c = self.coin
        material = c.SoMaterial()
        material.diffuseColor.setValue(*rgb)
        material.emissiveColor.setValue(*(component * .35 for component in rgb))
        material.transparency.setValue(0.0)
        material.setOverride(True)
        return material

    def _ring_line_part(self, rgb, segments=72):
        """Return thin, unpickable feedback geometry for a rotation dragger."""
        c = self.coin
        part = c.SoSeparator()
        pick = c.SoPickStyle()
        pick.style = c.SoPickStyle.UNPICKABLE
        part.addChild(pick)
        part.addChild(self._ring_material(rgb))
        draw = c.SoDrawStyle()
        draw.style = c.SoDrawStyle.LINES
        draw.lineWidth.setValue(3.0)
        part.addChild(draw)
        points = [
            (_ROTATION_RING_RADIUS * cos(2.0 * pi * index / segments),
             _ROTATION_RING_RADIUS * sin(2.0 * pi * index / segments), 0.0)
            for index in range(segments + 1)
        ]
        coordinates = c.SoCoordinate3()
        coordinates.point.setValues(0, len(points), points)
        part.addChild(coordinates)
        ring = c.SoLineSet()
        ring.numVertices.setValue(len(points))
        part.addChild(ring)
        return part

    def _ring_annulus_part(self, rgb, segments=72, half_width=.06):
        """Return a visible annulus whose face is also the exact pick target."""
        c = self.coin
        part = c.SoSeparator()
        pick = on_top_pick_style(c)
        part.addChild(pick)
        part.addChild(self._ring_material(rgb))
        points = []
        for index in range(segments + 1):
            angle = 2.0 * pi * index / segments
            radial = (cos(angle), sin(angle))
            points.extend((
                ((_ROTATION_RING_RADIUS - half_width) * radial[0],
                 (_ROTATION_RING_RADIUS - half_width) * radial[1], 0.0),
                ((_ROTATION_RING_RADIUS + half_width) * radial[0],
                 (_ROTATION_RING_RADIUS + half_width) * radial[1], 0.0),
            ))
        coordinates = c.SoCoordinate3()
        coordinates.point.setValues(0, len(points), points)
        part.addChild(coordinates)
        hints = c.SoShapeHints()
        hints.vertexOrdering = c.SoShapeHints.COUNTERCLOCKWISE
        hints.shapeType = c.SoShapeHints.SOLID
        part.addChild(hints)
        indices = []
        for index in range(segments):
            inner = index * 2
            following = inner + 2
            indices.extend((inner, inner + 1, following + 1, following, -1))
        faces = c.SoIndexedFaceSet()
        faces.coordIndex.setValues(0, len(indices), indices)
        part.addChild(faces)
        return part

    def _configure_rotation_dragger(self, dragger, rgb):
        """Make native rotation picking coincide with the visible annulus."""
        active = tuple(min(1.0, component * 1.2 + .12) for component in rgb)
        dragger.setPart('rotator', self._ring_annulus_part(rgb))
        dragger.setPart('rotatorActive', self._ring_annulus_part(active))
        dragger.setPart('feedback', self._ring_line_part(rgb))
        dragger.setPart('feedbackActive', self._ring_line_part(active))

    def _color_dragger(self, dragger, rgb, transparency=0.0):
        """Apply axis color to a native dragger's own material parts.

        Coin draggers carry materials inside their part catalog, so an outer
        ``SoBaseColor`` does not reliably recolor them.  Both native dragger
        types expose these parts; unknown parts are simply ignored to keep the
        exact form available on older Coin builds.
        """
        active = tuple(min(1.0, component * 1.2 + 0.12) for component in rgb)
        for part_name, color in (
            ('translator', rgb), ('translatorActive', active),
            ('rotator', rgb), ('rotatorActive', active),
            ('feedback', rgb), ('feedbackActive', active),
        ):
            try:
                part = dragger.getPart(part_name, False)
                if part is None or not hasattr(part, 'getNumChildren'):
                    continue
                # Coin shares the stock part between draggers (all three arrows took the last axis' colour), and a
                # new dragger finds it by its name: colour an unnamed copy
                part = part.copy()
                part.setName('')
                dragger.setPart(part_name, part)
                for index in range(part.getNumChildren()):
                    node = part.getChild(index)
                    if hasattr(node, 'diffuseColor'):
                        node.diffuseColor.setValue(*color)
                        if hasattr(node, 'emissiveColor'):
                            node.emissiveColor.setValue(
                                *(component * .35 for component in color)
                            )
                        if hasattr(node, 'transparency'):
                            node.transparency.setValue(transparency)
                        if hasattr(node, 'setOverride'):
                            node.setOverride(True)
                        break
            except Exception:
                pass

    def _add_axis_label(self, group, label, rgb, offset=(1.8, 0.0, 0.0)):
        c = self.coin
        annotation = c.SoSeparator()
        pick = c.SoPickStyle()
        pick.style = c.SoPickStyle.UNPICKABLE
        annotation.addChild(pick)
        shift = c.SoTranslation()
        shift.translation = offset
        annotation.addChild(shift)
        material = c.SoMaterial()
        material.diffuseColor.setValue(*rgb)
        material.emissiveColor.setValue(*(component * .35 for component in rgb))
        annotation.addChild(material)
        try:
            font = c.SoFont()
            font.size.setValue(16.0)
            annotation.addChild(font)
        except Exception:
            pass
        text = c.SoText2()
        text.string = label
        annotation.addChild(text)
        group.addChild(annotation)

    def _bind(self, dragger):
        add = getattr(self.view, 'addDraggerCallback', None)
        if add is not None:
            try:
                for kind, callback in (
                    ('addStartCallback', self.on_start),
                    ('addMotionCallback', self.on_motion),
                    ('addFinishCallback', self.on_finish),
                ):
                    add(dragger, kind, callback)
                    self.bound.append((dragger, kind, callback))
                return
            except Exception:
                self._unbind(dragger)
        _log_unbound()  # BUG-2631: see ParameterHandle.bind

    def _unbind(self, dragger):
        try:
            remove = getattr(self.view, 'removeDraggerCallback', None)
        except Exception:  # noqa: BLE001 - the view was deleted before the dock (BUG-2417: RuntimeError, not
            # ReferenceError, "Cannot access attribute ... of deleted object")
            remove = None
        for item in list(self.bound):
            if item[0] is not dragger:
                continue
            if remove is not None:
                try:
                    remove(item[0], item[1], item[2])  # add* names, as for addDraggerCallback
                except Exception:
                    pass
            self.bound.remove(item)

    def on_start(self, dragger):
        self._begin(dragger)

    def on_motion(self, dragger):
        self._move(dragger)

    def on_finish(self, dragger):
        self._finish(dragger)

    def _begin(self, dragger):
        if self.closed or dragger not in self.draggers:
            return
        self.moving = True
        self.drag_cancelled = False
        self._copy_drag = ctrl_drag_copy(self.dock) and _copy_cursor(True)
        self.active_name = self.draggers[dragger]
        if hasattr(self, "pill") and self.pill is not None:
            self.pill.field_name = self.active_name
        if dragger in self.rotation_draggers:
            choice_box(self.axis_widget).setCurrentText(self.dragger_axes[dragger])
            timer = getattr(self.dock, '_foamcad_preview_timer', None)
            if timer is not None and timer.isActive():
                timer.stop()
        widget = self.fields[self.active_name][0]
        self.baseline = widget.value()
        self.last_amount = self._amount(dragger)
        self.accumulated = 0.0
        if hasattr(self, 'pill') and self.pill is not None:
            label = self.active_name[-1].upper() if self.active_name != 'rotation' else ('R' + self.dragger_axes.get(dragger, 'Z'))
            self.pill.set_label(label)
            units = self.fields[self.active_name][1]
            unit_text = units.currentText() if units else ('deg' if self.active_name == 'rotation' else 'mm')
            self.pill.set_units(unit_text)
            self.pill.set_initial_value(self.baseline)
            self.pill.set_value(self.baseline, force=True)
            self.pill.show()
            self.pill.update_position(self.position)

    def cancel_drag(self):
        """Esc during a drag: restore the field; the release then ends the gesture (N9-12)."""
        if self.active_name is None:
            return
        self.drag_cancelled = True
        self.fields[self.active_name][0].setValue(self.baseline)
        if getattr(self, 'pill', None) is not None:
            self.pill.set_value(self.baseline, force=True)

    def consume_escape(self):
        if self.closed:
            return False
        if self.moving:
            self.cancel_drag()
            return True
        pill = getattr(self, 'pill', None)
        return bool(pill is not None and pill.revert_pending())

    def _amount(self, dragger):
        if dragger in self.rotation_draggers:
            _x, _y, z, w = dragger.rotation.getValue().getValue()
            return degrees(2 * atan2(z, w))
        return float(dragger.translation.getValue()[0]) * self.scale

    def rescale(self):
        """A1-08: the triad keeps one on-screen size as the camera zooms (same rule as ParameterHandle)."""
        if self.closed or self.moving or not self.transforms:
            return False
        new = handle_world_scale(self.view.getCameraNode())
        if not needs_rescale(self.scale, new):
            return False
        old, self.scale = self.scale, new
        for transform in self.transforms:
            transform.scaleFactor = (new, new, new)
        for dragger in self.draggers:
            if dragger not in self.rotation_draggers:
                dragger.translation = rescaled_translation(dragger.translation.getValue(), old, new)
        return True

    def _move(self, dragger):
        if (self.closed or not self.moving or self.draggers.get(dragger) != self.active_name
                or getattr(self, 'drag_cancelled', False)):
            return
        widget, units = self.fields[self.active_name]
        current = self._amount(dragger)
        delta = current - self.last_amount
        if dragger in self.rotation_draggers:
            delta = (delta + 180) % 360 - 180
        self.accumulated += delta
        # BUG-5061: a click on the triad, or a drag back to where it began, keeps the value as it was
        still = no_travel(self.accumulated, 1.0 if dragger in self.rotation_draggers else self.scale)
        if still:
            self.accumulated = 0.0
        self.last_amount = current
        unit = units.currentText() if units else 'mm'
        val = parameter_value(self.baseline, self.accumulated, unit,
                              widget.minimum(), widget.maximum())
        if not still and not _ctrl_held():  # BUG-3558: the triad's drags step like every other handle's (A1-07)
            kind = 'angle' if dragger in self.rotation_draggers else 'length'
            val = increment_value(val, unit, drag_increment(kind), widget.minimum(), widget.maximum())
        widget.setValue(val)
        if hasattr(self, 'pill') and self.pill is not None:
            self.pill.set_value(val)
            self.pill.update_position(self.position)

    def _finish(self, dragger):
        if self.closed or self.draggers.get(dragger) != self.active_name:
            return
        self._move(dragger)
        self.moving = False
        self._end_copy_drag()
        if hasattr(self, 'pill') and self.pill is not None:
            val = self.fields[self.active_name][0].value()
            self.pill.set_value(val, force=True)
            self.pill.update_position(self.position)
            if self.pill.line_edit is not None:
                self.pill.line_edit.selectAll()
        self.active_name = None
        self.sync()
        if hasattr(self.dock, '_foamcad_request_preview'):
            self.dock._foamcad_request_preview()
        if abs(self.accumulated) > 1e-9 and not getattr(self, 'drag_cancelled', False):
            apply_on_release(self.dock)

    @staticmethod
    def start(owner, dragger):
        owner._begin(dragger)

    @staticmethod
    def motion(owner, dragger):
        owner._move(dragger)

    @staticmethod
    def finish(owner, dragger):
        owner._finish(dragger)

    def sync(self, *_):
        if self.moving:
            return
        self._sync_pivot_from_fields()
        if hasattr(self, 'pill') and self.pill is not None and self.active_name:
            self.pill.set_value(self.fields[self.active_name][0].value())
            self.pill.update_position(self.position)
        for dragger in self.draggers:
            if dragger in self.rotation_draggers:
                dragger.rotation.setValue(self.coin.SbRotation())
            else:
                dragger.translation = (0, 0, 0)

    def _sync_pivot_from_fields(self):
        if not all(name in self.fields for name in self._NAMES):
            return
        if (getattr(self, 'parent_placement', None) is None
                or not hasattr(self, 'transforms')):
            return
        import FoamApp
        pose = getattr(self, '_frame_pose', None)
        if self.feature:
            home = getattr(self, '_home', None)
            if home is None:
                return
            self.position = home + self.parent_rotation.multVec(FoamApp.Vector(*[
                float(self.fields[name][0].value()) *
                (SCALES[self.fields[name][1].currentText()] if self.fields[name][1] else 1.0)
                for name in self._NAMES]))
            for transform in self.transforms:
                transform.translation = (self.position.x, self.position.y, self.position.z)
            return
        self.position = (pose.multVec(FoamApp.Vector(*[
            float(self.fields[name][0].value()) *
            (SCALES[self.fields[name][1].currentText()] if self.fields[name][1] else 1.0)
            for name in self._NAMES])) if pose is not None else move_fields_pivot(
                self.fields, self.parent_placement, FoamApp.Vector, self._display_frame))
        translation = (self.position.x, self.position.y, self.position.z)
        for transform in self.transforms:
            transform.translation = translation

    def set_available(self, name, visible):
        pick = self.pick_styles.get(name)
        if pick is not None:
            pick.style = self.coin.SoPickStyle.SHAPE_ON_TOP if visible else self.coin.SoPickStyle.UNPICKABLE
        if name in ('rotation', 'axis'):
            for rotation_pick in self.rotation_pick_styles:
                rotation_pick.style = (self.coin.SoPickStyle.SHAPE_ON_TOP if visible
                                       else self.coin.SoPickStyle.UNPICKABLE)

    def _end_copy_drag(self):
        if getattr(self, '_copy_drag', False):
            self._copy_drag = False
            _copy_cursor(False)

    def remove(self):
        self.moving = False
        self._end_copy_drag()
        if hasattr(self, 'pill') and self.pill is not None:
            self.pill.hide()
        for signal, callback in self._signals:
            try:
                signal.disconnect(callback)
            except Exception:
                pass
        self._signals.clear()
        for dragger in tuple(self.draggers):
            self._unbind(dragger)
        release_grab(getattr(self, 'view', None), self.draggers)  # BUG-4714
        for group in self.groups:
            try:
                self.root.removeChild(group)
            except Exception:
                pass
        self.groups.clear()
        self.pick_styles.clear()
        self.rotation_pick_styles.clear()
        getattr(self, 'transforms', []).clear()
        self.draggers.clear()
        self.rotation_draggers.clear()
        self.dragger_axes.clear()

    def close(self):
        if not getattr(self, 'closed', True):
            untrack_pointer()
        self.closed = True
        if getattr(self, 'frame_widget', None) is not None:
            try:
                self.frame_widget.currentIndexChanged.disconnect(self._frame_changed)
            except Exception:
                pass
        if getattr(self, 'reference_widget', None) is not None:
            try:
                self.reference_widget.currentIndexChanged.disconnect(self._frame_changed)
            except Exception:
                pass
        for key in ('anchor_x', 'anchor_y', 'anchor_z'):
            pair = getattr(self.dock, '_foamcad_fields', {}).get(key)
            if pair is not None:
                try:
                    pair[0].valueChanged.disconnect(self._anchor_changed)
                except Exception:
                    pass
        if hasattr(self, 'pill') and self.pill is not None:
            self.pill.close()
            self.pill = None
        self.remove()


def cast_vector(axis):
    """Construct a FoamCAD vector without importing FoamCAD at module load."""
    import FoamApp
    return FoamApp.Vector(*axis)


def move_target(dock) -> str:
    """Move Face's Target choice ('' for a Move without one)."""
    pair = getattr(dock, '_foamcad_fields', {}).get('target')
    return choice_box(pair[0]).currentText() if pair else ''


class MoveHandle:
    """Move's handle follows its target: an offset arrow on a face, the triad otherwise.

    Move Face offsets along the face normal through ``distance``; the triad
    edits the hidden absolute position and sat at the body origin, where it
    could not be picked (TI-A-06, TI-A-07).
    """

    def __init__(self, dock, fields):
        self.dock = dock
        self.fields = tuple(fields)
        self.active = None
        self.closed = False
        # A preview restores the selection without its pick point, so keep the
        # pick the tool opened on for the triad built on a later target switch.
        try:
            import FoamGui
            selected = FoamGui.Selection.getSelectionEx()
            self._pick = selection_pick(selected[0]) if selected else None
        except Exception:
            self._pick = None
        target = (dock._foamcad_fields.get('target') or (None, None))[0]
        self._build(target is not None and choice_box(target).currentText() == 'Face')

    def _build(self, face_mode):
        if self.closed:
            return
        kind = ParameterHandle if face_mode else MoveTriadHandle
        if isinstance(self.active, kind) and (face_mode or self.active.feature == (move_target(self.dock) == 'Feature')):
            return
        self._drop()
        if face_mode:
            face_fields = tuple(field for field in self.fields if field.name == 'distance')
            handle = ParameterHandle.__new__(ParameterHandle)
            try:
                handle.__init__(self.dock, face_fields)
            except Exception:
                if getattr(handle, 'group', None) is not None:
                    handle.close()
                raise
            self.active = handle
        else:
            self.active = MoveTriadHandle(self.dock, self.fields, self._pick)

    def _drop(self):
        handle, self.active = self.active, None
        if handle is None:
            return
        handle.close()
        for name in ('chooser', 'oblique_button'):
            widget = getattr(handle, name, None)
            if widget is not None:
                try:
                    widget.hide()
                    widget.deleteLater()
                except RuntimeError:
                    pass

    def set_available(self, name, visible):
        if name == 'distance':
            self._build(bool(visible))
        elif self.active is not None:
            self.active.set_available(name, visible)

    def close(self):
        self._drop()
        self.closed = True

    def __getattr__(self, name):
        # Harnesses and the options host read moving, pill, position, dragger.
        active = self.__dict__.get('active')
        if active is None:
            raise AttributeError(name)
        return getattr(active, name)


def attach(dock, fields):
    if not dimensions(fields):
        return None
    if getattr(dock, '_foamcad_tool_id', '') == 'Move':
        names = {field.name for field in fields}
        if set(MoveTriadHandle._NAMES).issubset(names):
            if 'distance' in names and 'target' in getattr(dock, '_foamcad_fields', {}):
                return MoveHandle(dock, fields)
            return MoveTriadHandle(dock, fields)
    handle = ParameterHandle.__new__(ParameterHandle)
    try:
        handle.__init__(dock, fields)
        return handle
    except Exception:
        if getattr(handle, 'group', None) is not None:
            handle.close()
        raise


# -- handle positions for the MCP input tools (PLAN-024 W7-X1) --------------------------------------------------------
# ui_state lists every live handle of the open tool with the view pixel to press and a drag path, so an agent can
# drag a handle with input_pointer instead of guessing where it is (W7-E-008).

#: Where a drag may grab a linear handle, in dragger units along its +axis, best first. Coin's Translate1 bar is
#: only 0.1 units thick (about 2 px) and a press must hit it exactly (a pick radius widens lines, not faces); its
#: arrowhead cone (1.0..1.5, 0.25 radius) is the widest part. W7-X1 live: on a Shell handle a press 0.6 units out
#: missed the bar while one on the cone took it.
LINEAR_GRABS = (1.15, 1.3, 1.05, 0.0, 0.3, 0.6, 0.85)
#: The radius (dragger units) an angle handle is grabbed at: Coin's rotate-disc pick disc is 1.733 wide.
DISC_GRAB = 1.2
#: Where an angle drag may start on its disc or ring, degrees from the dragger's local X, best first (45 keeps it
#: off the triad's arrows), and how far the suggested drag turns it.
ARC_STARTS = (45.0, 135.0, 225.0, 315.0, 22.5, 67.5, 112.5, 157.5)
ARC_SWEEP = 40.0
#: Length of the suggested linear drag, view pixels.
DRAG_PIXELS = 60.0
#: A handle whose drag spans fewer pixels than this points at the camera: a drag cannot move it.
EDGE_ON_PIXELS = 4.0


def _along(origin, axis, k):
    return tuple(float(o) + k * float(a) for o, a in zip(origin, axis))


def _px(point):
    return [round(float(point[0]), 1), round(float(point[1]), 1)]


def _whole(point):
    """A press point as whole pixels: the viewer picks at the integer pixel an event carries."""
    return [float(round(float(point[0]))), float(round(float(point[1])))]


def _screen_step(a, b):
    """((ux, uy), length) of view pixels *a* -> *b*."""
    dx, dy = float(b[0]) - float(a[0]), float(b[1]) - float(a[1])
    length = sqrt(dx * dx + dy * dy)
    return ((dx / length, dy / length) if length > 1e-9 else (0.0, 0.0)), length


def _first_taken(candidates, takes):
    """(candidate, True) for the first candidate whose press point *takes* confirms, else (the first, False);
    *takes* None (no pick test): (the first, None)."""
    if takes is None:
        return candidates[0], None
    for candidate in candidates:
        if takes(candidate['pixel']):
            return candidate, True
    return candidates[0], False


def linear_handle_geometry(origin, axis, scale, project, share=1.0, takes=None):
    """View geometry of a linear handle: world *origin* and unit *axis* (the way its value grows), *scale* mm per
    dragger unit, *project* world (x, y, z) -> view pixels (x, y), *share* the part of a drag its value takes,
    *takes* pixel -> whether a press there takes this handle (None: not tested).

    ``pixel`` is where to press (the first of ``LINEAR_GRABS`` that *takes* confirms), ``drag_path`` a
    press-move-release that grows the value, ``pixels_per_mm`` the pointer travel per mm of value near the handle,
    ``grabbable`` the pick test's verdict."""
    centre = project(origin)
    (ux, uy), reach = _screen_step(centre, project(_along(origin, axis, scale)))
    _unit, per_mm = _screen_step(centre, project(_along(origin, axis, 1.0)))
    candidates = [{'pixel': _whole(project(_along(origin, axis, k * scale)))} for k in LINEAR_GRABS]
    chosen, grabbable = _first_taken(candidates, takes)
    x, y = chosen['pixel']
    return {'pixel': chosen['pixel'], 'centre': _px(centre), 'increase': [round(ux, 4), round(uy, 4)],
            'pixels_per_mm': round(per_mm * share, 4) if per_mm > 1e-9 else None,
            'edge_on': reach < EDGE_ON_PIXELS, 'grabbable': grabbable,
            'drag_path': [[x, y], _px((x + ux * DRAG_PIXELS, y + uy * DRAG_PIXELS))]}


def angle_handle_geometry(origin, u, v, radius, project, steps=8, takes=None):
    """View geometry of an angle handle (a disc or ring about ``u x v`` through *origin*, *radius* mm): the press
    point (the first of ``ARC_STARTS`` that *takes* confirms) and an arc ``ARC_SWEEP`` degrees on from it that
    grows the angle (the dragger's positive turn takes *u* to *v*)."""
    def at(degrees_):
        a = degrees_ * pi / 180.0
        return project(tuple(float(o) + radius * (cos(a) * float(p) + sin(a) * float(q))
                             for o, p, q in zip(origin, u, v)))

    candidates = [{'pixel': _whole(at(start)), 'start': start} for start in ARC_STARTS]
    chosen, grabbable = _first_taken(candidates, takes)
    start = chosen['start']
    path = [chosen['pixel']] + [_px(at(start + ARC_SWEEP * index / steps)) for index in range(1, steps + 1)]
    centre = project(origin)
    span = min(_screen_step(centre, project(_along(origin, w, radius)))[1] for w in (u, v))
    return {'pixel': chosen['pixel'], 'centre': _px(centre), 'edge_on': span < EDGE_ON_PIXELS,
            'grabbable': grabbable, 'drag_path': path}


def _transform_frame(coin, transform):
    """(origin, scale, turn) of a handle's SoTransform; *turn* maps a dragger-local vector to the world."""
    origin = tuple(float(c) for c in transform.translation.getValue().getValue())
    scale = float(transform.scaleFactor.getValue().getValue()[0])
    rotation = transform.rotation.getValue()

    def turn(vector):
        return tuple(float(c) for c in rotation.multVec(coin.SbVec3f(*vector)).getValue())

    return origin, scale, turn


def _handle_row(coin, transform, kind, project, takes, share=1.0, radius=DISC_GRAB):
    origin, scale, turn = _transform_frame(coin, transform)
    if kind == 'angle':
        return {'role': 'angle', **angle_handle_geometry(origin, turn((1, 0, 0)), turn((0, 1, 0)), radius * scale,
                                                        project, takes=takes)}
    row = {'role': 'linear', **linear_handle_geometry(origin, turn((1, 0, 0)), scale, project, share, takes)}
    if kind == 'number':  # SM-45: a drag of one handle length is handle_scale, not mm
        row['pixels_per_mm'] = None
    return row


def describe_handles(owner, project, takes=None):
    """The live handles of a tool's handle *owner* (``attach``'s result): one row each with ``id``, ``option`` (the
    options-panel field it drives), ``role`` (linear or angle), the view pixel to press and a drag path that grows
    the value. *takes* (dragger, pixel) -> whether a press at that view pixel takes that dragger (the viewer's pick
    test); None leaves ``grabbable`` None and every press point at its first candidate."""
    if isinstance(owner, MoveHandle):
        owner = owner.__dict__.get('active')
    if owner is None or getattr(owner, 'closed', True):
        return []

    def test(node):
        return None if takes is None else (lambda pixel: takes(node, pixel))

    pill = getattr(owner, 'pill', None)  # BUG-3684 / BUG-3914: the box a value is typed into is not in view_capture
    in_pill = (pill._field_name() if pill is not None and pill.widget is not None and pill.widget.isVisible()
               else None)

    def value_box(name):
        return 'FoamCADFloatingPillValue' if name == in_pill else None

    rows = []
    if isinstance(owner, MoveTriadHandle):
        for transform, dragger in zip(owner.transforms, list(owner.draggers)):
            name, axis = owner.draggers[dragger], owner.dragger_axes.get(dragger)
            turning = dragger in owner.rotation_draggers
            widget, units = owner.fields[name]
            rows.append({'id': 'rotation_' + axis if turning else name, 'option': name, 'axis': axis,
                         'value': widget.value(), 'unit': units.currentText() if units is not None
                         else ('deg' if turning else 'mm'), 'moving': owner.moving and owner.active_name == name,
                         'value_box': value_box(name),
                         **_handle_row(owner.coin, transform, 'angle' if turning else 'length', project,
                                       test(dragger), radius=_ROTATION_RING_RADIUS)})
        return rows
    layer = getattr(owner, 'layer', None)
    for handle in [owner] + list(getattr(owner, 'companions', ()) or ()):
        transform = getattr(handle, 'axis_transform', None)
        if getattr(handle, 'closed', True) or handle.dragger is None or transform is None:
            continue
        field = handle.fields[handle.name]
        key = handle.name + ('_other' if handle.mirror else '')
        widget, units = handle.dock._foamcad_fields[handle.name]
        rows.append({'id': key, 'option': handle.name, 'label': field.label, 'letter': handle.letter,
                     'value': widget.value(),
                     'unit': units.currentText() if units else {'angle': 'deg', 'number': ''}.get(field.kind, 'mm'),
                     'moving': bool(handle.moving),
                     'canvas_label': 'FoamCADCanvasLabel_' + key if key in getattr(layer, 'entries', {}) else None,
                     'value_box': None if handle.mirror else value_box(handle.name),
                     **_handle_row(handle.coin, transform, field.kind, project, test(handle.dragger),
                                   share=handle.share)})
    return rows
