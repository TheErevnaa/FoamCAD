# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-7 / SF-2: the 3D sketch tools' panel logic and click-to-place canvas session.

The pure part turns the panel's points text into ``CAD.SKETCH3D.*`` point specs and back. One point per
``;``-separated entry:

- ``x, y, z``: a free point (mm);
- ``Obj.VertexN``: coincident with a model vertex;
- ``Obj.EdgeN@t`` (0..1 along the edge) or ``Obj.EdgeN@x, y, z`` (the nearest point on the edge);
- ``Obj.FaceN@x, y, z``: on the face, nearest to that point;
- ``plane:Name@x, y, z`` (a datum plane object, or ``plane:Obj.FaceN@...`` for a planar face): the
  point projected onto the plane.

``Sketch3DSession`` lets a click in the 3D view add the point under the cursor, snapped in this order:
vertex (any vertex of the picked object within ``SNAP_PX`` of the click), edge, face, datum plane,
and finally the click plane chosen in the panel (``PLANE_LABELS``: the Draft work plane by default, the
view plane through the focal point, or a global XY/XZ/YZ plane); when the view looks along that plane, the
focal plane is used. Constraints (``Add constraint``) are solved by the op (BUG-950). Placed points
are drawn as markers with a polyline through them; the panel's preview draws the real result.
A drag still rotates the view; only a click places. Esc or Cancel drops the session; nothing is edited until Done, which is one undo step.
"""

from __future__ import annotations

from foamcad.cad.number_text import read_list
from . import surface_params as sp
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

KIND_LABELS = {"Line": "line", "Polyline": "polyline", "Spline": "spline", "Point": "point"}
EDIT_LABELS = {"Add element": "add", "Move point": "move_point", "Delete element": "delete",
               "Add constraint": "constrain", "Remove constraint": "unconstrain"}
EDIT_FIELDS = {"add": ("kind", "closed", "points"), "move_point": ("element", "point", "to"),
               "delete": ("element",), "constrain": ("constraint", "first", "second", "value", "axis"),
               "unconstrain": ("number",)}
#: Constraint kind label -> (op kind, takes second, value kind: None / "length" / "angle", takes axis).
CONSTRAINT_LABELS = {"Coincident": ("coincident", True, None, False), "Fix point": ("fix", False, None, False),
                     "Length": ("length", False, "length", False), "Along axis": ("axis", False, None, True),
                     "Parallel": ("parallel", True, None, False),
                     "Perpendicular": ("perpendicular", True, None, False),
                     "Angle": ("angle", True, "angle", False),
                     "Equal length": ("equal", True, None, False),
                     "Tangent": ("tangent", True, None, False)}
#: Click plane label -> key; "work" is the Draft working plane, "view" the plane facing the view.
PLANE_LABELS = {"Work plane": "work", "View plane": "view", "XY": "xy", "XZ": "xz", "YZ": "yz"}
_GLOBAL_PLANES = {"xy": (0.0, 0.0, 1.0), "xz": (0.0, 1.0, 0.0), "yz": (1.0, 0.0, 0.0)}
#: Screen distance (pixels) within which a click on an edge snaps to its end vertex.
SNAP_PX = 10.0
#: A press and release this close together (pixels) is a click, not a navigation drag.
CLICK_SLOP_PX = 4.0
#: Edges scanned for a snap, and the points each is cut into to measure the distance on screen.
EDGE_SCAN_LIMIT = 600
EDGE_SAMPLES = 16
MARKER_COLOUR = (0.95, 0.55, 0.1)


def _numbers(text, count, what):
    try:
        values = read_list(str(text), count)
    except ValueError:
        raise ValueError(tr("{what}: numbers separated by commas, e.g. 10, 0, 5").format(what=what)) from None
    if len(values) != count:
        raise ValueError(tr("{what}: {count} numbers separated by commas, e.g. 10, 0, 5; got {count2}").format(
                             what=what, count=count, count2=len(values)))
    return values


def _mm3(values):
    return [sp.mm(c) for c in values]


def parse_point_text(token):
    """One points-text entry -> a point spec for the op (lengths as mm Quantities)."""
    token = token.strip()
    if not token:
        raise ValueError(tr("an empty point; separate points with ';'"))
    head, _, tail = token.partition("@")
    head = head.strip()
    if head.startswith("plane:"):
        if not tail:
            raise ValueError(tr("{token!r}: a plane point is 'plane:Name@x, y, z'").format(token=token))
        return {"plane": head[len("plane:"):].strip(), "point": _mm3(_numbers(tail, 3, token))}
    if ".Vertex" in head:
        return {"vertex": head}
    if ".Edge" in head:
        if not tail:
            raise ValueError(tr("{token!r}: an edge point is 'Obj.EdgeN@t' (0..1) or 'Obj.EdgeN@x, y, z'").format(
                                 token=token))
        try:
            place = len(read_list(tail, 1)) == 1
        except ValueError:
            place = False
        if not place:
            return {"edge": head, "near": _mm3(_numbers(tail, 3, token))}
        return {"edge": head, "t": _numbers(tail, 1, token)[0]}
    if ".Face" in head:
        if not tail:
            raise ValueError(tr("{token!r}: a face point is 'Obj.FaceN@x, y, z'").format(token=token))
        return {"face": head, "near": _mm3(_numbers(tail, 3, token))}
    if tail:
        raise ValueError(tr("{token!r}: name a vertex, edge, face or 'plane:' before the '@'").format(token=token))
    return _mm3(_numbers(token, 3, token))


def parse_points_text(text):
    """The whole points field -> a list of point specs."""
    parts = [p for p in str(text).split(";") if p.strip()]
    return [parse_point_text(p) for p in parts]


def _g(v):
    return f"{v:.6g}"


def _gap(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def nearest_point_ref(elements, at):
    """PLAN-021 A4-18: 'element.point' (1-based) of the sketch point nearest *at*.

    *elements* is [(kind, closed, [(x, y, z), ...])] in the sketch's order, positions as solved."""
    best = None
    for e, (_kind, _closed, points) in enumerate(elements, 1):
        for n, p in enumerate(points, 1):
            gap = _gap(p, at)
            if best is None or gap < best[0]:
                best = (gap, f"{e}.{n}")
    return None if best is None else best[1]


