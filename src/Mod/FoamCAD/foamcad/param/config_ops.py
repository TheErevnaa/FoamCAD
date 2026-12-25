# SPDX-License-Identifier: LGPL-2.1-or-later
"""Part configuration operations (CR-06 / PM-5, plan III.3, Q03 subset, Q17).

    PARAM.CONFIG.ADD       create (or duplicate with `from_config`) a configuration
    PARAM.CONFIG.UPDATE    rename, change values / suppression / properties
    PARAM.CONFIG.DELETE    forget one
    PARAM.CONFIG.ACTIVATE  make one the model state
    PARAM.CONFIG.FROM_TABLE  design-table rows (CSV text) -> configurations, all or none

Activation reuses PARAM.REGENERATE's apply-then-recompute path, so a switch is
one transaction and one undo step. A configuration whose rebuild fails is
refused naming the failing feature; the Facade restores the document and this
module restores the registry, so the previously active configuration is intact.
Suppression drives only the features some configuration lists, in sorted
order: the same configuration gives the same model every time.

The assembly display-state configurations of `cad/assembly_configs.py` are a
different record on a different object; nothing there stores parameter values
or suppression for a part, so this does not duplicate it.
"""

from __future__ import annotations

from ..cad.history import suppressed_state
from ..cad.units import Quantity
from ..facade.envelope import OperationArtifact
from . import configs
from .formula import FormulaError
from .handlers import (
    ParameterBindingError,
    RebuildFailed,
    _canonical,
    _find,
    _regenerate_point,
    _registry,
    _require,
)
from .registry import ParameterError


def _fail(ctx, text: str):
    return ParameterBindingError(f"{ctx.command.command_id}: {text}")


def _name(ctx, key: str = "name") -> str:
    text = str(_require(ctx, key)).strip()
    if not text:
        raise _fail(ctx, f"{key} must not be empty")
    return text


def _existing(ctx, registry, name: str) -> dict:
    row = configs.find(registry, name)
    if row is None:
        known = ", ".join(repr(n) for n in configs.names(registry)) or "none"
        raise _fail(ctx, f"no configuration {name!r} (defined: {known})")
    return row


def _suppressed(ctx, raw, row: dict | None = None) -> list[str]:
    """The feature names in *raw*. A deleted feature that *row* lists already may stay in the list (F-12-28)."""
    if isinstance(raw, str) or not hasattr(raw, "__iter__"):
        raise _fail(ctx, "suppressed expects a list of feature names")
    names = sorted({str(n) for n in raw})
    ok = set(configs.suppressible(ctx.document))
    ok.update(n for n in (row or {}).get("suppressed", ()) if ctx.document.getObject(n) is None)
    bad = [n for n in names if n not in ok]
    if bad:
        raise _fail(ctx, f"cannot suppress {bad}: not a feature that supports suppression. "
                         f"Suppressible here: {sorted(ok) or 'none (use a PartDesign feature or a direct edit)'}")
    return names


def _properties(ctx, raw, base: dict | None = None) -> dict:
    if not isinstance(raw, dict):
        raise _fail(ctx, "properties expects {part_number, description, material}")
    out = dict(base or {})
    for key, value in raw.items():
        if key not in configs.PROPERTY_KEYS:
            raise _fail(ctx, f"unknown property {key!r}; expected one of {list(configs.PROPERTY_KEYS)}")
        out[key] = str(value)
    return out


def _values(ctx, registry, raw, base: dict) -> dict:
    """`base` overlaid with `raw`, each value converted and range-checked."""
    if not isinstance(raw, dict):
        raise _fail(ctx, "values expects {parameter: value}")
    out = dict(base)
    for key, value in raw.items():
        parameter = _find(registry, str(key))
        if parameter is None:
            raise _fail(ctx, f"no parameter {key!r}; known: "
                             f"{sorted(p.export_name for p in registry.parameters.values())}")
        if parameter.is_driven:
            raise _fail(ctx, f"{parameter.display_name!r} is driven by a formula; a configuration cannot set it")
        try:
            converted = parameter.coerce(_canonical(ctx, value, parameter.dimension))
            parameter.check_range(converted)
        except ParameterError as exc:
            raise _fail(ctx, str(exc)) from None
        out[parameter.export_name] = converted
    return out


def _check_constraints(ctx, registry, name: str, point: dict) -> None:
    """The point must evaluate and satisfy every constraint (checked at definition)."""
    saved = {p.export_name: p.value for p in registry.parameters.values()}
    try:
        for export, value in point.items():
            found = registry.find_by_export_name(export)
            if found is not None:
                found.value = value
        values = registry.evaluate()
        for driven in registry.evaluation_order():
            if driven.is_driven:
                driven.check_range(values[driven.export_name])
        violations = registry.violations(values)
        if violations:
            raise ParameterError(f"{len(violations)} constraint(s) violated: " + "; ".join(violations[:4]))
    except (ParameterError, FormulaError) as exc:
        raise _fail(ctx, f"configuration {name!r} is not valid: {exc}") from None
    finally:
        for export, value in saved.items():
            found = registry.find_by_export_name(export)
            if found is not None:
                found.value = value


