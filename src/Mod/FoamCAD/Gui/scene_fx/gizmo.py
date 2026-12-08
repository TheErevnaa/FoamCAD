# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2025-2026 OficineRobotica -- light gizmos and their interaction (ShowRoom Gizmos/light_gizmo.py,
# Gizmos/interaction.py), modified for FoamCAD (PLAN-028 SR-1, PA)
"""The light gizmos in the 3D views, and dragging them.

A selected light shows a badge (an SoImage painted by ``gizmo_images``: a glyph per kind, a constant size on
screen, over the model): hover (halo and thin ring), selected (halo and ring), greyed when the light is off. A light
that is not selected shows nothing (BUG-4634: the badges of every light were a distraction, and stayed on lights
hidden in the tree); pick it in the Structure tree's Scene folder. A selected light also shows its handles:

* spot: move arrows along X, Y, Z and a square to move it on the ground plane, the axis to its target, the ring
  where the cone meets the target, a target grip (with a dot) and a cone-angle grip on the ring, and the beam
  as a translucent cone that the model hides (depth tested, the layer's ``depth`` group);
* point: the move arrows and square, and a dashed drop line to the model's floor that reads its height;
* sun: a compass round the model with its N E S W ticks and letters, an azimuth grip on it with a dashed base
  line, an elevation arc with its grip, and the ray to the model.

The handles keep their size on screen (images, and arrows rescaled when the camera moves). The gizmo nodes
cannot be picked (``SoPickStyle UNPICKABLE``): FoamCAD's own selection never sees them, and an event filter on
the view does its own hit test on the handles' screen positions (``gizmo_math.pick_all``): the selected
lights' handles first, then the badge of any shown light. A press on a badge selects that light, a
double-click opens its light panel; the pointer turns into a hand over a badge and size-all over a grip.

A drag changes only Coin fields on each mouse move (the gizmo and the light node, ``SceneDisplay.live``) and
shows a read-out chip, and for a move a ghost badge where the light was; on release it commits one
``CAD.SCENE.LIGHT.SET`` (one undo step). Esc puts the light back and commits nothing.
Snapping a spot's target to the surface under the pointer is one pick, on release, when the SnapTarget
preference is on. The GUI-thread time of each move is kept in ``MOVE_MS`` (and recorded as the stall
monitor's ``scene_gizmo_move`` stage) for the PLAN-028 measurement.
"""

from __future__ import annotations

import math
import time
import weakref
from collections import deque

from foamcad.scene import model as m

from . import gizmo_math as g

#: GUI-thread milliseconds of the last drag moves (PLAN-028: measured by the GUI check)
MOVE_MS: deque = deque(maxlen=4096)
#: fix-Q: every live view hook, so the application's Esc handling can tell that a handle drag owns the Esc
_HOOKS: weakref.WeakSet = weakref.WeakSet()
WARM = (0.95, 0.65, 0.17)
ACCENT = (0.04, 0.44, 0.84)
INK = (0.12, 0.14, 0.19)
SLATE = (0.36, 0.39, 0.44)
CONE_COLOUR = (1.0, 0.80, 0.42)
AXIS_COLOURS = {"axis-x": (0.90, 0.28, 0.30), "axis-y": (0.18, 0.62, 0.37), "axis-z": (0.24, 0.48, 0.98)}


def _pref(key):
    try:
        import FoamApp

        group = FoamApp.ParamGet(m.PREFERENCES_PATH)
        default = m.GUI_PREFERENCES[key]
        if isinstance(default, bool):
            return group.GetBool(key, default)
        if isinstance(default, float):  # PLAN-028 PB: FontScale and the other number preferences
            return group.GetFloat(key, default)
        if isinstance(default, int):
            return group.GetInt(key, default)
        return group.GetString(key, default)
    except Exception:  # noqa: BLE001 - plain CPython
        return m.GUI_PREFERENCES[key]


def size_factor() -> float:
    return m.GIZMO_SIZES.get(str(_pref("GizmoSize")), 1.0)


# ---------------------------------------------------------------------------------------------- Coin parts
def _marker(coin, colour, index):  # pragma: no cover - Coin
    sep = coin.SoSeparator()
    base = coin.SoBaseColor()
    base.rgb.setValue(*colour)
    coords = coin.SoCoordinate3()
    coords.point.setValue(0, 0, 0)
    marker = coin.SoMarkerSet()
    marker.markerIndex = index
    for node in (base, coords, marker):
        sep.addChild(node)
    return sep, coords, base


