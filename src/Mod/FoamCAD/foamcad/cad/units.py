# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unit handling for CAD parameters (Master Plan 5.1, 6.2).

5.1 and 6.2 both require "exact numeric input and units" throughout the Model
workspace. Contract A.3 enforces that at the Facade boundary by rejecting bare
floats; this module is what turns an accepted `Quantity` into a number the
geometry kernel can use.

FoamCAD's internal length unit is millimetres and its internal angle unit is
degrees. Every conversion funnels through here rather than being open-coded at
each call site, because a scale factor duplicated across twenty handlers is a
scale factor that will eventually disagree with itself.

Pure Python: no FoamCAD import, so unit logic is testable on a bare
interpreter.
"""

from __future__ import annotations

from math import isfinite

from ..facade.envelope import Quantity

#: Length units -> millimetres (FoamCAD's internal length unit).
_LENGTH_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "dm": 100.0,
    "m": 1000.0,
    "km": 1_000_000.0,
    "um": 0.001,
    "µm": 0.001,
    "nm": 1e-6,
    "in": 25.4,
    "inch": 25.4,
    '"': 25.4,
    "ft": 304.8,
    "foot": 304.8,
    "feet": 304.8,
    "thou": 0.0254,
    "mil": 0.0254,
}

#: Angle units -> degrees (FoamCAD's internal angle unit).
_ANGLE_TO_DEG: dict[str, float] = {
    "deg": 1.0,
    "degree": 1.0,
    "degrees": 1.0,
    "°": 1.0,
    "rad": 57.29577951308232,
    "radian": 1.0 * 57.29577951308232,
    "radians": 57.29577951308232,
    "grad": 0.9,
    "gon": 0.9,
}

#: Dimensionless units, accepted so counts and ratios can still be Quantities.
_SCALAR_UNITS: frozenset[str] = frozenset({"", "1", "-", "x", "count", "ratio"})


class UnitError(ValueError):
    """A quantity carried a unit this dimension does not accept.

    Deliberately loud. A silently mis-converted length produces a plausible
    wrong answer that survives to a report, which is the failure Contract A.3
    exists to prevent -- catching the bare float only helps if the unit itself
    is then honoured.
    """

    #: Always the caller's value: the Facade reports it as INVALID_INPUT (BUG-230).
    error_code = "INVALID_INPUT"


def _lookup(quantity: Quantity, table: dict[str, float], dimension: str) -> float:
    unit = quantity.unit.strip()
    factor = table.get(unit) or table.get(unit.lower())
    if factor is None:
        known = ", ".join(sorted({u for u in table if u.isascii()}))
        raise UnitError(
            f"{quantity} is not a valid {dimension}: unit {unit!r} is unknown. "
            f"Known {dimension} units: {known}"
        )
    return _finite(quantity, float(quantity.value) * factor, dimension)


def _finite(quantity: Quantity, value: float, dimension: str) -> float:
    # NaN and infinity reach OCCT as coordinates and crash the process (IF-01).
    if not isfinite(value):
        raise UnitError(f"{quantity} is not a valid {dimension}: the value must be finite")
    return value


def to_mm(quantity: Quantity) -> float:
    """Convert a length Quantity to millimetres."""
    if not isinstance(quantity, Quantity):
        raise UnitError(
            f"expected a Quantity with an explicit unit, got {type(quantity).__name__} "
            f"({quantity!r}). Contract A.3 forbids unit-bare dimensional values."
        )
    return _lookup(quantity, _LENGTH_TO_MM, "length")


def to_deg(quantity: Quantity) -> float:
    """Convert an angle Quantity to degrees."""
    if not isinstance(quantity, Quantity):
        raise UnitError(
            f"expected a Quantity with an explicit unit, got {type(quantity).__name__} "
            f"({quantity!r}). Contract A.3 forbids unit-bare dimensional values."
        )
    return _lookup(quantity, _ANGLE_TO_DEG, "angle")


def to_mm3(quantity: Quantity) -> float:
    """Convert a volume Quantity ('mm3', 'mm^3', 'cm³', 'in3', ...) to mm³."""
    if not isinstance(quantity, Quantity):
        raise UnitError(
            f"expected a Quantity with an explicit unit, got {type(quantity).__name__} "
            f"({quantity!r}). Contract A.3 forbids unit-bare dimensional values."
        )
    unit = quantity.unit.strip()
    for suffix in ("^3", "³", "3"):
        if unit.endswith(suffix) and unit[: -len(suffix)] in _LENGTH_TO_MM:
            return _finite(quantity, float(quantity.value) * _LENGTH_TO_MM[unit[: -len(suffix)]] ** 3,
                           "volume")
    raise UnitError(
        f"{quantity} is not a valid volume: unit {unit!r} is unknown. "
        f"Use a length unit cubed, e.g. 'mm3', 'mm^3', 'cm3', 'in3'"
    )


def to_mm2(quantity: Quantity) -> float:
    """Convert an area Quantity ('mm2', 'mm^2', 'cm²', 'in2', ...) to mm².

    A dimensionless Quantity is read as mm², as the area keys always have
    (PREP.REMOVE_SMALL, PREP.DEFEATURE.RULE, DIRECT.SELECT.RULE); a real area
    unit used to be refused by all but one of them (BUG-264 NEW-6).
    """
    if isinstance(quantity, Quantity):
        unit = quantity.unit.strip()
        for suffix in ("^2", "²", "2"):
            if unit.endswith(suffix) and unit[: -len(suffix)] in _LENGTH_TO_MM:
                return _finite(quantity, float(quantity.value) * _LENGTH_TO_MM[unit[: -len(suffix)]] ** 2,
                               "area")
    return to_scalar(quantity)


def to_scalar(quantity: Quantity, bare_ok: bool = False) -> float:
    """Accept a dimensionless Quantity (a count, a ratio).

    With `bare_ok`, a plain int/float is accepted too: for a parameter the op
    declares dimensionless (facade.params.DIMENSIONLESS, BUG-068) a bare
    number has no unit to forget. Off by default, because some callers read
    a "scalar" as a dimensional magnitude (an area in mm^2). Booleans are
    never numbers here.
    """
    if bare_ok and isinstance(quantity, (int, float)) and not isinstance(quantity, bool):
        return _finite(Quantity(float(quantity), ""), float(quantity), "number")
    if not isinstance(quantity, Quantity):
        raise UnitError(f"expected a Quantity, got {type(quantity).__name__}")
    if quantity.unit.strip() not in _SCALAR_UNITS:
        raise UnitError(
            f"{quantity} carries unit {quantity.unit!r} but a dimensionless value "
            f"was expected"
        )
    return _finite(quantity, float(quantity.value), "number")


def mm(value: float) -> Quantity:
    """Convenience constructor for tests and defaults."""
    return Quantity(value, "mm")


def deg(value: float) -> Quantity:
    return Quantity(value, "deg")