#: Configuration property -> the BOM property CAD.PART.METADATA.SET writes (`cad.assembly_export.METADATA_FIELDS`).
_BOM_PROPERTY = {"part_number": "FoamCADPartNumber", "description": "FoamCADDescription",
                 "material": "FoamCADMaterial"}


def bom_parts(document, registry) -> list:
    """The parts a configuration's BOM identity lives on: the Body of every bound object, else the object itself."""
    found: dict = {}
    for parameter in registry.parameters.values():
        name = parameter.binding.object_name
        obj = document.getObject(name) if (document is not None and name) else None
        if obj is None:
            continue
        group = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
        part = group if group is not None and group.TypeId == "PartDesign::Body" else obj
        found[part.Name] = part
    return [found[n] for n in sorted(found)]


def sync_bom(ctx, registry) -> list[str]:
    """Make the active configuration's part number / description / material the part's BOM identity.

    The assembly BOM reads `FoamCAD*` properties off the part (CAD.PART.METADATA.SET). A configuration
    that holds its own part number but does not write it there gives every BOM the previous
    configuration's number. Only the properties some configuration defines are driven, so a part number
    typed by hand on a part whose configurations do not carry one is left alone. Returns the parts written.
    """
    active = configs.find(registry, registry.active_configuration)
    governed = sorted({k for row in registry.configurations for k in row["properties"] if k in _BOM_PROPERTY})
    if active is None or not governed or ctx.document is None:
        return []
    written = []
    for part in bom_parts(ctx.document, registry):
        if not hasattr(part, "addProperty"):
            continue  # not a document object: it cannot carry properties
        changed = False
        for key in governed:
            prop, wanted = _BOM_PROPERTY[key], str(active["properties"].get(key, ""))
            if not hasattr(part, prop):
                part.addProperty("App::PropertyString", prop, "FoamCAD BOM",
                                 f"BOM {key.replace('_', ' ')} of the active configuration",
                                 8 | 16)  # output, no recompute: as CAD.PART.METADATA.SET
            if str(getattr(part, prop)) != wanted:
                setattr(part, prop, wanted)
                changed = True
                if key == "material":  # PLAN-034 R4b: the library id follows the name
                    from ..cad.part_properties import stamp_material_id  # noqa: PLC0415

                    stamp_material_id(part)
        if changed:
            written.append(part.Name)
    return written


def _row(row: dict, active: str) -> dict:
    return {"name": row["name"], "values": dict(row["values"]), "suppressed": list(row["suppressed"]),
            "properties": dict(row["properties"]), "active": row["name"] == active}


def add(ctx) -> None:
    """PARAM.CONFIG.ADD: a new configuration from the current state, or a copy of `from_config`."""
    registry = _registry(ctx)
    params = ctx.command.params
    name = _name(ctx)
    if configs.find(registry, name) is not None:
        raise _fail(ctx, f"configuration {name!r} already exists; rename it or pick another name")
    if params.get("from_config"):
        source = _existing(ctx, registry, str(params["from_config"]))
        values, suppressed = dict(source["values"]), list(source["suppressed"])
        properties, ids = dict(source["properties"]), dict(source.get("suppressed_ids") or {})
    else:
        source, values, suppressed, properties, ids = None, configs.snapshot_values(registry), [], {}, {}
    overridden = bool(params.get("values")) or bool(params.get("from_config"))
    values = _values(ctx, registry, params.get("values") or {}, values)
    if "suppressed" in params:
        suppressed = _suppressed(ctx, params["suppressed"] or [], source)
        ids = configs.ids_of(ctx.document, suppressed, ids)
    if "properties" in params:
        properties = _properties(ctx, params["properties"] or {}, properties)
    _check_constraints(ctx, registry, name, configs.point_for(registry, {"values": values}))
    row = {"name": name, "values": values, "suppressed": suppressed, "properties": properties, "suppressed_ids": ids}
    registry.configurations.append(row)
    if registry.config_suppressed is None:
        registry.config_suppressed = {}
    if not registry.active_configuration and not overridden and all(
            suppressed_state(ctx.document.getObject(n)) for n in suppressed):
        # A configuration made from the model as it stands is the one showing.
        registry.active_configuration, registry.config_suppressed = name, dict(ids)
    if registry.active_configuration == name:
        sync_bom(ctx, registry)
    ctx.artifacts.append(OperationArtifact(kind="configuration",
                                           payload=_row(row, registry.active_configuration)))