def _lines(coin, colour, width=2.0, pattern=0xFFFF):  # pragma: no cover - Coin
    sep = coin.SoSeparator()
    base = coin.SoBaseColor()
    base.rgb.setValue(*colour)
    style = coin.SoDrawStyle()
    style.lineWidth = width
    style.linePattern = pattern
    coords = coin.SoCoordinate3()
    lines = coin.SoLineSet()
    for node in (base, style, coords, lines):
        sep.addChild(node)
    return sep, coords, lines


def _set_line(coords, lines, points, closed=False):  # pragma: no cover - Coin
    points = [tuple(p) for p in points]
    if closed and points:
        points.append(points[0])
    coords.point.setNum(0)
    if points:
        coords.point.setValues(0, len(points), points)
        lines.numVertices.setValues(0, 1, [len(points)])
    else:
        lines.numVertices.setNum(0)


def _arrows(coin):  # pragma: no cover - Coin
    """Unit-length move arrows and the ground square; a SoScale makes one unit ARROW_PX pixels."""
    group = coin.SoSeparator()
    style = coin.SoDrawStyle()
    style.lineWidth = 3.0
    group.addChild(style)
    for name, axis in g.AXES.items():
        arm = coin.SoSeparator()
        base = coin.SoBaseColor()
        base.rgb.setValue(*AXIS_COLOURS[name])
        arm.addChild(base)
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, 2, [tuple(0.3 * c for c in axis), tuple(0.84 * c for c in axis)])
        arm.addChild(coords)
        line = coin.SoLineSet()
        line.numVertices.setValue(2)
        arm.addChild(line)
        head = coin.SoSeparator()
        tf = coin.SoTransform()
        tf.translation.setValue(*(0.92 * c for c in axis))
        tf.rotation.setValue(coin.SbRotation(coin.SbVec3f(0, 1, 0), coin.SbVec3f(*axis)))
        head.addChild(tf)
        cone = coin.SoCone()
        cone.bottomRadius = 0.07
        cone.height = 0.18
        head.addChild(cone)
        arm.addChild(head)
        group.addChild(arm)
    plane = coin.SoSeparator()
    material = coin.SoMaterial()
    material.diffuseColor.setValue(*AXIS_COLOURS["axis-z"])
    material.transparency = 0.55
    plane.addChild(material)
    coords = coin.SoCoordinate3()
    coords.point.setValues(0, 4, [(0.36, 0.36, 0), (0.58, 0.36, 0), (0.58, 0.58, 0), (0.36, 0.58, 0)])
    plane.addChild(coords)
    face = coin.SoFaceSet()
    face.numVertices.setValue(4)
    plane.addChild(face)
    group.addChild(plane)
    return group


def _image_at(paint, *args, **kw):  # pragma: no cover - Coin
    """A separator with a translation and an SoImage painted by `paint`; (group, translation, image)."""
    from pivy import coin

    from . import gizmo_images as images

    group = coin.SoSeparator()
    tr = coin.SoTranslation()
    image = images.make(paint, *args, **kw)
    group.addChild(tr)
    group.addChild(image)
    return group, tr, image


def _spot_cone(coin):  # pragma: no cover - Coin
    """The spot's beam (upstream): the sides of a cone, unlit warm, 80 % transparent, depth tested."""
    sep = coin.SoSeparator()
    unlit = coin.SoLightModel()
    unlit.model = coin.SoLightModel.BASE_COLOR
    sep.addChild(unlit)
    material = coin.SoMaterial()
    material.diffuseColor.setValue(*CONE_COLOUR)
    material.transparency = 0.8
    sep.addChild(material)
    hints = coin.SoShapeHints()
    hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
    sep.addChild(hints)
    tf = coin.SoTransform()
    sep.addChild(tf)
    cone = coin.SoCone()
    cone.parts = coin.SoCone.SIDES
    sep.addChild(cone)
    return sep, tf, cone


