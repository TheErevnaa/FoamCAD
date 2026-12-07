# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2025-2026 OficineRobotica -- light gizmo geometry, modified for FoamCAD (PLAN-028 SR-1, PA)
"""The geometry of the light gizmos, as plain tuples: no Coin, no Qt, unit-tested headless.

Where every handle stands (``spot_grips``, ``point_grips``, ``sun_grips``), what a press hits on screen
(``pick``), and what a drag of each handle makes of the light (``drag_values``). The sun has no position of
its own: its icon, compass and arc stand on a circle round the model's cached box (``extent_of``).
"""

from __future__ import annotations

import math

AXES = {"axis-x": (1.0, 0.0, 0.0), "axis-y": (0.0, 1.0, 0.0), "axis-z": (0.0, 0.0, 1.0)}
# upstream Gizmos/interaction.py and light_gizmo.py (PLAN-028 PA, GZ09/GZ22)
BADGE_R = 22    # hit radius (logical px) of a light's icon
GRIP_R = 14     # of a round grip
ARROW_R = 8     # distance to an arrow
PLANE_R = 11    # of the ground-plane square
DRAG_START = 4  # px a press must travel before it drags
ARROW_PX = 78   # length of the move arrows on screen
CONE_MAX = 89.0


def add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def mul(a, k):
    return tuple(x * k for x in a)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def length(a):
    return math.sqrt(dot(a, a))


def unit(a, fallback=(0.0, 0.0, -1.0)):
    n = length(a)
    return mul(a, 1.0 / n) if n > 1e-12 else tuple(fallback)


def perpendiculars(axis):
    """(axis, a, b): `axis` normalised and two unit vectors square to it and to each other."""
    axis = unit(axis)
    ref = (0.0, 0.0, 1.0) if abs(axis[2]) < 0.95 else (1.0, 0.0, 0.0)
    a = unit(cross(axis, ref))
    return axis, a, unit(cross(axis, a))


def extent_of(box):
    """(centre on the floor, lowest z, horizontal radius) of a scene box; a 50 mm stage when there is none."""
    if not box:
        return (0.0, 0.0, 0.0), 0.0, 50.0
    centre = ((box[0] + box[3]) / 2.0, (box[1] + box[4]) / 2.0, box[2])
    return centre, box[2], max(0.5 * math.hypot(box[3] - box[0], box[4] - box[1]), 5.0)


def hit_plane(ray, point, normal):
    """Where the ray (origin, direction) meets the plane through `point` square to `normal`; None if parallel."""
    origin, direction = ray
    den = dot(direction, normal)
    if abs(den) < 1e-9:
        return None
    return add(origin, mul(direction, dot(sub(point, origin), normal) / den))


def closest_on_line(ray, point, axis):
    """Parameter t of the point of the line point + t * axis closest to the ray; None if they are parallel."""
    o, d = ray
    w = sub(point, o)
    a, b, c = dot(axis, axis), dot(axis, d), dot(d, d)
    e, f = dot(axis, w), dot(d, w)
    den = a * c - b * b
    if abs(den) < 1e-12:
        return None
    return (b * f - c * e) / den


def seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


# ------------------------------------------------------------------------------------------------ handles

def spot_grips(location, target, cut_off_angle):
    """Handles of a spot light: its badge, the target and the cone grip on the ring; plus the ring and radius."""
    axis = sub(target, location)
    dist = max(length(axis), 1e-6)
    _axis, a, b = perpendiculars(axis)
    radius = dist * math.tan(math.radians(min(max(cut_off_angle, 1.0), CONE_MAX)))
    ring = [add(target, add(mul(a, math.cos(t) * radius), mul(b, math.sin(t) * radius)))
            for t in (i * 2.0 * math.pi / 72 for i in range(72))]
    return {"badge": tuple(location), "target": tuple(target), "cone": add(target, mul(a, radius))}, ring, radius


def point_grips(location, extent):
    """Handles of a point light: its badge and the foot of the drop line on the model's floor."""
    _centre, zmin, _radius = extent
    return {"badge": tuple(location), "foot": (location[0], location[1], min(zmin, location[2]))}


def sun_geometry(extent, azimuth, elevation):
    """(compass centre, compass radius, ground direction, source direction) of a sun at (azimuth, elevation)."""
    c, _zmin, radius = extent
    r = radius * 1.15
    az, el = math.radians(azimuth), math.radians(elevation)
    ground = (math.sin(az), math.cos(az), 0.0)
    source = add(mul(ground, math.cos(el)), (0.0, 0.0, math.sin(el)))
    return c, r, ground, source