def update(ctx) -> None:
    """PARAM.CONFIG.UPDATE: rename and/or change one configuration; another is never touched."""
    registry = _registry(ctx)
    params = ctx.command.params
    name = _name(ctx)
    row = _existing(ctx, registry, name)
    if not any(k in params for k in ("new_name", "values", "suppressed", "properties")):
        raise _fail(ctx, "nothing to update; give new_name, values, suppressed or properties")
    new_name = name
    if "new_name" in params:
        new_name = _name(ctx, "new_name")
        if new_name != name and configs.find(registry, new_name) is not None:
            raise _fail(ctx, f"configuration {new_name!r} already exists")
    values = _values(ctx, registry, params["values"], row["values"]) if "values" in params else dict(row["values"])
    suppressed, ids = list(row["suppressed"]), dict(row.get("suppressed_ids") or {})
    if "suppressed" in params:
        suppressed = _suppressed(ctx, params["suppressed"] or [], row)
        ids = configs.ids_of(ctx.document, suppressed, ids)
    properties = (_properties(ctx, params["properties"], row["properties"]) if "properties" in params
                  else dict(row["properties"]))
    if "values" in params:
        _check_constraints(ctx, registry, name, configs.point_for(registry, {"values": values}))
    was_active = registry.active_configuration == name
    old = {"suppressed_ids": {}, **row}
    row.update(name=new_name, values=values, suppressed=suppressed, properties=properties, suppressed_ids=ids)
    if was_active:
        registry.active_configuration = new_name
    if was_active and ("values" in params or "suppressed" in params):
        try:
            _apply(ctx, registry, row)
        except ParameterBindingError:
            row.update(old)
            registry.active_configuration = name
            raise
    if was_active:
        sync_bom(ctx, registry)
    ctx.artifacts.append(OperationArtifact(kind="configuration",
                                           payload=_row(row, registry.active_configuration)))


def delete(ctx) -> None:
    """PARAM.CONFIG.DELETE: forget one; the active one is kept while others remain."""
    registry = _registry(ctx)
    name = _name(ctx)
    row = _existing(ctx, registry, name)
    if registry.active_configuration == name and len(registry.configurations) > 1:
        # D-B060-2: short enough for the status bar ("Config delete: Not applied: ..." was cut before the action)
        raise _fail(ctx, f"{name!r} is active; activate another first")
    if registry.active_configuration == name:  # the last one: what it suppressed comes back (F-12-22)
        back, _lost = configs.suppression(registry, {"suppressed": ()}, ctx.document)
        back = {n: False for n in back if n in (registry.config_suppressed or {})}
        if back:
            try:  # `only` these features: no parameter value is written
                _regenerate_point(ctx, {}, suppress=back, scan_all=True, only={(n, "") for n in back})
            except RebuildFailed as exc:
                raise _fail(ctx, f"{name!r} is the last configuration, and what it suppresses does not rebuild: "
                                 f"{'; '.join(exc.failed)}. Nothing was changed.") from None
        registry.active_configuration = ""
        registry.config_suppressed = {}
    registry.configurations.remove(row)
    ctx.artifacts.append(OperationArtifact(kind="configuration_deleted", payload={
        "name": name, "remaining": configs.names(registry)}))


def _apply(ctx, registry, row: dict) -> None:
    """Make `row` the model state, or leave everything as it was."""
    point = configs.point_for(registry, row)
    suppress, lost = configs.suppression(registry, row, ctx.document)
    previous = registry.active_configuration
    stay = (f"Configuration {previous!r} remains active and the model is unchanged."
            if previous else "The model is unchanged.")
    try:
        _regenerate_point(ctx, point, suppress=suppress, scan_all=True)
    except RebuildFailed as exc:
        raise _fail(ctx, f"configuration {row['name']!r} does not rebuild; failing feature(s): "
                         f"{'; '.join(exc.failed)}. {stay}") from None
    except ParameterBindingError as exc:
        raise _fail(ctx, f"configuration {row['name']!r} was refused ({exc}). {stay}") from None
    registry.active_configuration = row["name"]
    registry.config_suppressed = configs.ids_of(ctx.document, [n for n, down in suppress.items() if down])
    ctx.warnings.extend(configs.lost_text(row["name"], name) for name in lost)
    sync_bom(ctx, registry)
    ctx.artifacts.append(OperationArtifact(kind="configuration_activated", payload={
        "name": row["name"], "previous": previous, "values": dict(row["values"]),
        "suppressed": list(row["suppressed"]), "properties": dict(row["properties"])}))


def activate(ctx) -> None:
    """PARAM.CONFIG.ACTIVATE: switch the model to one configuration, in one undo step."""
    registry = _registry(ctx)
    _apply(ctx, registry, _existing(ctx, registry, _name(ctx)))


_DIMENSIONAL = ("length", "angle", "area", "volume")