class LightGizmo:  # pragma: no cover - Coin
    """The Coin nodes of one light's gizmo; ``grips`` holds the 3D points the hit test projects.

    ``root`` goes in the layer's annotation (over the model); ``cone_root`` (a spot's beam) in the layer's
    depth-tested group, so the model hides it."""

    def __init__(self, kind: str):
        from pivy import coin

        from . import gizmo_images as images

        self.kind = kind
        self.selected = False
        self.hover = None
        self.values: dict = {}
        self.grips: dict = {}
        self.arrow_scale = 10.0
        self._painted: dict = {}
        self.root = coin.SoSwitch()
        body = coin.SoSeparator()
        self.root.addChild(body)
        self.cone_root = coin.SoSwitch()
        if kind == m.KIND_SPOT:
            sep, self.cone_tf, self.cone = _spot_cone(coin)
            self.cone_root.addChild(sep)
        self.sel_sw = coin.SoSwitch()
        body.addChild(self.sel_sw)
        handles = coin.SoSeparator()
        self.sel_sw.addChild(handles)
        if kind in (m.KIND_POINT, m.KIND_SPOT):
            if kind == m.KIND_SPOT:
                sep, self.axis_c, self.axis_l = _lines(coin, INK, 2.0, 0xF0F0)
                handles.addChild(sep)
                sep, self.ring_c, self.ring_l = _lines(coin, WARM, 2.0, 0xFF00)
                handles.addChild(sep)
                sep, self.target_tr, self.target_img = _image_at(images.handle, images.ACCENT, dot=images.ACCENT)
                handles.addChild(sep)
                sep, self.cone_tr, self.cone_img = _image_at(images.handle, images.WARM)
                handles.addChild(sep)
            else:
                small = {0.8: coin.SoMarkerSet.CIRCLE_FILLED_5_5}.get(size_factor(),
                                                                     coin.SoMarkerSet.CIRCLE_FILLED_7_7)
                sep, self.drop_c, self.drop_l = _lines(coin, INK, 2.0, 0xF0F0)
                handles.addChild(sep)
                sep, self.foot_c, _ = _marker(coin, INK, small)
                handles.addChild(sep)
            arrows = coin.SoSeparator()
            self.arrows_tr = coin.SoTranslation()
            self.arrows_scale = coin.SoScale()
            arrows.addChild(self.arrows_tr)
            arrows.addChild(self.arrows_scale)
            arrows.addChild(_arrows(coin))
            handles.addChild(arrows)
        else:
            sep, self.compass_c, self.compass_l = _lines(coin, SLATE, 1.6, 0xCCCC)
            handles.addChild(sep)
            sep, self.ticks_c, self.ticks_l = _lines(coin, SLATE, 2.0)
            handles.addChild(sep)
            sep, self.base_c, self.base_l = _lines(coin, SLATE, 1.6, 0xF0F0)
            handles.addChild(sep)
            sep, self.arc_c, self.arc_l = _lines(coin, WARM, 3.0)
            handles.addChild(sep)
            sep, self.ray_c, self.ray_l = _lines(coin, WARM, 2.0, 0xFF00)
            handles.addChild(sep)
            self.letters = {}
            for letter in "NESW":
                sep, tr, _img = _image_at(images.label, letter, dark=False, size=14)
                handles.addChild(sep)
                self.letters[letter] = tr
            sep, self.az_tr, self.az_img = _image_at(images.handle, images.ACCENT)
            handles.addChild(sep)
            sep, self.el_tr, self.el_img = _image_at(images.handle, images.WARM)
            handles.addChild(sep)
        self.drag_sw = coin.SoSwitch()
        body.addChild(self.drag_sw)
        drag = coin.SoSeparator()
        self.drag_sw.addChild(drag)
        self.ghost_sw = coin.SoSwitch()
        drag.addChild(self.ghost_sw)
        sep, self.ghost_tr, _ghost = _image_at(images.badge, kind, "ghost")
        self.ghost_sw.addChild(sep)
        sep, self.chip_tr, self.chip = _image_at(images.label, " ", pad_left=30)
        self.chip.horAlignment = coin.SoImage.LEFT
        self.chip.vertAlignment = coin.SoImage.BOTTOM
        drag.addChild(sep)
        sep, self.badge_tr, self.badge = _image_at(images.badge, kind, "idle")
        body.addChild(sep)
        self._painted["badge"] = "idle"

    def update(self, values: dict, extent, selected: bool) -> None:
        from pivy import coin

        self.values, self.selected = dict(values), bool(selected)
        show = bool(values.get("ShowManipulator", True)) and self.selected  # BUG-4634: only a selected light
        self.root.whichChild = coin.SO_SWITCH_ALL if show else coin.SO_SWITCH_NONE
        sel = coin.SO_SWITCH_ALL if self.selected else coin.SO_SWITCH_NONE
        self.sel_sw.whichChild = sel
        self.cone_root.whichChild = sel if show else coin.SO_SWITCH_NONE
        if self.kind in (m.KIND_POINT, m.KIND_SPOT):
            location = tuple(values.get("Location", (0.0, 0.0, 100.0)))
            if self.kind == m.KIND_SPOT:
                target = tuple(values.get("Target", (0.0, 0.0, 0.0)))
                angle = float(values.get("CutOffAngle", 45.0))
                grips, ring, _r = g.spot_grips(location, target, angle)
                _set_line(self.axis_c, self.axis_l, [location, grips["target"]])
                _set_line(self.ring_c, self.ring_l, ring, closed=True)
                self.target_tr.translation.setValue(*grips["target"])
                self.cone_tr.translation.setValue(*grips["cone"])
                middle, axis, height, radius = g.cone_frame(location, target, angle)
                self.cone_tf.translation.setValue(*middle)
                self.cone_tf.rotation.setValue(coin.SbRotation(coin.SbVec3f(0, 1, 0), coin.SbVec3f(*axis)))
                self.cone.height = height
                self.cone.bottomRadius = radius
            else:
                grips = g.point_grips(location, extent)
                _set_line(self.drop_c, self.drop_l, [location, grips["foot"]])
                self.foot_c.point.setValue(*grips["foot"])
            self.arrows_tr.translation.setValue(*location)
            s = self.arrow_scale
            self.arrows_scale.scaleFactor.setValue(s, s, s)
            grips.update(g.arrow_tips(location, s))
        else:
            azimuth, elevation = float(values.get("Azimuth", 0.0)), float(values.get("Elevation", 45.0))
            grips, arc = g.sun_grips(extent, azimuth, elevation)
            c, r, _ground, _source = g.sun_geometry(extent, azimuth, elevation)
            _set_line(self.compass_c, self.compass_l,
                      [g.add(c, (math.sin(t) * r, math.cos(t) * r, 0.0))
                       for t in (i * 2.0 * math.pi / 96 for i in range(96))], closed=True)
            ticks, letters = g.compass_marks(c, r)
            points = [p for pair in ticks for p in pair]
            self.ticks_c.point.setNum(0)
            self.ticks_c.point.setValues(0, len(points), points)
            self.ticks_l.numVertices.setValues(0, 4, [2, 2, 2, 2])
            for letter, at in letters.items():
                self.letters[letter].translation.setValue(*at)
            _set_line(self.base_c, self.base_l, [c, grips["azimuth"]])
            _set_line(self.arc_c, self.arc_l, arc)
            _set_line(self.ray_c, self.ray_l, [grips["badge"], c])
            self.az_tr.translation.setValue(*grips["azimuth"])
            self.el_tr.translation.setValue(*grips["elevation"])
        self.badge_tr.translation.setValue(*grips["badge"])
        self.grips = grips
        self._paint()

    def _grip_images(self):
        from . import gizmo_images as images

        if self.kind == m.KIND_SPOT:
            return [("target", self.target_img, images.ACCENT, images.ACCENT),
                    ("cone", self.cone_img, images.WARM, None)]
        if self.kind == m.KIND_DIRECTIONAL:
            return [("azimuth", self.az_img, images.ACCENT, None), ("elevation", self.el_img, images.WARM, None)]
        return []

    def _paint(self) -> None:
        """Repaint the badge and the grips whose state (selected, hover, off) changed."""
        from . import gizmo_images as images

        state = images.badge_state(self.selected, self.hover == "badge", bool(self.values.get("on", True)))
        if self._painted.get("badge") != state:
            images.badge(self.badge, self.kind, state)
            self._painted["badge"] = state
        if not self.selected:
            return
        for name, node, colour, dot in self._grip_images():
            want = "hover" if self.hover == name else "idle"
            if self._painted.get(name) != want:
                images.handle(node, colour, want, dot=dot)
                self._painted[name] = want

    def set_hover(self, grip) -> None:
        if grip != self.hover:
            self.hover = grip
            self._paint()

    def set_arrow_scale(self, world_per_unit: float) -> bool:
        if world_per_unit <= 0 or abs(world_per_unit - self.arrow_scale) <= 1e-6 * world_per_unit:
            return False
        self.arrow_scale = world_per_unit
        return True

    def show_chip(self, text, at, ghost=None) -> None:
        """While dragging: the read-out chip next to `at`, and a ghost badge at `ghost` (where the light was)."""
        from pivy import coin

        from . import gizmo_images as images

        self.ghost_sw.whichChild = coin.SO_SWITCH_NONE if ghost is None else coin.SO_SWITCH_ALL
        if ghost is not None:
            self.ghost_tr.translation.setValue(*ghost)
        if at is not None:
            self.chip_tr.translation.setValue(*at)
        images.label(self.chip, text, pad_left=30)
        self.drag_sw.whichChild = coin.SO_SWITCH_ALL

    def hide_chip(self) -> None:
        from pivy import coin

        self.drag_sw.whichChild = coin.SO_SWITCH_NONE