def nearest_segment_ref(elements, at):
    """PLAN-021 A4-18: 'element.segment' (1-based) of the straight segment nearest *at*; segment n joins
    points n and n + 1, a closed polyline's last one closes it. Splines and points have no segments."""
    best = None
    for e, (kind, closed, points) in enumerate(elements, 1):
        if kind not in ("line", "polyline"):
            continue
        ends = list(zip(points, points[1:] + (points[:1] if closed and kind == "polyline" else [])))
        for n, (a, b) in enumerate(ends, 1):
            d = [y - x for x, y in zip(a, b)]
            length2 = sum(c * c for c in d) or 1e-30
            t = min(1.0, max(0.0, sum((q - x) * c for q, x, c in zip(at, a, d)) / length2))
            gap = _gap([x + t * c for x, c in zip(a, d)], at)
            if best is None or gap < best[0]:
                best = (gap, f"{e}.{n}")
    return None if best is None else best[1]


def format_snap(spec):
    """A placed point's text, the inverse of ``parse_point_text`` (numbers in mm)."""
    if isinstance(spec, (list, tuple)):
        return ", ".join(_g(c) for c in spec)
    if "vertex" in spec:
        return spec["vertex"]
    if "edge" in spec:
        return f"{spec['edge']}@{_g(spec['t'])}" if "t" in spec else f"{spec['edge']}@" + ", ".join(
            _g(c) for c in spec["near"])
    if "face" in spec:
        return f"{spec['face']}@" + ", ".join(_g(c) for c in spec["near"])
    return f"plane:{spec['plane']}@" + ", ".join(_g(c) for c in spec["point"])


def sketch_element(values):
    """The panel's kind/closed/points as an element dict for the op."""
    kind = KIND_LABELS[values["kind"]]
    points = parse_points_text(values["points"])
    element = {"kind": kind, "points": points}
    if values.get("closed") and kind in ("polyline", "spline"):
        element["closed"] = True
    return element


def create_payload(values):
    return {"elements": [sketch_element(values)], "name": str(values.get("name") or "Sketch3D").strip()}


def edit_payload(target, values):
    action = EDIT_LABELS[values["action"]]
    payload = {"target": target, "action": action}
    if action == "add":
        payload["element"] = sketch_element(values)
        return payload
    if action == "constrain":
        payload["constraint"] = constraint_spec(values)
        return payload
    if action == "unconstrain":
        payload["constraint"] = int(values["number"])
        return payload
    payload["element"] = int(values["element"])
    if action == "move_point":
        payload["point"] = int(values["point"])
        points = parse_points_text(values["to"])
        if len(points) != 1:
            raise ValueError(tr("Move point: type exactly one new point in 'To', or click one in the view"))
        payload["to"] = points[0]
    return payload


