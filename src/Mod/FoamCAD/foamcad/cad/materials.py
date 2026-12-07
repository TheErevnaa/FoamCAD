# SPDX-License-Identifier: LGPL-2.1-or-later
"""Material library and custom property table (D6: R1-A25, R3-B16, R1-m129). Pure: no FoamCAD import.

A material is a name, a density in kg/m^3 and a display colour. Naming a library material on a part
(CAD.PART.PROPERTIES.SET) writes the same name into the BOM material column, the density the mass
figures read, and, on request, the colour the bodies show; a drawing title block reads the name.
A density can also be typed for a material the library does not know. The table is plain data so a
mass roll-up (assembly or part) can call ``density_of`` without importing the GUI.

Densities are the usual handbook values for the named grade; they are starting points, not
certified material data, and the part keeps whatever number the user typed over them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Material:
    name: str
    density_kg_m3: float
    colour: tuple  # sRGB 0-1
    note: str = ""


def _m(name, density, rgb, note=""):
    return Material(name, float(density), tuple(c / 255.0 for c in rgb), note)


_TABLE = (
    _m("Steel", 7850, (140, 145, 150), "carbon steel"),
    _m("Stainless Steel 304", 8000, (190, 195, 200)),
    _m("Aluminium 6061", 2700, (200, 205, 210)),
    _m("Aluminium 7075", 2810, (195, 200, 208)),
    _m("Titanium Ti-6Al-4V", 4430, (160, 160, 165)),
    _m("Copper", 8960, (184, 115, 51)),
    _m("Brass", 8500, (200, 170, 70)),
    _m("Cast Iron", 7200, (95, 98, 102)),
    _m("ABS", 1040, (230, 225, 210)),
    _m("Nylon PA6", 1140, (235, 235, 225)),
    _m("Polycarbonate", 1200, (210, 225, 235)),
    _m("PLA", 1240, (220, 90, 60)),
    _m("Carbon Fibre Laminate", 1600, (40, 40, 45)),
    _m("Glass", 2500, (170, 210, 220)),
    _m("Oak", 750, (160, 120, 70)),
    _m("Concrete", 2400, (170, 170, 165)),
    _m("Water", 1000, (90, 150, 220)),
    _m("Air", 1.204, (225, 235, 245), "20 C, 1 atm"),
)

LIBRARY = {m.name.lower(): m for m in _TABLE}


def _key(name) -> str:
    return re.sub(r"\s+", " ", str(name or "")).strip().lower()


def lookup(name):
    """The library material called ``name`` (case and spacing ignored), or None."""
    return LIBRARY.get(_key(name))


def names() -> list:
    """Library names, sorted case-insensitively, for a picker."""
    return sorted((m.name for m in _TABLE), key=str.lower)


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
