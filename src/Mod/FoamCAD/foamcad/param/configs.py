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


def feature(document, name: str, ids: dict | None):
    """The object a configuration means by *name*. None when it was deleted (F-12-28), also when a new object got its
    name (F-12-29: the ids differ). A name without an id, from an older file, is the object of that name."""
    obj = document.getObject(name) if document is not None else None
    known = (ids or {}).get(name)
    return obj if obj is not None and known in (None, getattr(obj, "ID", None)) else None


def ids_of(document, names, known: dict | None = None) -> dict:
    """{name: object id} for *names*; one that no object has now keeps its *known* id, or gets -1."""
    found = {n: document.getObject(n) if document is not None else None for n in names}
    return {n: (known or {}).get(n, -1) if obj is None else getattr(obj, "ID", None) for n, obj in found.items()}


def suppression(registry, row: dict, document) -> tuple[dict, list[str]]:
    """What a switch to *row* does: ({feature name: suppressed or not}, the names in *row* whose object is deleted).

    It drives every feature that some configuration lists, and those the configurations suppressed last: a feature
    whose last tick was taken away comes back (F-12-22). What the user suppressed in the tree is not among them.
    """
    held = registry.config_suppressed or {}
    listed = [(n, r.get("suppressed_ids")) for r in registry.configurations for n in r["suppressed"]]
    wanted = {n: False for n, ids in [*listed, *((n, held) for n in held)] if feature(document, n, ids) is not None}
    lost = []
    for name in row["suppressed"]:
        if feature(document, name, row.get("suppressed_ids")) is None:
            lost.append(name)
        else:
            wanted[name] = True
    return wanted, lost


def lost_text(configuration: str, name: str) -> str:
    detail = f"Configuration {configuration} suppresses {name}, which was deleted. The entry was skipped."
    return detail


def adopt(registry, document) -> None:
    """Complete what an older file does not have: the ids of the suppressed features, and which of them the active
    configuration suppressed. The model is not touched. Suppressed features the active configuration does not list go
    into `registry.config_notes`: such a file does not tell whether the user or a configuration suppressed them."""
    if registry is None or not registry.configurations or document is None:
        return
    from ..cad.history import suppressed_state  # noqa: PLC0415

    for row in registry.configurations:
        ids = row.setdefault("suppressed_ids", {})
        ids.update(ids_of(document, [n for n in row["suppressed"] if ids.get(n) is None]))
    active = find(registry, registry.active_configuration)
    if registry.config_suppressed is not None:
        return
    down = [n for n in suppressible(document) if suppressed_state(document.getObject(n))]
    listed = active["suppressed"] if active is not None else ()
    registry.config_suppressed = ids_of(document, [n for n in down if n in listed])
    others = ", ".join(str(getattr(document.getObject(n), "Label", n)) for n in down if n not in listed)
    if active is not None and others:
        registry.config_notes.append(
            f"{others}: suppressed, but the active configuration {active['name']} does not list it. Use Unsuppress "
            f"Feature to bring it back.")


def follow_copy(registry, source, copy) -> None:
    """The objects of *copy*, a copy of the document *source*, have ids of their own: give *registry* those."""
    if registry is None:
        return
    for ids in [registry.config_suppressed, *(r.get("suppressed_ids") for r in registry.configurations)]:
        for name in ids or ():
            twin = copy.getObject(name) if feature(source, name, ids) is not None else None
            ids[name] = getattr(twin, "ID", None) if twin is not None else -1  # -1: no object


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


def rows(regions, document=None) -> list[dict]:
    """Read model for the panel: one dict per configuration, plus an `active` flag. With *document*, a deleted feature
    whose name a new one has is left out: the new one is not suppressed (F-12-29)."""
    from .registry import registry_of  # noqa: PLC0415

    registry = registry_of(regions)
    if registry is None:
        return []
    return [{"name": r["name"], "values": dict(r["values"]),
             "suppressed": [n for n in r["suppressed"] if document is None or document.getObject(n) is None
                            or feature(document, n, r.get("suppressed_ids")) is not None],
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
    columns = [c.lower() if c.lower() in ("suppressed", *PROPERTY_KEYS) else c for c, _unit in header if c]
    twice = next((c for c in columns if columns.count(c) > 1), None)
    if twice is not None:  # F-12-13
        raise ValueError(f"column {twice!r} appears twice in the header")
    rows, seen = [], set()
    for number, record in enumerate(grid[1:], start=2):
        name = record[0].strip() if record else ""
        if not name:
            raise ValueError(f"row {number} has no configuration name")
        if any(cell.strip() for cell in record[len(header):]):  # F-12-2: A,2,5 for a value of 2,5
            raise ValueError(f"row {number} has more cells than the header; separate the columns with semicolons, or "
                             f"put a number with a decimal comma in quotes")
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