def _pair_text(text, what):
    try:
        e, n = (int(p) for p in str(text).replace(",", ".").split("."))
    except ValueError:
        raise ValueError(tr("{what}: element.number, e.g. 1.2 (element 1, point or segment 2)").format(
                             what=what)) from None
    return [e, n]


def constraint_spec(values):
    """The panel's constraint fields -> a CAD.SKETCH3D.EDIT constraint dict (points/segments as element.n)."""
    kind, second, value, axis = CONSTRAINT_LABELS[values["constraint"]]
    out = {"kind": kind, "a": _pair_text(values.get("first", ""), tr("First"))}
    if second:
        out["b"] = _pair_text(values.get("second", ""), tr("Second"))
    if value == "length":
        out["value"] = sp.mm(values.get("value", 0.0))
    elif value == "angle":
        out["value"] = f"{float(values.get('value', 0.0))} deg"
    if axis:
        out["axis"] = str(values.get("axis", "x")).lower()
    return out


def plane_of(key, work=None):
    """(origin, normal) of click plane *key*; *work* is the Draft work plane's (origin, normal), if any."""
    if key == "work":
        return work or ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    return (0.0, 0.0, 0.0), _GLOBAL_PLANES[key]


def ray_plane(near, direction, origin, normal):
    """Where the ray from *near* along *direction* meets the plane, or None when it runs along it."""
    d = sum(direction[k] * normal[k] for k in range(3))
    if abs(d) < 1e-6:
        return None
    s = sum((origin[k] - near[k]) * normal[k] for k in range(3)) / d
    return tuple(near[k] + s * direction[k] for k in range(3))


# --------------------------------------------------------------------- GUI


def _plain(point):
    return (float(point[0]), float(point[1]), float(point[2]))