def sun_grips(extent, azimuth, elevation):
    """Handles of a sun: its badge above the model on the side it shines from, the azimuth grip on the compass
    and the elevation grip at the top of the arc; plus the arc points."""
    c, r, ground, source = sun_geometry(extent, azimuth, elevation)
    el = math.radians(elevation)
    arc = [add(c, mul(add(mul(ground, math.cos(e)), (0.0, 0.0, math.sin(e))), r))
           for e in (el * i / 40.0 for i in range(41))]
    return {"badge": add(c, mul(source, r * 1.55)), "azimuth": add(c, mul(ground, r)), "elevation": arc[-1],
            "center": c}, arc


def arrow_tips(location, scale):
    """The tips of the three move arrows and the ground-plane square, `scale` world units per arrow length."""
    out = {name: add(location, mul(axis, 0.92 * scale)) for name, axis in AXES.items()}
    out["plane"] = add(location, (0.47 * scale, 0.47 * scale, 0.0))
    return out


# ------------------------------------------------------------------------------------------------ picking

def _handles(kind, screen, pos, k):
    """The handle of a selected light under `pos` other than its badge: its grips first, then (spot, point) its
    move arrows and ground square; None when nothing is in reach."""
    best = None

    def consider(name, d, limit):
        nonlocal best
        if d <= limit * k and (best is None or d < best[0]):
            best = (d, name)

    for name in ("target", "cone", "azimuth", "elevation"):
        if name in screen:
            consider(name, math.dist(screen[name], pos), GRIP_R)
    if best is None and kind != "Directional" and "badge" in screen:
        centre = screen["badge"]
        for name in AXES:
            if name in screen:
                tip = screen[name]
                start = (centre[0] + (tip[0] - centre[0]) * 0.3, centre[1] + (tip[1] - centre[1]) * 0.3)
                consider(name, seg_dist(pos, start, tip), ARROW_R)
        if "plane" in screen:
            consider("plane", math.dist(screen["plane"], pos), PLANE_R)
    return best[1] if best else None


def pick(kind, selected, screen, pos, k=1.0):
    """The handle of one light under the viewport position `pos`, or None.

    `screen` maps a handle name to its viewport position (``badge``; and when the light is selected its grips,
    the ``axis-*`` tips and ``plane``). A selected light's handles come first; any shown light's badge can be
    hit (a press on it selects the light, as upstream)."""
    if selected:
        found = _handles(kind, screen, pos, k)
        if found is not None:
            return found
    if "badge" in screen and math.dist(screen["badge"], pos) <= BADGE_R * k:
        return "badge"
    return None


def pick_all(items, pos, k=1.0):
    """(light name, handle) under `pos` among `items` [(name, kind, selected, screen)], or None.

    Upstream order: the handles of the selected lights first (they sit on top of everything), then the nearest
    badge of any light."""
    for name, kind, selected, screen in items:
        if selected:
            found = _handles(kind, screen, pos, k)
            if found is not None:
                return name, found
    best = None
    for name, _kind, _selected, screen in items:
        if "badge" in screen:
            d = math.dist(screen["badge"], pos)
            if d <= BADGE_R * k and (best is None or d < best[0]):
                best = (d, name)
    return (best[1], "badge") if best else None


def drags(kind, grip) -> bool:
    """Whether a press on `grip` of a light of `kind` can drag: a sun moves with its two grips only (its badge
    selects it)."""
    return not (grip == "badge" and kind == "Directional")


def cursor_of(grip):
    """The pointer over a handle (upstream): 'pointing' over a badge, 'size_all' over a grip, None elsewhere."""
    if grip is None:
        return None
    return "pointing" if grip == "badge" else "size_all"


def ghost_grip(grip) -> bool:
    """Whether a drag of `grip` shows a ghost badge where the light was (a move: badge, arrow, ground square)."""
    return grip in ("badge", "plane") or grip in AXES


def compass_marks(centre, radius):
    """The four compass ticks [(inner, outer)] and the N E S W letter positions of a sun's compass (upstream:
    ticks from r to 1.08 r, letters at 1.2 r)."""
    ticks, letters = [], {}
    for letter, deg in zip("NESW", (0.0, 90.0, 180.0, 270.0)):
        d = (math.sin(math.radians(deg)), math.cos(math.radians(deg)), 0.0)
        ticks.append((add(centre, mul(d, radius)), add(centre, mul(d, radius * 1.08))))
        letters[letter] = add(centre, mul(d, radius * 1.2))
    return ticks, letters


