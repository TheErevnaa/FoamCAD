# SPDX-License-Identifier: LGPL-2.1-or-later
"""Dimensions and unit literals for parameter expressions (CR-06 / PM-4).

A dimension is an exponent vector `(length, angle)` over FoamCAD's two base
quantities, stored canonically in millimetres and degrees (the units
`cad.units` already converts to). Area is `(2, 0)`, volume `(3, 0)`, a
dimensionless ratio `(0, 0)`. Pure: no FoamCAD, no kernel.
"""

from __future__ import annotations

import math

# These two tables repeat `cad.units`' (_LENGTH_TO_MM, _ANGLE_TO_DEG) on
# purpose: `cad` imports this package, so importing it back here is a cycle
# that breaks `foamcadcmd` start-up order. `Test/test_param_units.py` asserts
# they stay equal to the originals.
_LENGTH_TO_MM = {
    "mm": 1.0, "cm": 10.0, "dm": 100.0, "m": 1000.0, "km": 1_000_000.0,
    "um": 0.001, "nm": 1e-6, "in": 25.4, "inch": 25.4, "ft": 304.8,
    "foot": 304.8, "feet": 304.8, "thou": 0.0254, "mil": 0.0254,
}
_ANGLE_TO_DEG = {
    "deg": 1.0, "degree": 1.0, "degrees": 1.0, "rad": 57.29577951308232,
    "radian": 57.29577951308232, "radians": 57.29577951308232,
    "grad": 0.9, "gon": 0.9,
}

Dims = tuple  # (length exponent, angle exponent)

SCALAR: Dims = (0, 0)
LENGTH: Dims = (1, 0)
ANGLE: Dims = (0, 1)
AREA: Dims = (2, 0)
VOLUME: Dims = (3, 0)

#: Parameter `dimension` strings -> vectors. "" is a legacy spelling of scalar.
BY_NAME: dict[str, Dims] = {
    "": SCALAR,
    "scalar": SCALAR,
    "length": LENGTH,
    "angle": ANGLE,
    "area": AREA,
    "volume": VOLUME,
}

_NAMES = {v: k for k, v in BY_NAME.items() if k}

#: Canonical display unit per dimension (what a stored value is in).
CANONICAL_UNIT = {"length": "mm", "angle": "deg", "area": "mm2", "volume": "mm3"}


def vector_of(name: str) -> Dims:
    """The vector for a parameter's `dimension` string; unknown names are scalar."""
    return BY_NAME.get(str(name or "").strip().lower(), SCALAR)


def name_of(dims: Dims) -> str:
    """A readable name: 'length', 'angle', 'area', ... or 'length^1*angle^2'."""
    if dims in _NAMES:
        return _NAMES[dims]
    parts = []
    for label, power in zip(("length", "angle"), dims):
        if power:
            parts.append(label if power == 1 else "%s^%d" % (label, power))
    return "*".join(parts)


def add(a: Dims, b: Dims) -> Dims:
    return (a[0] + b[0], a[1] + b[1])


def sub(a: Dims, b: Dims) -> Dims:
    return (a[0] - b[0], a[1] - b[1])


def scale(a: Dims, n: int) -> Dims:
    return (a[0] * n, a[1] * n)


def _build_units() -> dict[str, tuple[float, Dims]]:
    table: dict[str, tuple[float, Dims]] = {}
    for unit, factor in _LENGTH_TO_MM.items():
        if not unit.isascii() or not unit.isidentifier():
            continue
        table[unit] = (factor, LENGTH)
        table[unit + "2"] = (factor ** 2, AREA)
        table[unit + "3"] = (factor ** 3, VOLUME)
    for unit, factor in _ANGLE_TO_DEG.items():
        if unit.isascii() and unit.isidentifier():
            table[unit] = (factor, ANGLE)
    return table


#: Unit literal -> (factor to canonical, dimension). 'in', 'inch', 'mm2', 'deg'...
UNITS: dict[str, tuple[float, Dims]] = _build_units()

#: Python identifiers a unit literal is rewritten to ("10 mm" -> "(10*_unit_mm)").
UNIT_PREFIX = "_unit_"

PI = math.pi