class Sketch3DSession:  # pragma: no cover - GUI
    """Click-to-place points in the active view, with snapping, while a 3D sketch panel is open."""

    def __init__(self, view, on_point, status=None):
        from pivy import coin  # noqa: PLC0415
        from . import pole_editor as pe  # noqa: PLC0415

        self.coin, self.view = coin, view
        self.on_point = on_point  # (text) -> None; the panel appends it
        self.status = status or (lambda text: None)
        self.points = []  # the placed points, as positions
        self.enabled = True
        self.press_at, self.moved = None, 0.0
        self.last = None  # (spec, label) of the latest click
        self.last_at = None  # and its position
        self.plane = "work"  # a PLANE_LABELS value (BUG-952)
        self.root = coin.SoAnnotation()
        self.root.setName("FoamCADSketch3D")
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        self.root.addChild(pick)
        self.layers = coin.SoSeparator()
        self.root.addChild(self.layers)
        view.getSceneGraph().addChild(self.root)
        self.viewport = view.graphicsView().viewport()
        self.filter = pe._MouseFilter(self)
        self.viewport.installEventFilter(self.filter)

    # ------------------------------------------------------------ state

    def show(self, on):
        self.enabled = bool(on)
        self.draw()

    def set_points(self, points):
        """The positions the panel's text resolves to (drawn); [] clears."""
        self.points = list(points)
        self.draw()

    def draw(self):
        coin = self.coin
        self.layers.removeAllChildren()
        if not self.enabled or not self.points:
            return
        node = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor = MARKER_COLOUR
        coordinate = coin.SoCoordinate3()
        coordinate.point.setValues(0, len(self.points), self.points)
        markers = coin.SoMarkerSet()
        markers.markerIndex = coin.SoMarkerSet.CIRCLE_FILLED_9_9
        for child in (material, coordinate, markers):
            node.addChild(child)
        if len(self.points) > 1:
            lines = coin.SoLineSet()
            lines.numVertices.setValue(len(self.points))
            node.addChild(lines)
        self.layers.addChild(node)

    # ------------------------------------------------------------ snapping

    def _screen(self, p):
        x, y = self.view.getPointOnScreen(float(p[0]), float(p[1]), float(p[2]))
        return float(x), float(y)

    def _work_plane(self):
        """(origin, normal) of the Draft working plane, or None when Draft has none."""
        try:
            import WorkingPlane  # noqa: PLC0415

            wp = WorkingPlane.get_working_plane(update=False)
            return _plain(wp.position), _plain(wp.axis)
        except Exception:  # noqa: BLE001 - fall back to XY
            return None

    def _working_point(self, pixel):
        """Where the ray under *pixel* meets the chosen click plane (the focal plane when it cannot)."""
        focal = self.view.getPointOnFocalPlane(int(pixel[0]), int(pixel[1]))
        if self.plane == "view":
            return focal
        near = self.view.getPoint(int(pixel[0]), int(pixel[1]))
        direction = self.view.getViewDirection()
        hit = ray_plane(_plain(near), _plain(direction),
                        *plane_of(self.plane, self._work_plane() if self.plane == "work" else None))
        return focal if hit is None else hit

    @staticmethod
    def _shown_frame(info, obj):
        """BUG-4826: (what takes a point of *obj*'s shape to where the view draws it, whether *obj* itself stands
        there). It does not where the click hit a link's copy of it: a snap on that copy would name the original."""
        from foamcad.cad.partdesign import container_frame  # noqa: PLC0415

        frame = container_frame(obj)
        parent, sub = info.get("ParentObject"), info.get("SubName") or ""
        if parent is None or "." not in sub:
            return frame, True
        shown = parent.getSubObject(sub.rpartition(".")[0] + ".", retType=3)
        own = getattr(obj, "Placement", None)
        if shown is None or own is None or shown.isSame(frame.multiply(own), 1e-7):
            return frame, True
        return shown.multiply(own.inverse()), False

    def _edge_hit(self, shape, pixel, frame):
        """(edge number, point) of the edge of *shape* (drawn through *frame*) nearest the click when within SNAP_PX,
        else None."""
        best = None
        for index, edge in enumerate(shape.Edges[:EDGE_SCAN_LIMIT], 1):
            points = [_plain(frame.multVec(p)) for p in edge.discretize(Number=EDGE_SAMPLES)]
            screen = [self._screen(p) for p in points]
            for i in range(len(points) - 1):
                (ax, ay), (bx, by) = screen[i], screen[i + 1]
                length = (bx - ax) ** 2 + (by - ay) ** 2
                s = 0.0 if length == 0.0 else max(0.0, min(1.0, ((pixel[0] - ax) * (bx - ax)
                                                                  + (pixel[1] - ay) * (by - ay)) / length))
                gap = (ax + s * (bx - ax) - pixel[0]) ** 2 + (ay + s * (by - ay) - pixel[1]) ** 2
                if gap <= SNAP_PX ** 2 and (best is None or gap < best[0]):
                    near = tuple(points[i][k] + s * (points[i + 1][k] - points[i][k]) for k in range(3))
                    best = (gap, index, near)
        return None if best is None else (best[1], best[2])

    def snap_at(self, pixel):
        """(point spec, position, label) for a click at a Coin *pixel*."""
        import FoamApp  # noqa: PLC0415

        info = self.view.getObjectInfo((int(pixel[0]), int(pixel[1])))
        if not info:
            at = _plain(self._working_point(pixel))
            return list(at), at, "working plane"
        obj = FoamApp.ActiveDocument.getObject(info["Object"])
        at = (float(info["x"]), float(info["y"]), float(info["z"]))
        sub = info.get("Component") or ""
        shape = getattr(obj, "Shape", None)
        has_shape = shape is not None and not shape.isNull() and (shape.Vertexes or shape.Edges)
        if obj is not None and not has_shape and hasattr(obj, "Placement"):
            return {"plane": obj.Name, "point": list(at)}, at, f"datum plane {obj.Name}"
        if obj is None or not sub:
            return list(at), at, "free"
        frame, itself = self._shown_frame(info, obj)
        for index, vertex in enumerate(shape.Vertexes, 1):  # a vertex within SNAP_PX wins over edge and face
            corner = _plain(frame.multVec(vertex.Point))
            x, y = self._screen(corner)
            if (x - pixel[0]) ** 2 + (y - pixel[1]) ** 2 <= SNAP_PX ** 2:
                if not itself:
                    return list(corner), corner, "free"
                return {"vertex": f"{obj.Name}.Vertex{index}"}, corner, f"vertex {obj.Name}.Vertex{index}"
        hit = self._edge_hit(shape, pixel, frame)
        if not itself:
            at = at if hit is None else hit[1]
            return list(at), at, "free"
        if hit is not None:  # an edge within SNAP_PX of the click wins over the face behind it
            return {"edge": f"{obj.Name}.Edge{hit[0]}", "near": list(hit[1])}, hit[1], f"edge {obj.Name}.Edge{hit[0]}"
        if sub.startswith("Edge"):  # the kernel turns near into the edge parameter when the point is made
            return {"edge": f"{obj.Name}.{sub}", "near": list(at)}, at, f"edge {obj.Name}.{sub}"
        if sub.startswith("Face"):
            return {"face": f"{obj.Name}.{sub}", "near": list(at)}, at, f"face {obj.Name}.{sub}"
        return list(at), at, "free"

    # ------------------------------------------------------------ mouse

    def press(self, pixel, shift=False):
        """A left press: remembered, not claimed, so a drag still rotates the view."""
        self.press_at = tuple(pixel) if self.enabled else None
        self.moved = 0.0
        return False

    def move(self, pixel):
        if getattr(self, "press_at", None) is not None:
            self.moved = max(self.moved, abs(pixel[0] - self.press_at[0]) + abs(pixel[1] - self.press_at[1]))
        return False

    def release(self):
        """A left release after a press that did not drag (a click) places the point."""
        at, self.press_at = getattr(self, "press_at", None), None
        if self.enabled and at is not None and self.moved <= CLICK_SLOP_PX:
            self.click(at)
        return False

    def click(self, pixel):
        """Place the point under *pixel* (also what a check calls)."""
        try:
            spec, at, label = self.snap_at(pixel)
        except Exception as exc:  # noqa: BLE001 - shown; the click places nothing
            self.status(f"3D sketch: cannot place a point here ({kernel_words(exc)})")
            return None
        self.last, self.last_at = (spec, label), at
        self.status(f"3D sketch: point at {label}  ({_g(at[0])}, {_g(at[1])}, {_g(at[2])})")
        self.on_point(format_snap(spec))
        return spec

    def close(self):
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