def cone_frame(location, target, cut_off_angle):
    """(translation, axis, height, bottom radius) of the SoCone drawing a spot's beam: the apex at the light, the
    base on the target ring (an SoCone points up +Y, its centre half-way up)."""
    axis = sub(location, target)
    dist = max(length(axis), 1e-6)
    radius = dist * math.tan(math.radians(min(max(cut_off_angle, 1.0), CONE_MAX)))
    return mul(add(location, target), 0.5), axis, dist, radius


# ------------------------------------------------------------------------------------------------ drags

def drag_values(grip, start, ray, view_direction, extent):
    """The light properties a drag of `grip` gives at `ray`, from the light's properties at the press (`start`:
    Location, Target, CutOffAngle, ... and, for a move, ``offset`` and ``t0`` from ``begin_drag``); {} when the
    ray misses."""
    if grip in ("badge", "plane"):
        normal = (0.0, 0.0, 1.0) if grip == "plane" else view_direction
        hit = hit_plane(ray, start["Location"], normal)
        return {} if hit is None else {"Location": add(hit, start.get("offset", (0.0, 0.0, 0.0)))}
    if grip in AXES:
        t = closest_on_line(ray, start["Location"], AXES[grip])
        return {} if t is None else {"Location": add(start["Location"], mul(AXES[grip], t - start.get("t0", 0.0)))}
    if grip == "target":
        hit = hit_plane(ray, start["Target"], view_direction)
        if hit is None or length(sub(hit, start["Location"])) < 1e-6:
            return {}
        return {"Target": hit}
    if grip == "cone":
        location, target = start["Location"], start["Target"]
        axis = sub(target, location)
        dist = length(axis)
        hit = hit_plane(ray, target, axis)
        if hit is None or dist < 1e-9:
            return {}
        angle = math.degrees(math.atan(length(sub(hit, target)) / dist))
        return {"CutOffAngle": min(max(angle, 1.0), CONE_MAX)}
    if grip in ("azimuth", "elevation"):
        c, _r, ground, _source = sun_geometry(extent, start["Azimuth"], start["Elevation"])
        if grip == "azimuth":
            hit = hit_plane(ray, c, (0.0, 0.0, 1.0))
            if hit is None:
                return {}
            v = sub(hit, c)
            if math.hypot(v[0], v[1]) < 1e-9:
                return {}
            return {"Azimuth": math.degrees(math.atan2(v[0], v[1])) % 360.0}
        hit = hit_plane(ray, c, cross(ground, (0.0, 0.0, 1.0)))
        if hit is None:
            return {}
        v = sub(hit, c)
        return {"Elevation": min(max(math.degrees(math.atan2(v[2], dot(v, ground))), 0.0), 90.0)}
    return {}


def begin_drag(grip, start, ray, view_direction):
    """`start` plus what a move drag keeps from its press: the offset from the hit point to the light (badge,
    plane) or the axis parameter of the press (an arrow)."""
    out = dict(start)
    if grip in ("badge", "plane"):
        normal = (0.0, 0.0, 1.0) if grip == "plane" else view_direction
        hit = hit_plane(ray, start["Location"], normal)
        out["offset"] = sub(start["Location"], hit) if hit is not None else (0.0, 0.0, 0.0)
    elif grip in AXES:
        out["t0"] = closest_on_line(ray, start["Location"], AXES[grip]) or 0.0
    return out


#: facade key of each property a drag changes (CAD.SCENE.LIGHT.SET takes the snake-case keys)
DRAG_KEYS = {"Location": "location", "Target": "target", "CutOffAngle": "cut_off_angle", "Azimuth": "azimuth",
             "Elevation": "elevation"}


def drag_params(light_name, changes):
    """The one CAD.SCENE.LIGHT.SET a finished drag commits."""
    params = {"light": light_name}
    for name, value in changes.items():
        key = DRAG_KEYS.get(name)
        if key is not None:
            params[key] = [float(v) for v in value] if isinstance(value, tuple) else float(value)
    return params


def chip_text(grip, values):
    """The read-out next to a dragged handle."""
    if grip == "cone":
        return "Cone %d°" % round(values["CutOffAngle"])
    if grip == "azimuth":
        return "Azimuth %d°" % round(values["Azimuth"])
    if grip == "elevation":
        return "Elevation %d°" % round(values["Elevation"])
    if grip == "target":
        return "Target"
    x, y, z = values["Location"]
    return "X %.1f   Y %.1f   Z %.1f" % (x, y, z)