def _cell(parameter, text: str, header_unit: str, numbers):
    """One design-table cell as the value PARAM.CONFIG.ADD would take; *numbers*: the `number_text.Cells` of the table. ValueError with
    the reason."""
    from .registry import ParameterType  # noqa: PLC0415

    if parameter.kind is ParameterType.BOOLEAN:
        low = text.lower()
        if low not in ("true", "false", "1", "0", "yes", "no"):
            raise ValueError(f"{text!r} is not true or false")
        return low in ("true", "1", "yes")
    if parameter.kind is ParameterType.CATEGORICAL:
        return text
    number, unit = numbers.read(text)
    unit = unit or header_unit
    if parameter.kind is not ParameterType.INTEGER and parameter.dimension in _DIMENSIONAL:
        if not unit:
            raise ValueError(f"{parameter.display_name!r} is a {parameter.dimension}: write the unit in "
                             f"the cell ('{text} mm') or the header ('{parameter.export_name} [mm]'); "
                             "a bare number would hide a unit mistake")
        return Quantity(number, unit)
    if unit not in ("", "-", "1", parameter.unit):
        raise ValueError(f"{parameter.display_name!r} is a plain number: take {unit!r} out of the cell or the header")
    return int(number) if parameter.kind is ParameterType.INTEGER and number == int(number) else number


def from_table(ctx) -> None:
    """PARAM.CONFIG.FROM_TABLE: every row is added (new name) or updated (existing name), or none is."""
    from ..cad.number_text import Cells  # noqa: PLC0415

    registry = _registry(ctx)
    text = _require(ctx, "table")
    try:
        parsed = configs.parse_table(str(text))
    except ValueError as exc:
        raise _fail(ctx, str(exc)) from None
    staged = []
    numbers = Cells(cell for entry in parsed for cell, _unit in entry["cells"].values())
    for entry in parsed:
        existing = configs.find(registry, entry["name"])
        base = dict(existing["values"]) if existing else configs.snapshot_values(registry)
        raw = {}
        for column, (cell, unit) in entry["cells"].items():
            parameter = _find(registry, column)
            if parameter is None:
                raise _fail(ctx, f"row {entry['name']!r}: no parameter {column!r}; known: "
                                 f"{sorted(p.export_name for p in registry.parameters.values())}")
            same = next((c for c in raw if _find(registry, c) is parameter), None)
            if same is not None:  # F-12-13: its two names
                raise _fail(ctx, f"columns {same!r} and {column!r} are the same parameter")
            try:
                raw[column] = _cell(parameter, cell, unit, numbers)
            except ValueError as exc:
                raise _fail(ctx, f"row {entry['name']!r}, column {column!r}: {exc}") from None
        try:
            values = _values(ctx, registry, raw, base)
            suppressed = list(existing["suppressed"]) if existing else []
            ids = dict(existing.get("suppressed_ids") or {}) if existing else {}
            if entry["suppressed"] is not None:
                suppressed = _suppressed(ctx, entry["suppressed"], existing)
                ids = configs.ids_of(ctx.document, suppressed, ids)
            properties = _properties(ctx, entry["properties"],
                                     existing["properties"] if existing else {})
            _check_constraints(ctx, registry, entry["name"], configs.point_for(registry, {"values": values}))
        except ParameterBindingError as exc:
            raise _fail(ctx, f"row {entry['name']!r}: {exc}") from None
        staged.append((existing, {"name": entry["name"], "values": values,
                                  "suppressed": suppressed, "properties": properties, "suppressed_ids": ids}))
    if registry.config_suppressed is None:
        registry.config_suppressed = {}
    added, updated, before, rebuild = [], [], [dict(r) for r in registry.configurations], None
    for existing, row in staged:
        if existing is None:
            registry.configurations.append(row)
            added.append(row["name"])
        else:
            if row["name"] == registry.active_configuration and any(
                    row[key] != existing[key] for key in ("values", "suppressed")):
                rebuild = existing
            existing.update(row)
            updated.append(row["name"])
    if rebuild is not None:  # F-12-22: the model shows this configuration
        try:
            _apply(ctx, registry, rebuild)
        except ParameterBindingError:
            registry.configurations[:] = before
            raise
    elif registry.active_configuration in added + updated:
        sync_bom(ctx, registry)
    ctx.artifacts.append(OperationArtifact(kind="configuration_table", payload={
        "added": added, "updated": updated, "active": registry.active_configuration,
        "configurations": configs.names(registry)}))


HANDLERS = {
    "PARAM.CONFIG.FROM_TABLE": from_table,
    "PARAM.CONFIG.ADD": add,
    "PARAM.CONFIG.UPDATE": update,
    "PARAM.CONFIG.DELETE": delete,
    "PARAM.CONFIG.ACTIVATE": activate,
}
