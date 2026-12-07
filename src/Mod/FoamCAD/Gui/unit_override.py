# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-9): unit arithmetic for the options panel's per-field unit combo.

Every length and angle field has a unit combo. Changing it converts what the
field shows, so the quantity stays the same and only its unit changes (typing
a number and then picking a unit is done by picking first). Field defaults and
limits are stated in millimetres and degrees; the combo's initial unit follows
the document's unit schema.
"""

from __future__ import annotations

import math
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_TO_BASE = {
    "length": {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8},
    "angle": {"deg": 1.0, "rad": 180.0 / math.pi},
}
BASE = {"length": "mm", "angle": "deg"}

#: FoamCAD ``UserSchema`` (Preferences/Units) -> the length unit it states lengths in.
_SCHEMA_LENGTH = {0: "mm", 1: "m", 2: "mm", 5: "in", 7: "ft", 8: "mm", 9: "ft"}


def convert(value, kind, source, target) -> float:
    try:
        table = _TO_BASE[kind]
        return float(value) * table[source] / table[target]
    except KeyError as exc:
        raise ValueError(tr("cannot convert a {kind} from {source!r} to {target!r}").format(
                             kind=kind, source=source, target=target)) from exc  # i18n-ok: unit codes


def default_length_unit(schema) -> str:
    return _SCHEMA_LENGTH.get(schema, "mm")


def rescale_range(limits, kind, unit) -> tuple:
    """A ``(low, high)`` stated in the base unit, as it reads in *unit*."""
    return tuple(convert(v, kind, BASE[kind], unit) for v in limits)


__all__ = ["BASE", "convert", "default_length_unit", "rescale_range"]
