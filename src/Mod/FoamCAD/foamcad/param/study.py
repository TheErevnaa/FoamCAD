# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parameter study (PM-9 / CF-9, CR-06 and CR-20, plan Q17): a sweep over design points.

    PARAM.STUDY.RUN   run a list or grid of design points (optionally per configuration)

Each point is applied through the same path as PARAM.REGENERATE (values converted by
dimension, range-checked, formulas and constraints evaluated, the document recomputed and
every feature scanned for a new error state). A table row records the point, its status and
the measures taken from the rebuilt model.

Isolation is the contract. A point that is out of range, violates a constraint or leaves a
feature failed is recorded as ``failed`` with its located reason; the model is put back to the
state the study started in before the next point runs, so one bad point cannot change the
answer for the points after it. After the last point the parameters, suppression flags and
the active configuration are exactly what they were, and the command reports itself as having
modified nothing. The table carries no timestamps or ids: the same inputs give the same table
(`digest` is a hash of it).

The pure half (grid expansion, CSV / JSON text, digest) does not touch a document, so the
panel exports a result without the Facade.
"""

from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import os

from ..cad.units import Quantity
from ..facade.envelope import OperationArtifact
from . import configs
from .formula import FormulaError
from .handlers import (
    ParameterBindingError,
    RebuildFailed,
    _canonical,
    _find,
    _measure_objects,
    _object,
    _regenerate_point,
    _registry,
)

DEFAULT_MAX_POINTS = 500
HARD_MAX_POINTS = 5000
MEASURES = ("volume", "area", "faces", "mass")
DEFAULT_MEASURES = ("volume", "area")
_UNITS = {"volume": "volume_mm3", "area": "area_mm2", "faces": "faces", "mass": "mass_g"}


class StudyError(ValueError):
    """The study as a whole is malformed (nothing was run)."""


#: BUG-770: a cancelled run is rolled back by the Facade (CANCELLED commits nothing and keeps no
#: artifacts), so the rows it had already run are parked here for the caller to collect once.
_PARTIAL: list = []


def take_partial() -> dict | None:
    """The table of the last cancelled study, once; None when there is none."""
    return _PARTIAL.pop() if _PARTIAL else None


# ------------------------------------------------------------------ pure half


def _linspace(spec: dict, label: str) -> list:
    """{start, stop, count} -> count values, endpoints included, start + i*step (exact, repeatable)."""
    missing = [k for k in ("start", "stop", "count") if k not in spec]
    if missing or set(spec) - {"start", "stop", "count"}:
        raise StudyError(f"{label}: a range is {{start, stop, count}}; got {sorted(spec)}")
    count = spec["count"]
    if isinstance(count, bool) or not isinstance(count, (int, float)) or int(count) != count or count < 1:
        raise StudyError(f"{label}: count must be a whole number of at least 1, got {count!r}")
    count = int(count)
    start, stop = spec["start"], spec["stop"]
    unit = None
    if isinstance(start, Quantity) or isinstance(stop, Quantity):
        if not (isinstance(start, Quantity) and isinstance(stop, Quantity)) or start.unit != stop.unit:
            raise StudyError(f"{label}: start and stop must be in the same unit "
                             f"(got {start!r} and {stop!r})")
        unit = start.unit
        start, stop = start.value, stop.value
    if count == 1:
        values = [start]
    else:
        step = (stop - start) / (count - 1)
        values = [start + i * step for i in range(count - 1)] + [stop]
    return [Quantity(v, unit) for v in values] if unit else values


def expand(grid: dict | None, points: list | None) -> list[dict]:
    """The design points in a fixed order: explicit `points`, else the grid's cartesian product.

    Grid names are visited in sorted order and the last one varies fastest, so the order does not
    depend on how the caller built the mapping.
    """
    if grid and points:
        raise StudyError("give either grid or points, not both")
    if points is not None and not grid:
        if not isinstance(points, (list, tuple)) or not points:
            raise StudyError("points must be a non-empty list of {parameter: value}")
        out = []
        for i, point in enumerate(points, 1):
            if not isinstance(point, dict) or not point:
                raise StudyError(f"points[{i}] must be a non-empty {{parameter: value}} mapping")
            out.append(dict(point))
        return out
    if not isinstance(grid, dict) or not grid:
        raise StudyError("give grid={parameter: [values] or {start, stop, count}} or points=[{...}, ...]")
    axes = []
    for name in sorted(grid):
        spec = grid[name]
        values = _linspace(spec, f"grid[{name!r}]") if isinstance(spec, dict) else (
            list(spec) if isinstance(spec, (list, tuple)) else None)
        if not values:
            raise StudyError(f"grid[{name!r}] must be a non-empty list of values or {{start, stop, count}}")
        axes.append((name, values))
    return [dict(zip((n for n, _ in axes), combo)) for combo in itertools.product(*(v for _, v in axes))]


def columns(rows: list[dict]) -> list[str]:
    """CSV / table columns: fixed ones, then every point key, resolved value and output key (sorted)."""
    point = sorted({k for r in rows for k in r.get("point", {})})
    resolved = sorted({k for r in rows for k in r.get("resolved", {})} - set(point))
    outputs = sorted({k for r in rows for k in r.get("outputs", {})})
    return ["index", "configuration", "status", "reason"] + point + resolved + outputs


def cell(row: dict, column: str):
    if column in ("index", "configuration", "status", "reason"):
        return row.get(column, "")
    for group in ("point", "resolved", "outputs"):
        if column in row.get(group, {}):
            return row[group][column]
    return ""


def to_csv(rows: list[dict]) -> str:
    """The table as CSV text (LF line ends, repr-exact floats, failed rows kept with their reason)."""
    head = columns(rows)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(head)
    for row in rows:
        writer.writerow([repr(v) if isinstance(v, float) else v for v in (cell(row, c) for c in head)])
    return buffer.getvalue()


def to_json(payload: dict) -> str:
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def digest(rows: list[dict]) -> str:
    """Hash of the table's content: equal inputs give an equal digest."""
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def write(path: str, payload: dict) -> str:
    """Write the result to `path` as .csv or .json (chosen by the extension)."""
    suffix = os.path.splitext(str(path))[1].lower()
    if suffix not in (".csv", ".json"):
        raise StudyError(f"export_path must end in .csv or .json, got {os.path.basename(str(path))!r}")
    text = to_csv(payload["rows"]) if suffix == ".csv" else to_json(payload)
    folder = os.path.dirname(os.path.abspath(str(path)))
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return str(path)