# ---------------------------------------------------------------------------------------------- layer
class GizmoLayer:  # pragma: no cover - Coin / GUI
    """The gizmos of one document's lights, shared by its 3D views, and one event hook per view."""

    def __init__(self, display):
        from pivy import coin

        self.display = display
        from . import nodes

        self.root = coin.SoSeparator()
        self.root.ref()
        self._released = False
        body = nodes.skip_bounding_group()  # a light's badge far from the model never widens "fit all"
        self.root.addChild(body)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        body.addChild(pick)
        model = coin.SoLightModel()
        model.model = coin.SoLightModel.BASE_COLOR
        body.addChild(model)
        self.depth = coin.SoSeparator()  # depth tested: a spot's beam, hidden by the model (GZ13)
        body.addChild(self.depth)
        self.top = coin.SoAnnotation()
        body.addChild(self.top)
        self.gizmos: dict = {}
        self.selected: set = set()
        self.hooks: dict = {}
        self.hover = None  # (light name, handle) under the pointer

    def extent(self):
        from . import scene_box as bounds

        doc = self.display.document()
        return g.extent_of(bounds.box(doc) if doc is not None else None)

    def sync(self, lights) -> None:
        names = {light.Name for light in lights}
        for name in [n for n in self.gizmos if n not in names]:
            self._drop(self.gizmos.pop(name))
        extent = self.extent()
        for light in lights:
            kind = str(light.Kind)
            gizmo = self.gizmos.get(light.Name)
            if gizmo is None or gizmo.kind != kind:
                if gizmo is not None:
                    self._drop(gizmo)
                gizmo = self.gizmos[light.Name] = LightGizmo(kind)
                self.top.addChild(gizmo.root)
                self.depth.addChild(gizmo.cone_root)
            gizmo.update(self.display.values[light.Name], extent, light.Name in self.selected)

    def _drop(self, gizmo) -> None:
        self.top.removeChild(gizmo.root)
        self.depth.removeChild(gizmo.cone_root)

    def set_hover(self, found) -> bool:
        """Show `found` (light name, handle) as hovered, or nothing; whether it changed."""
        if found == self.hover:
            return False
        self.hover = found
        for name, gizmo in self.gizmos.items():
            gizmo.set_hover(found[1] if found and found[0] == name else None)
        return True

    def pick_items(self, screen_of) -> list:
        """[(name, kind, selected, screen)] of the shown gizmos for ``gizmo_math.pick_all``; `screen_of` projects
        a 3D point. An unselected light offers only its badge."""
        items = []
        for name, gizmo in self.gizmos.items():
            selected = name in self.selected
            if not selected or not gizmo.values.get("ShowManipulator", True) or "badge" not in gizmo.grips:
                continue  # BUG-4634: an unselected light is not drawn, so it takes no press
            grips = gizmo.grips if selected else {"badge": gizmo.grips["badge"]}
            items.append((name, gizmo.kind, selected, {key: screen_of(p) for key, p in grips.items()}))
        items.sort(key=lambda item: not item[2])  # the selected lights' handles first
        return items

    def refresh(self) -> None:
        """The cached model box or the selection changed: redraw from the stored values."""
        extent = self.extent()
        for name, gizmo in self.gizmos.items():
            if name in self.display.values:
                gizmo.update(self.display.values[name], extent, name in self.selected)
        for hook in self.hooks.values():
            hook.rescale()

    def set_selected(self, names) -> None:
        names = set(names) & set(self.gizmos)
        if names != self.selected:
            self.selected = names
            self.refresh()

    def show_values(self, name, values) -> None:
        gizmo = self.gizmos.get(name)
        if gizmo is not None:
            gizmo.update(values, self.extent(), name in self.selected)

    def hook(self, view) -> None:
        from . import nodes

        key = nodes.node_address(view.getSceneGraph())  # fix-Q: id() of a fresh wrapper hooked the view again
        if key not in self.hooks:
            try:
                self.hooks[key] = ViewHook(view, self)
            except Exception:  # noqa: BLE001 - a view without a Qt viewport (offscreen) only draws the gizmos
                pass

    def release(self) -> None:
        for hook in self.hooks.values():
            hook.release()
        self.hooks.clear()
        if not self._released:  # BUG-4455: the root's ref() from __init__ held every gizmo node and image
            self._released = True
            self.gizmos.clear()
            self.root.unref()