def own_point(screens, pixel):
    """BUG-4658: which point already placed a click lands on: "first" (close the curve, from three points), "last"
    (a double click adds nothing) or None. *screens*: the placed points' pixels, in order (pure)."""
    def near(at):
        return (at[0] - pixel[0]) ** 2 + (at[1] - pixel[1]) ** 2 <= SNAP_PX ** 2

    if screens and near(screens[-1]):
        return "last"
    return "first" if len(screens) > 2 and near(screens[0]) else None


class ClickSession(Sketch3DSession):  # pragma: no cover - GUI
    """BUG-4658: Spline, Polyline and Helix by clicking: each click gives ``place(position)``; on the first point it
    gives ``close()`` when there is one. While it runs a click selects nothing, so the form keeps its target."""

    def __init__(self, view, name, place, closes=None, status=None, paused=None):
        self.name, self.place, self.closes = name, place, closes
        self.paused = paused or (lambda: False)
        super().__init__(view, lambda _text: place(self.last_at), status)
        self.select(False)

    def select(self, on):
        # F-13-6: asked of the view each time. A kept field outlives the view's scene graph and is then freed memory.
        try:
            mode = self.view.getSceneGraph().getField("selectionMode")
        except (AttributeError, RuntimeError):  # the view is closed
            return
        if mode is not None:
            mode.set("ON" if on else "OFF")

    def click(self, pixel):
        hit = own_point([self._screen(p) for p in self.points], pixel)
        if hit == "first" and self.closes is not None:
            self.closes()
            return None
        if hit == "last":
            return None
        said, self.status = self.status, lambda _text: None
        try:
            return super().click(pixel)
        finally:
            self.status = said

    def press(self, pixel, shift=False):
        self.select(self.paused())  # a Pick button of the form is armed: this click is its pick
        if self.paused():
            self.press_at = None
            return False
        return super().press(pixel, shift)

    def close(self):
        self.select(True)
        super().close()


def start_clicks(dock, name, place, closes=None):  # pragma: no cover - GUI
    """Run a `ClickSession` in the active view while *dock* is open; None without a 3D view."""
    import FoamGui  # noqa: PLC0415
    from . import pole_editor as pe  # noqa: PLC0415

    view = getattr(FoamGui.ActiveDocument, "ActiveView", None)
    if view is None or not hasattr(view, "getObjectInfo"):
        return None
    session = pe.attach(dock, ClickSession(view, name, place, closes, paused=dock._foamcad_picking))
    dock._foamcad_places_clicks = lambda: session.filter is not None and session.enabled
    return session


__all__ = ["ClickSession", "own_point", "start_clicks", "CONSTRAINT_LABELS", "EDIT_FIELDS", "EDIT_LABELS", "KIND_LABELS", "PLANE_LABELS", "constraint_spec",
           "plane_of", "ray_plane", "SNAP_PX", "Sketch3DSession", "CLICK_SLOP_PX", "create_payload",
           "edit_payload", "format_snap", "nearest_point_ref", "nearest_segment_ref", "parse_point_text",
           "parse_points_text", "sketch_element"]