# --------------------------------------------------------------- the handler


def _refuse(ctx, text: str):
    return ParameterBindingError(f"{ctx.command.command_id}: {text}")


def _measures(ctx, raw) -> list[str]:
    wanted = list(raw) if isinstance(raw, (list, tuple)) else ([raw] if raw else list(DEFAULT_MEASURES))
    bad = [m for m in wanted if m not in MEASURES]
    if bad:
        raise _refuse(ctx, f"unknown measure(s) {bad}; expected any of {list(MEASURES)}")
    return list(dict.fromkeys(wanted))


def _measure(ctx, measures: list[str], names: list[str] | None, density) -> dict:
    """Sum the chosen measures over `names` (default: every top-level object with a shape)."""
    seen = _measure_objects(ctx)
    if names is not None:
        missing = [n for n in names if n not in seen]
        if missing:
            raise ParameterBindingError(_unmeasurable(ctx, missing, seen))
        seen = {n: seen[n] for n in names}
    volume = sum(m["volume_mm3"] for m in seen.values())
    out = {}
    for measure in measures:
        if measure == "volume":
            out["volume_mm3"] = round(volume, 9)
        elif measure == "area":
            out["area_mm2"] = round(sum(m["area_mm2"] for m in seen.values()), 9)
        elif measure == "faces":
            out["faces"] = sum(m["faces"] for m in seen.values())
        elif measure == "mass":
            out["mass_g"] = round(volume * density, 9)
    return out


