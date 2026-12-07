# SPDX-License-Identifier: LGPL-2.1-or-later
"""Part configurations (CR-06 / PM-5): the pure half.

A configuration is a named set of parameter values, the feature suppression
states and three properties (part number, description, material). They live
on the parameter registry, so they persist and undo with it. Nothing here
touches a document: `config_ops.py` is the adapter that applies one.

Isolation is the rule that matters. Each configuration owns its own `values`
dict; activating one reads it and never writes another. An edit made while a
configuration is active (PARAM.SET, PARAM.REGENERATE, PARAM.REPLACE) is
written back to that configuration only (`sync_active`), so switching away
and back returns what the user left and no other configuration moved.
"""

from __future__ import annotations

PROPERTY_KEYS = ("part_number", "description", "material")


def find(registry, name: str) -> dict | None:
    for row in registry.configurations:
        if row["name"] == name:
            return row
    return None


def names(registry) -> list[str]:
    return [row["name"] for row in registry.configurations]


def snapshot_values(registry) -> dict:
    """Current value of every parameter a user may set (driven ones follow their formula)."""
    return {p.export_name: p.value for p in registry.parameters.values() if not p.is_driven}


def sync_active(registry) -> None:
    """Write the current settable values into the active configuration, if any."""
    active = find(registry, registry.active_configuration) if registry is not None else None
    if active is not None:
        active["values"] = snapshot_values(registry)


def forget_parameter(registry, export_name: str) -> None:
    for row in registry.configurations:
        row["values"].pop(export_name, None)


def governed(registry) -> list[str]:
    """Every feature any configuration suppresses, sorted: the set a switch drives."""
    return sorted({n for row in registry.configurations for n in row["suppressed"]})


def point_for(registry, row: dict) -> dict:
    """The design point a configuration stands for; a parameter it lacks uses its default."""
    point = {}
    for parameter in registry.parameters.values():
        if parameter.is_driven:
            continue
        point[parameter.export_name] = row["values"].get(parameter.export_name, parameter.default)
    return point


def suppressible(document) -> list[str]:
    """Names of the objects that carry a `Suppressed` flag (PartDesign features, direct edits)."""
    if document is None:
        return []
    return sorted(o.Name for o in document.Objects
                  if "Suppressed" in (getattr(o, "PropertiesList", None) or ()) or hasattr(o, "Suppressed")
                  or getattr(o, "TypeId", "") in ("Part::Fillet", "Part::Chamfer"))  # BUG-623: bypassed


def rows(regions) -> list[dict]:
    """Read model for the panel: one dict per configuration, plus an `active` flag."""
    from .registry import registry_of  # noqa: PLC0415

    registry = registry_of(regions)
    if registry is None:
        return []
    return [{"name": r["name"], "values": dict(r["values"]), "suppressed": list(r["suppressed"]),
             "properties": {k: r["properties"].get(k, "") for k in PROPERTY_KEYS},
             "active": r["name"] == registry.active_configuration}
            for r in registry.configurations]


# ------------------------------------------------------------ design table (R1-m70)

_NAME_HEADERS = ("name", "configuration", "config")


def _split_header(cell: str) -> tuple[str, str]:
    """``"pad_length [mm]"`` or ``"pad_length (mm)"`` -> ``("pad_length", "mm")``."""
    text = cell.strip()
    for opening, closing in (("[", "]"), ("(", ")")):
        if text.endswith(closing) and opening in text:
            head, _, unit = text[:-1].rpartition(opening)
            return head.strip(), unit.strip()
    return text, ""


def parse_table(text: str) -> list[dict]:
    """Rows of a design table: header row, first column the configuration name.

    Comma, semicolon or tab separated. Columns ``suppressed`` (``;`` or ``|`` separated feature
    names) and ``part_number`` / ``description`` / ``material`` are the configuration's own; every
    other column names a parameter, optionally with its unit in the header (``length [mm]``).
    Empty parameter cells are skipped. Returns ``[{name, cells: {param: (text, header_unit)},
    suppressed: [...] | None, properties: {...}}]``; raises ``ValueError`` on a table that cannot
    be read (no rows, blank or repeated names).
    """
    import csv  # noqa: PLC0415
    import io  # noqa: PLC0415

    lines = [ln for ln in str(text).splitlines() if ln.strip()]
    if len(lines) < 2:
        raise ValueError("a design table needs a header row and at least one configuration row")
    delimiter = max(",;\t", key=lambda d: lines[0].count(d))
    grid = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter))
    header = [_split_header(c) for c in grid[0]]
    if header[0][0].lower() not in _NAME_HEADERS:
        raise ValueError(f"the first column must be the configuration name (header 'name'), "
                         f"not {header[0][0]!r}")
    rows, seen = [], set()
    for number, record in enumerate(grid[1:], start=2):
        name = record[0].strip() if record else ""
        if not name:
            raise ValueError(f"row {number} has no configuration name")
        if name in seen:
            raise ValueError(f"configuration {name!r} appears twice (row {number})")
        seen.add(name)
        row = {"name": name, "cells": {}, "suppressed": None, "properties": {}}
        for (column, unit), cell in zip(header[1:], record[1:]):
            cell = cell.strip()
            key = column.lower()
            if key == "suppressed":
                row["suppressed"] = [n.strip() for n in cell.replace("|", ";").split(";") if n.strip()]
            elif key in PROPERTY_KEYS:
                if cell:
                    row["properties"][key] = cell
            elif cell:
                row["cells"][column] = (cell, unit)
        rows.append(row)
    return rows