# ---------------------------------------------------------------------------------------------- dragging
def dragging() -> bool:
    """A light handle is being dragged in some view (gestures: then Esc belongs to the drag)."""
    return any(hook.drag is not None for hook in list(_HOOKS))


def pointer_taken() -> bool:
    """A light gizmo took the last left press (a drag, or a badge press that only selected): gestures must not
    read its moves and release as a box selection of the empty space under it."""
    return any(hook.drag is not None or hook.held for hook in list(_HOOKS))


def press_taken_at(view, x, y):  # pragma: no cover - GUI
    """BUG-4421: (light name, handle) a plain left press at *view* pixel (x, y) (logical, from the viewport's top
    left) goes to, or None. The view's own hook answers with the pick its event filter makes on a press, so the
    probe and the click agree: the filter takes the press before Coin, its gizmos being unpickable to a ray."""
    from . import nodes

    key = nodes.node_address(view.getSceneGraph())
    for hook in list(_HOOKS):
        try:
            if nodes.node_address(hook.view.getSceneGraph()) != key or not hook.layer.gizmos:
                continue
            ratio = hook.widget.devicePixelRatioF()
            return hook._pick((float(x) * ratio, float(hook.widget.height() - y) * ratio - 1.0))
        except RuntimeError:  # a closed view's hook
            continue
    return None