def _unmeasurable(ctx, missing: list[str], seen: dict) -> str:
    """BUG-2297: say why a named object has no shape to measure (consumed by another feature) and what to name."""
    parts = []
    for name in missing:
        obj = ctx.document.getObject(name) if ctx.document is not None else None
        users = [getattr(u, "Name", str(u)) for u in (getattr(obj, "InList", None) or [])]
        if users:
            on = [u for u in users if u in seen] or users
            parts.append(f"{name!r} is consumed by {on} (an operand, for example the obstacle of CFD.ENCLOSURE.BOX "
                         f"subtract_obstacles, which became the fluid domain); it is no longer a top-level shape. "
                         f"Name {on[0]!r} instead")
        else:
            parts.append(f"{name!r} has no shape to measure")
    return f"no measurable shape on {missing}: " + "; ".join(parts) + f". Measurable now: {sorted(seen)}"


def _check_grid(ctx, registry, points: list[dict]) -> None:
    """Names are checked up front: a typo is the caller's error, not a failed design point."""
    for i, point in enumerate(points, 1):
        for name in point:
            parameter = _find(registry, str(name))
            if parameter is None:
                raise _refuse(ctx, f"point {i}: no parameter {name!r}; known: "
                                   f"{sorted(p.export_name for p in registry.parameters.values())}")
            if parameter.is_driven:
                raise _refuse(ctx, f"point {i}: {parameter.display_name!r} is driven by a formula "
                                   f"and cannot be swept; sweep what it depends on")


