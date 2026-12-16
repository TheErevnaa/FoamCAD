# SPDX-License-Identifier: LGPL-2.1-or-later
"""Material names, densities and the custom property table (D6: R1-A25, R3-B16, R1-m129). Pure: no FoamCAD import.

PLAN-034 R4b (D8): the table that lived here is retired. Every answer now comes from FoamCAD's material
library (``material_library``: ``Resources/materials/index.json`` plus the user's own materials), so Part
Properties, the BOM, the mass figures and a drawing title block read one source. The 18 names of the
earlier table still work: the library maps each to its id (``material_names`` keeps the earlier values
for the one-time mapping of older files).

Naming a library material on a part (CAD.PART.PROPERTIES.SET, CAD.MATERIAL.SET) writes its name into the
BOM material column, its id beside it, the density the mass figures read, and, on request, the colour the
bodies show. A density can also be typed for a material the library does not know.

Library values are starting points with a stated source, not certified material data, and the part keeps
whatever number the user typed over them.
"""

from __future__ import annotations

import re

from . import material_library


def lookup(name):
    """The library material *name* means (an id, an earlier FoamCAD name, or a name only one material has;
    case and spacing ignored), or None. The entry has ``id``, ``name``, ``density_kg_m3`` and ``colour``."""
    return material_library.library().resolve(name) if str(name or "").strip() else None


def names() -> list:
    """The short list a picker offers (the 18 common names), sorted case-insensitively. The whole library is
    searched on the Material tab; ``lookup`` takes any of its ids."""
    return sorted(material_library.library().old_names, key=str.lower)


def density_of(name):
    """Density in kg/m^3 of a library material, or None."""
    found = lookup(name)
    return None if found is None else found.density_kg_m3


def mass_kg(volume_mm3: float, density_kg_m3: float) -> float:
    """Mass of ``volume_mm3`` at ``density_kg_m3`` (1 m^3 = 1e9 mm^3)."""
    if density_kg_m3 < 0:
        raise ValueError("density cannot be negative")
    return float(volume_mm3) * 1e-9 * float(density_kg_m3)


# ------------------------------------------------------------------ custom property table


def clean_custom(table) -> dict:
    """Keys and values as stripped text; an empty value is dropped; a blank key is refused."""
    out = {}
    for key, value in dict(table or {}).items():
        name = str(key).strip()
        if not name:
            raise ValueError("a custom property needs a name")
        text = str(value).strip()
        if text:
            out[name] = text
    return out


def merge_custom(current, changes) -> dict:
    """``current`` with ``changes`` applied; an empty value in ``changes`` deletes that key."""
    merged = dict(current or {})
    for key, value in dict(changes or {}).items():
        name = str(key).strip()
        if not name:
            raise ValueError("a custom property needs a name")
        text = str(value).strip()
        if text:
            merged[name] = text
        else:
            merged.pop(name, None)
    return merged


def parse_rows(text: str) -> dict:
    """``key = value`` / ``key: value`` lines (``#`` comments and blanks skipped) as a table."""
    out = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"([^=:]+?)\s*[=:]\s*(.*)$", line)
        if match:
            out[match.group(1).strip()] = match.group(2).strip()
    return out