def cancel_drag() -> bool:
    """Esc during a handle drag, wherever the focus is: the light goes back, nothing is committed."""
    cancelled = False
    for hook in list(_HOOKS):
        drag, hook.drag = hook.drag, None
        if drag is not None:
            drag.cancel()
            cancelled = True
    return cancelled


def _ray(view, x, y):  # pragma: no cover - GUI
    """(origin, direction) of the line of sight through Coin viewport pixel x, y."""
    p = tuple(view.getPoint(int(x), int(y)))
    d = g.unit(tuple(view.getViewDirection()))
    if view.getCameraType() == "Perspective":
        c = tuple(view.getCameraNode().position.getValue())
        direction = g.sub(p, c)
        if g.length(direction) > 1e-12:
            return c, g.unit(direction)
    return g.sub(p, g.mul(d, 1e6)), d


def _screen(view, point):  # pragma: no cover - GUI
    x, y = tuple(view.getPointOnViewport(_vector(*[float(c) for c in point])))[:2]
    return float(x), float(y)


class Drag:  # pragma: no cover - GUI
    """One drag of one handle: Coin-only moves, one commit on release, nothing on Esc."""

    def __init__(self, hook, name, grip, pos):
        self.hook, self.name, self.grip, self.press = hook, name, grip, pos
        display = hook.layer.display
        self.kind = display.kinds[name]
        self.stored = dict(display.values[name])
        self.view_direction = g.unit(tuple(hook.view.getViewDirection()))
        start = {k: tuple(v) if isinstance(v, (list, tuple)) else v for k, v in self.stored.items()}
        self.start = g.begin_drag(grip, start, _ray(hook.view, *pos), self.view_direction)
        self.changes: dict = {}
        self.started = grip != "badge"
        self.last_pos = pos

    def move(self, pos):
        t0 = time.perf_counter()
        if not self.started:
            if math.dist(pos, self.press) < g.DRAG_START:
                return
            self.started = True
        self.last_pos = pos
        layer = self.hook.layer
        changes = g.drag_values(self.grip, self.start, _ray(self.hook.view, *pos), self.view_direction,
                                layer.extent())
        if changes:
            try:
                linked = m.link_light(self.kind, self.stored, changes)
            except m.SceneError:
                linked = None
            if linked is not None:
                self.changes = changes
                layer.display.live(self.name, linked)
                gizmo = layer.gizmos[self.name]
                shown = {**self.stored, **linked}
                at = gizmo.grips.get(self.grip if self.grip in gizmo.grips else "badge")
                ghost = self.start.get("Location") if g.ghost_grip(self.grip) else None
                gizmo.show_chip(_tr(g.chip_text(self.grip, shown)), at, ghost)
        ms = (time.perf_counter() - t0) * 1000.0
        MOVE_MS.append(ms)
        try:
            from .. import stall_monitor

            stall_monitor.record("scene_gizmo_move", "scene_fx.gizmo", ms)
        except Exception:  # noqa: BLE001 - no monitor running
            pass

    def _snap(self):
        """One pick on release: the model point under the pointer, for a spot's target (SnapTarget)."""
        if self.grip != "target" or not _pref("SnapTarget"):
            return
        try:
            info = self.hook.view.getObjectInfo((int(self.last_pos[0]), int(self.last_pos[1])))
        except Exception:  # noqa: BLE001
            info = None
        if not info:  # the gizmos cannot be picked: what is hit is the model
            return
        point = (float(info["x"]), float(info["y"]), float(info["z"]))
        if g.length(g.sub(point, self.start["Location"])) > 1e-6:
            self.changes = {"Target": point}

    def finish(self):
        gizmo = self.hook.layer.gizmos.get(self.name)
        if gizmo is not None:
            gizmo.hide_chip()
        if not (self.started and self.changes):
            return None
        self._snap()
        from ..commands import invoke

        return invoke(m.OP_LIGHT_SET, **g.drag_params(self.name, self.changes))

    def cancel(self):
        gizmo = self.hook.layer.gizmos.get(self.name)
        if gizmo is not None:
            gizmo.hide_chip()
        self.hook.layer.display.show_stored(self.name)