def run(ctx) -> None:
    """PARAM.STUDY.RUN: run every design point, isolate failures, restore the model."""
    params = ctx.command.params
    registry = _registry(ctx)
    try:
        points = expand(params.get("grid"), params.get("points"))
    except StudyError as exc:
        raise _refuse(ctx, str(exc)) from None
    limit = params.get("max_points", DEFAULT_MAX_POINTS)
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 1 <= limit <= HARD_MAX_POINTS:
        raise _refuse(ctx, f"max_points must be between 1 and {HARD_MAX_POINTS}, got {limit!r}")
    chosen = params.get("configurations")
    if chosen is not None:
        chosen = list(chosen) if isinstance(chosen, (list, tuple)) else [chosen]
        unknown = [c for c in chosen if configs.find(registry, str(c)) is None]
        if unknown or not chosen:
            raise _refuse(ctx, f"no configuration {unknown or chosen!r}; defined: {configs.names(registry)}")
    runs = [(str(c), configs.find(registry, str(c))) for c in chosen] if chosen else [("", None)]
    if len(points) * len(runs) > limit:
        raise _refuse(ctx, f"{len(points) * len(runs)} design points exceed max_points={int(limit)}; "
                           f"narrow the grid or raise max_points (at most {HARD_MAX_POINTS})")
    _check_grid(ctx, registry, points)
    measures = _measures(ctx, params.get("measures"))
    density = params.get("density_g_per_mm3")
    if "mass" in measures and (isinstance(density, bool) or not isinstance(density, (int, float))
                               or density <= 0):
        raise _refuse(ctx, "the mass measure needs density_g_per_mm3 > 0 (grams per cubic millimetre)")
    names = params.get("objects")
    if names is not None:
        names = [str(n) for n in (names if isinstance(names, (list, tuple)) else [names])]
        for n in names:
            _object(ctx, n)
    export_path = params.get("export_path")
    if export_path and os.path.splitext(str(export_path))[1].lower() not in (".csv", ".json"):
        raise _refuse(ctx, f"export_path must end in .csv or .json, got {os.path.basename(str(export_path))!r}")

    # -- the state to come back to --------------------------------------------------------
    original = configs.snapshot_values(registry)
    switches = [configs.suppression(registry, row, ctx.document) for _name, row in runs if row is not None]
    governed = sorted({n for wanted, _lost in switches for n in wanted})
    from ..cad import history as _history  # noqa: PLC0415 - BUG-623: a Part fillet's state is its bypass

    held = [n for n in governed if _history.held_by_user(_object(ctx, n))]  # F-12-23: held again at the end
    suppress_original = {n: n not in held and _history.suppressed_state(_object(ctx, n)) for n in governed}
    active = registry.active_configuration
    modified_mark, warnings_mark, artifacts_mark = len(ctx.modified), len(ctx.warnings), len(ctx.artifacts)
    lineage_before = dict(ctx.lineage)
    token = ctx.command.cancellation_token

    # F-12-6: a value set but not rebuilt: the model goes back to what it was built with, the value and its mark stay
    built, pending = dict(registry.built), registry.pending(set_only=True)

    def restore() -> None:
        """BUG-2294: the way back to the starting values; a refused jump is split in halves of the move."""
        _return_to(ctx, registry, {**original, **pending}, dict(suppress_original) or None)
        if pending:
            for name in pending:
                registry.find_by_export_name(name).value = original[name]
            values = registry.evaluate()
            for parameter in registry.parameters.values():
                parameter.value = values[parameter.export_name]
            registry.built = built

    def restore_or_note(row: dict) -> None:
        """Put the model back after a failed point; a way back that fails is recorded, never fatal."""
        try:
            restore()
        except Exception as exc:  # noqa: BLE001 - one bad way back must not discard the table
            row["reason"] += f"; the way back to the starting values failed: {_reason(ctx, exc)}"
            restore_failures.append(row["index"])

    rows: list[dict] = []
    lost_entries: list[str] = []
    restore_failures: list[int] = []
    final_warning = ""
    cancelled = False
    for config_name, config_row in runs:
        base = configs.point_for(registry, config_row) if config_row is not None else {}
        suppress, lost = (configs.suppression(registry, config_row, ctx.document) if config_row is not None
                          else (None, []))
        lost_entries.extend(configs.lost_text(config_name, name) for name in lost)
        for point in points:
            index = len(rows) + 1
            row = {"index": index, "configuration": config_name, "status": "", "reason": "",
                   "point": {}, "resolved": {}, "outputs": {}}
            rows.append(row)
            if cancelled or (token is not None and token.is_cancelled):
                cancelled = True
                row.update(status="cancelled", reason="the study was cancelled before this point ran")
                continue
            merged = {**{k: v for k, v in base.items()}, **{
                (_find(registry, str(k)).export_name): v for k, v in point.items()}}
            row["point"] = _point_values(ctx, registry, merged)
            try:
                _regenerate_point(ctx, merged, suppress=suppress, scan_all=True)
                row["resolved"] = {p.export_name: p.value for p in registry.parameters.values() if p.is_driven}
                row["outputs"] = _measure(ctx, measures, names, density)
                row["status"] = "ok"
            except RebuildFailed as exc:
                row.update(status="failed", reason=f"does not rebuild: {'; '.join(exc.failed)}")
                restore_or_note(row)
            except (ParameterBindingError, FormulaError) as exc:
                row.update(status="failed", reason=_reason(ctx, exc))
                restore_or_note(row)
            except Exception as exc:  # noqa: BLE001 - BUG-2294: any one point's failure is that point's row
                row.update(status="failed", reason=f"{type(exc).__name__}: {_reason(ctx, exc)}")
                restore_or_note(row)
    try:
        restore()
        for name in held:
            _history.hold_suppressed(ctx.document, _object(ctx, name), _history.descendants(ctx.document, name))
    except Exception as exc:  # noqa: BLE001 - BUG-2294: the table is still the result
        restore_failures.append(len(rows))
        final_warning = (f"WARNING: the model could not be returned to the starting values after the study "
                         f"({_reason(ctx, exc)}); undo (Ctrl+Z) the study to get the starting model back")
    registry.active_configuration = active

    # The model is back where it started: report no modification, no per-point artifacts.
    del ctx.modified[modified_mark:]
    del ctx.warnings[warnings_mark:]
    del ctx.artifacts[artifacts_mark:]
    ctx.lineage.clear()
    ctx.lineage.update(lineage_before)
    ctx.warnings.extend(lost_entries)
    if final_warning:
        ctx.warnings.append(final_warning)

    failed = sum(1 for r in rows if r["status"] == "failed")
    done = sum(1 for r in rows if r["status"] == "ok")
    payload = {
        "measures": [_UNITS[m] for m in measures],
        "parameters": sorted({k for r in rows for k in r["point"]}),
        "configurations": [c for c, _ in runs if c],
        "rows": rows,
        "measured_objects": sorted(names if names is not None else _measure_objects(ctx)),
        "summary": {"points": len(rows), "ok": done, "failed": failed,
                    "cancelled": len(rows) - done - failed},
        "cancelled": cancelled,
        "digest": digest(rows),
    }
    if cancelled:
        # The rows already run are kept for the caller even though the Facade discards the result.
        payload["partial"] = True
        _PARTIAL[:] = [payload]
    if export_path and not ctx.dry_run:
        payload["exported_to"] = write(str(export_path), payload)
    if restore_failures:
        payload["restore_failed"] = restore_failures
    if failed:
        ctx.warnings.append(f"{failed} of {len(rows)} design points failed and were skipped "
                            f"(first: point {next(r['index'] for r in rows if r['status'] == 'failed')}); "
                            f"the model was restored after each")
    if cancelled:
        ctx.warnings.append("the study was cancelled; the remaining points were not run and the model "
                            "is as it was before the study")
    ctx.artifacts.append(OperationArtifact(kind="parameter_study", payload=payload,
                                           path=payload.get("exported_to")))


