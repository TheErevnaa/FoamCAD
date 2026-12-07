# SPDX-License-Identifier: LGPL-2.1-or-later
"""Zebra and isophote stripes from the normal and the view (SM-31). Read-only.

The plan asks for stripes from the normal and the view or light, never from
surface UV, so a seam shows the way it would under a striped light. This
module is the arithmetic and the reference for the GUI's fragment shader
(`Gui/zebra.py`), which evaluates the same phase at every pixel:

* **zebra** uses the *reflection* of the eye ray (the view direction for an
  orthographic camera, the ray to the point for a perspective one). The
  environment is a cylinder of light bars about the bar axis ``a``; a
  direction's position on it is its angle around ``a``. A tangent-plane break
  (G1) bends the reflection and so offsets the stripes; a curvature break (G2)
  kinks them.
* **isophote** uses the *normal*. A stripe is a band of equal angle between
  the normal and the light direction ``a``.

``stripes`` dark bands per 180 degrees of that angle; ``width`` is the dark
fraction of each period. Screen directions are fixed to the camera (the shader
works in eye space); world axes are reached by rotating the eye-space vector
with the camera orientation.

Nothing here touches FoamCAD.
"""

from __future__ import annotations

import math

STYLES = ("zebra", "isophote")
#: Screen directions are camera-fixed; x/y/z are world axes.
DIRECTIONS = ("screen_x", "screen_y", "view", "x", "y", "z")
SCREEN_DIRECTIONS = ("screen_x", "screen_y", "view")
DEFAULTS = {"style": "zebra", "stripes": 10, "width": 0.5, "direction": "screen_x"}
STRIPES_RANGE = (1, 100)
WIDTH_RANGE = (0.05, 0.95)
#: Grey levels of the dark and light bands.
DARK, LIGHT = 20, 235

_AXES = {"screen_x": (1.0, 0.0, 0.0), "screen_y": (0.0, 1.0, 0.0), "view": (0.0, 0.0, 1.0),
         "x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
#: The zebra seam sits opposite ``c``: for screen bars that is a reflection
#: running away from the viewer, which only grazing (silhouette) faces make.
_ZEBRA_CENTRE = {"screen_x": (0.0, 0.0, 1.0), "screen_y": (0.0, 0.0, 1.0), "view": (0.0, 1.0, 0.0),
                 "x": (0.0, 0.0, 1.0), "y": (0.0, 0.0, 1.0), "z": (0.0, -1.0, 0.0)}


def options(values=None) -> dict:
    """The validated options, defaults filled in; ValueError names the bad one."""
    values = dict(values or {})
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise ValueError(f"unknown zebra option(s) {unknown}; use {sorted(DEFAULTS)}")
    result = {**DEFAULTS, **values}
    if result["style"] not in STYLES:
        raise ValueError(f"zebra style must be one of {list(STYLES)}")
    if result["direction"] not in DIRECTIONS:
        raise ValueError(f"zebra direction must be one of {list(DIRECTIONS)}")
    stripes = result["stripes"]
    if isinstance(stripes, bool) or not isinstance(stripes, int) or not (
            STRIPES_RANGE[0] <= stripes <= STRIPES_RANGE[1]):
        raise ValueError("zebra stripes must be a whole number %d..%d" % STRIPES_RANGE)
    width = result["width"]
    if isinstance(width, bool) or not isinstance(width, (int, float)) or not (
            WIDTH_RANGE[0] <= width <= WIDTH_RANGE[1]):
        raise ValueError("zebra width (dark fraction) must be %.2f..%.2f" % WIDTH_RANGE)
    result["width"] = float(width)
    return result


def world_fixed(opts: dict) -> bool:
    """Whether the stripes stay with the model (world axis) rather than the camera."""
    return opts["direction"] not in SCREEN_DIRECTIONS


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    return tuple(c / n for c in v)


def _frame(opts):
    """(a, b, c): the stripe axis and, for zebra, the plane the angle is taken in."""
    a = _AXES[opts["direction"]]
    c = _ZEBRA_CENTRE[opts["direction"]]
    b = (a[1] * c[2] - a[2] * c[1], a[2] * c[0] - a[0] * c[2], a[0] * c[1] - a[1] * c[0])
    return a, b, c


def stripe_phase(direction, opts: dict) -> float:
    """Stripe periods from the reference angle to *direction* (any length).

    A direction is dark where the fractional part is below ``width``.
    """
    d = _unit(direction)
    a, b, c = _frame(opts)
    if opts["style"] == "isophote":
        angle = math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(d, a)))))
    else:
        angle = math.atan2(sum(x * y for x, y in zip(d, b)), sum(x * y for x, y in zip(d, c)))
    return angle / math.pi * opts["stripes"]


def is_dark(direction, opts: dict) -> bool:
    phase = stripe_phase(direction, opts)
    return phase - math.floor(phase) < opts["width"]


def reflect(view, normal):
    """Reflection of the eye ray *view* about the unit *normal* (OpenGL's rule)."""
    n = _unit(normal)
    k = 2.0 * sum(x * y for x, y in zip(view, n))
    return tuple(v - k * m for v, m in zip(view, n))


def shader_parameters(opts: dict) -> dict:
    """The fragment shader's uniforms for these options (`Gui/zebra.py`)."""
    a, b, c = _frame(opts)
    return {"axis": a, "across": b, "centre": c, "stripes": float(opts["stripes"]),
            "width": opts["width"], "isophote": int(opts["style"] == "isophote"),
            "world": int(world_fixed(opts))}