def _tr(text):
    try:
        from ..i18n import tr

        return tr(text)
    except Exception:  # noqa: BLE001
        return text


class ViewHook:  # pragma: no cover - GUI
    """The Qt event filter of one 3D view: hit test, drags, Esc; and the arrow size from its camera."""

    def __init__(self, view, layer):
        from pivy import coin
        from PySide import QtCore

        self.view, self.layer = view, layer
        self.drag = None
        self.held = False  # fix-Q: a press that selected a light and drags nothing keeps its moves and release
        self._last_pos = (0.0, 0.0)
        graphics = view.graphicsView()
        self.widget = graphics.viewport()
        hook = weakref.ref(self)  # BUG-4455: the filter is the widget's child; it must not keep the hook alive

        class Filter(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                try:
                    alive = hook()
                    return bool(alive.event(event)) if alive is not None else False
                except Exception:  # noqa: BLE001 - a gizmo must never break the view
                    return False

        self.filter = Filter(self.widget)
        _HOOKS.add(self)
        self.widgets = (self.widget, graphics)
        for widget in self.widgets:
            widget.installEventFilter(self.filter)
        self.camera = None
        from . import nodes

        self.sensor = nodes.weak_sensor("SoNodeSensor", self._camera_moved, coin)  # BUG-4455: pivy pins a callback
        self.watch_camera()

    def _camera_moved(self, _data, _sensor):
        self.rescale()

    def watch_camera(self):
        try:
            camera = self.view.getCameraNode()
        except Exception:  # noqa: BLE001
            return
        if camera is not self.camera:
            self.sensor.detach()
            self.camera = camera
            self.sensor.attach(camera)

    def rescale(self):
        """Keep the selected lights' arrows ARROW_PX long on screen."""
        try:
            right = tuple(self.view.getCameraOrientation().multVec(_vector(1, 0, 0)))
        except Exception:  # noqa: BLE001
            return
        k = size_factor()
        for name in self.layer.selected:
            gizmo = self.layer.gizmos.get(name)
            if gizmo is None or gizmo.kind == m.KIND_DIRECTIONAL:
                continue
            location = tuple(self.layer.display.values.get(name, {}).get("Location", (0.0, 0.0, 0.0)))
            a, b = _screen(self.view, location), _screen(self.view, g.add(location, right))
            px = math.hypot(b[0] - a[0], b[1] - a[1])
            if px > 1e-9 and gizmo.set_arrow_scale(g.ARROW_PX * k * self.widget.devicePixelRatioF() / px):
                gizmo.update(gizmo.values, self.layer.extent(), gizmo.selected)

    def _coin_pos(self, event):
        p = event.position() if hasattr(event, "position") else event.pos()
        ratio = self.widget.devicePixelRatioF()
        return float(p.x()) * ratio, float(self.widget.height() - p.y()) * ratio - 1.0

    def _pick(self, pos):
        """(light name, handle) under `pos`: the selected lights' handles, then any shown light's badge."""
        k = self.widget.devicePixelRatioF() * size_factor()
        return g.pick_all(self.layer.pick_items(lambda point: _screen(self.view, point)), pos, k)

    def _hover(self, found) -> None:
        """Hover state on the gizmo and the pointer over it (upstream): a hand on a badge, size-all on a grip."""
        from PySide import QtCore

        if not self.layer.set_hover(found):
            return
        cursor = g.cursor_of(found[1] if found else None)
        if cursor is None:
            self.widget.unsetCursor()
        else:
            self.widget.setCursor(QtCore.Qt.PointingHandCursor if cursor == "pointing" else QtCore.Qt.SizeAllCursor)

    def _press(self, found, double: bool) -> bool:
        """A left press on a handle: select its light; a double-click opens the light panel; a press on a
        handle that drags starts the drag."""
        name, grip = found
        doc = self.layer.display.document()
        if doc is not None and self.layer.selected != {name}:
            from . import select

            select(doc, name)
        if double:
            light = doc.getObject(name) if doc is not None else None
            if light is not None:
                from .panels import open_light_panel

                open_light_panel(doc, light)
            return True
        kind = self.layer.display.kinds.get(name)
        if kind is not None and g.drags(kind, grip):
            self.drag = Drag(self, name, grip, self._last_pos)
        else:
            self.held = True  # a sun's badge: the view never sees half a click that would clear the selection
        return True

    def event(self, event):
        from PySide import QtCore

        kind = event.type()
        if kind == QtCore.QEvent.KeyPress:
            if self.drag is not None and event.key() == QtCore.Qt.Key_Escape:
                self.drag.cancel()
                self.drag = None
                return True
            return False
        if kind == QtCore.QEvent.Leave:
            if self.drag is None:
                self._hover(None)
            return False
        if kind not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick,
                        QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonRelease):
            return False
        if not self.layer.gizmos:
            return False
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
            if event.button() != QtCore.Qt.LeftButton:
                return False
            if event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier):
                return False  # FoamCAD's multi-selection and navigation shortcuts
            self.watch_camera()
            self.held = False
            pos = self._last_pos = self._coin_pos(event)
            found = self._pick(pos)
            if found is None:
                return False
            return self._press(found, kind == QtCore.QEvent.MouseButtonDblClick)
        if self.held:
            if kind == QtCore.QEvent.MouseMove and event.buttons() & QtCore.Qt.LeftButton:
                return True
            self.held = False
            if kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton:
                return True
        if self.drag is None:
            if kind == QtCore.QEvent.MouseMove and event.buttons() == QtCore.Qt.NoButton:
                self._hover(self._pick(self._coin_pos(event)))
            return False
        if kind == QtCore.QEvent.MouseMove:
            if not event.buttons() & QtCore.Qt.LeftButton:
                drag, self.drag = self.drag, None  # released outside the view
                drag.finish()
                return False
            self.drag.move(self._coin_pos(event))
            return True
        if event.button() == QtCore.Qt.LeftButton:
            drag, self.drag = self.drag, None
            drag.finish()
            return True
        return False

    def release(self):
        try:
            self.sensor.detach()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.widget.unsetCursor()
        except RuntimeError:  # the view closed
            pass
        for widget in self.widgets:
            try:
                widget.removeEventFilter(self.filter)
            except RuntimeError:  # the view closed
                pass


def _vector(x, y, z):  # pragma: no cover - GUI
    import FoamApp

    return FoamApp.Vector(x, y, z)