def _return_to(ctx, registry, target: dict, suppress, depth: int = 4) -> None:
    """Regenerate to `target`; when the solver refuses the jump, go through the halfway values (BUG-2294)."""
    try:
        _regenerate_point(ctx, dict(target), suppress=suppress, back=True)
        return
    except Exception:
        if depth <= 0:
            raise
    halfway = {}
    for name, goal in target.items():
        parameter = _find(registry, str(name))
        here = parameter.value if parameter is not None else None
        numeric = (isinstance(goal, (int, float)) and not isinstance(goal, bool)
                   and isinstance(here, (int, float)) and not isinstance(here, bool))
        halfway[name] = (here + goal) / 2.0 if numeric and not parameter.is_driven else goal
    if halfway == target:
        raise ParameterBindingError(f"{ctx.command.command_id}: the starting values cannot be restored")
    _return_to(ctx, registry, halfway, suppress, depth - 1)
    _return_to(ctx, registry, target, suppress, depth - 1)


def _point_values(ctx, registry, point: dict) -> dict:
    """The point in canonical units for the table; an unconvertible value is shown as written."""
    out = {}
    for name in sorted(point):
        parameter = _find(registry, str(name))
        try:
            value = _canonical(ctx, point[name], parameter.dimension)
        except ParameterBindingError:
            value = repr(point[name])
        out[parameter.export_name] = value if isinstance(value, (int, float, bool, str)) else repr(value)
    return out


def _reason(ctx, exc) -> str:
    """The refusal text without the 'PARAM.STUDY.RUN:' / 'PARAM.REGENERATE:' prefix noise."""
    text = str(exc)
    marker = "no value was applied: "
    return text.split(marker, 1)[1] if marker in text else text.replace(f"{ctx.command.command_id}: ", "")


HANDLERS = {"PARAM.STUDY.RUN": run}
