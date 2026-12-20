# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly drag-solve, flexible sub-assemblies and the mass roll-up (AS-3, AS-6, AS-9).

* ``CAD.ASSEMBLY.DRAG`` -- move one occurrence by a translation and/or a rotation,
  let the native solver pull it back onto its joints, and report what it ends up
  touching.  ``stop_at_collision`` stops at the last collision-free pose; without
  ``commit`` the document is left exactly as it was (a preview).
* ``CAD.ASSEMBLY.FLEXIBLE`` -- toggle the native ``Rigid`` property of a
  sub-assembly occurrence (``Assembly::AssemblyLink``).
* ``CAD.ASSEMBLY.MASS`` -- mass, volume and centre of mass of the whole assembly,
  rolled up per occurrence from each part's density.  A part's density comes from,
  in order: ``densities`` (a per-name override), a density typed on the part
  (``FoamCADDensity``), its material name (``CAD.PART.METADATA.SET`` /
  ``CAD.PART.PROPERTIES.SET``) in the FoamCAD material library, then in FoamCAD's stock
  material cards, its ``ShapeMaterial``, and last the ``density`` default.  A part with none of these is
  listed as unweighted rather than given a guessed density.

Nothing here keeps a second assembly model: placements are native link placements
and the solver is the native one.
"""

from __future__ import annotations

import math
from typing import Any

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact

#: Bisection steps used by ``stop_at_collision`` (1/256 of the move).
_BISECT_STEPS = 8


def _helpers():
    from .handlers import GeometryError, _doc, _object, _record, _recompute, _require
    return GeometryError, _doc, _object, _record, _recompute, _require


def _AO():
    from . import assembly_operations
    return assembly_operations


def _cfg():
    from . import assembly_configs
    return assembly_configs


def _tools():
    from . import assembly_tools
    return assembly_tools


def _emit(ctx: HandlerContext, operation: str, **payload: Any) -> None:
    ctx.artifacts.append(OperationArtifact(kind="assembly_operation",
                                           payload={"operation": operation, **payload}))


def _fail(ctx: HandlerContext, message: str):
    return _helpers()[0](f"{ctx.command.command_id}: {message}")


# ------------------------------------------------------------------ flexible

def set_flexible(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.FLEXIBLE: a sub-assembly occurrence moves as one rigid body, or its parts move."""
    _GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    AO = _AO()
    assembly = AO._assembly(ctx)
    params = ctx.command.params
    if "target" not in params and "targets" not in params:
        raise _fail(ctx, "give target or targets")
    targets = AO._occurrences(ctx, assembly)
    flexible = params.get("flexible", True)
    if not isinstance(flexible, bool):
        raise _fail(ctx, "flexible must be true or false")
    for target in targets:
        if not hasattr(target, "Rigid"):
            raise _fail(ctx, f"{target.Label} is not a sub-assembly occurrence; insert the sub-assembly "
                             "as a component (Assembly > Insert) and toggle that occurrence")
    changed = False
    for target in targets:
        before = bool(target.Rigid)
        target.Rigid = not flexible
        changed = changed or before != bool(target.Rigid)
    _recompute(ctx, assembly)
    for target in targets:
        _record(ctx, target, created=False)
    _emit(ctx, "flexible", assembly=assembly.Name, target=targets[0].Name,
          targets=[t.Name for t in targets], flexible=flexible, changed=changed)


# ---------------------------------------------------------------------- drag

def _delta(ctx, fraction: float):
    """Placement of the whole requested move scaled by ``fraction`` (translation and rotation)."""
    import FoamApp
    params = ctx.command.params
    tools = _tools()
    translation = FoamApp.Vector(0, 0, 0)
    if params.get("translation") is not None:
        raw = params["translation"]
        if not isinstance(raw, (list, tuple)) or len(raw) != 3:
            raise _fail(ctx, "translation must be three length values [x, y, z]")
        translation = FoamApp.Vector(*(tools._mm(v) for v in raw))
    rotation = FoamApp.Rotation()
    if params.get("rotation") is not None:
        try:
            axis = tools.parse_direction(params.get("axis", "Z"), "axis")
        except ValueError as exc:
            raise _fail(ctx, str(exc)) from None
        rotation = FoamApp.Rotation(FoamApp.Vector(*axis), tools._deg(params["rotation"]) * fraction)
    return FoamApp.Placement(translation * fraction, rotation)


def _collisions(assembly, target_names: set, tolerance: float) -> list[dict]:
    """Other parts the dragged occurrence's parts penetrate (common volume above the noise floor)."""
    from . import handlers as geometry
    entries = _tools().leaf_occurrences(assembly)
    moving = [e for e in entries if target_names & set(e["chain"][1:])]
    fixed = [e for e in entries if not target_names & set(e["chain"][1:])]
    rows = []
    for left in moving:
        box = left["shape"].BoundBox
        box.enlarge(max(tolerance, 1.0e-7))
        for right in fixed:
            if not box.intersect(right["shape"].BoundBox):
                continue
            common = left["shape"].common(right["shape"])
            volume = abs(float(getattr(common, "Volume", 0.0)))
            area = float(getattr(common, "Area", 0.0))
            if volume <= 1.0e-9:
                area = geometry._contact_area(left["shape"], right["shape"])
            if volume > geometry.interference_threshold(area, tolerance, None):
                rows.append({"moving": left["name"], "other": right["name"],
                             "common_volume_mm3": round(volume, 6)})
    return rows


def drag_solve(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.DRAG: move an occurrence, re-solve, and say what it hits."""
    import FoamApp

    from ..prep.policy import DEFAULT_TOLERANCE_MM
    _GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    AO, cfg = _AO(), _cfg()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    target = AO._component(ctx, assembly, _require(ctx, "target"))
    if params.get("translation") is None and params.get("rotation") is None:
        raise _fail(ctx, "give translation, rotation or both")
    for key in ("commit", "collision", "stop_at_collision"):
        if key in params and not isinstance(params[key], bool):
            raise _fail(ctx, f"{key} must be true or false")
    commit = params.get("commit", False)
    check = params.get("collision", True) or params.get("stop_at_collision", False)
    stop = params.get("stop_at_collision", False)
    tolerance = DEFAULT_TOLERANCE_MM
    solve = getattr(assembly, "solve", None)
    if not callable(solve):
        raise _fail(ctx, "the native solver is unavailable in this runtime")
    start_placements = cfg._capture_placements(assembly)
    start = target.Placement
    names = {target.Name}
    notes = []
    broken = AO.violated(assembly)

    def pose(fraction: float):
        """Put the target at ``fraction`` of the move, solve, return (code, collisions)."""
        cfg._apply_placements(assembly, start_placements)
        # M7 D-B052-7: the rotation turns the occurrence about its own origin (the axis passes through it, as the
        # parameter says), not about the assembly origin; the translation moves it in assembly coordinates
        delta = _delta(ctx, fraction)
        target.Placement = FoamApp.Placement(start.Base + delta.Base, delta.Rotation.multiply(start.Rotation))
        code = int(solve(False))
        if code not in (0, -6):
            raise _fail(ctx, f"the native solver returned {code} ({AO.solver_meaning(code)}); "
                             "the dragged pose conflicts with the joints")
        lost = AO.broken_labels(assembly, broken) if code == 0 else []
        if lost:
            cfg._apply_placements(assembly, start_placements)
            raise _fail(ctx, f"{target.Label} cannot go there while {', '.join(lost)} "
                             f"hold{'s' if len(lost) == 1 else ''} it")
        return code, (_collisions(assembly, names, tolerance) if check else [])

    code, hits = pose(1.0)
    reached = 1.0
    if stop and hits:
        lo, hi = 0.0, 1.0
        _code0, clear = pose(0.0)
        if clear:
            cfg._apply_placements(assembly, start_placements)
            raise _fail(ctx, f"{target.Label} already collides with {clear[0]['other']} before the move")
        for _ in range(_BISECT_STEPS):
            mid = (lo + hi) / 2.0
            if pose(mid)[1]:
                hi = mid
            else:
                lo = mid
        reached = lo
        code, hits = pose(reached)
        notes.append(f"stopped at {reached * 100:.1f}% of the move: the next step collides")
    if code == -6:
        notes.append("no grounded part: the dragged pose was applied without solving")
    final = {o.Name: cfg.pack(o.Placement) for o in cfg.movable(assembly)}
    moved = [name for name, row in final.items() if row != start_placements.get(name)]
    result_pose = [round(v, 6) for v in target.Placement.Base]
    centre = _centre_mm(target)  # BUG-3922: what the user sees move, beside the placement origin
    if commit:
        if not moved:
            raise _fail(ctx, f"{target.Label} did not move: its joints hold it in that direction")
        for name in moved:
            obj = _doc(ctx).getObject(name)
            if obj is not None:
                _record(ctx, obj, created=False)
        _record(ctx, assembly, created=False)
    else:
        cfg._apply_placements(assembly, start_placements)
        for obj in (target, assembly):
            cfg._untouch(obj)
    _emit(ctx, "drag", assembly=assembly.Name, target=target.Name, committed=commit,
          solver_code=code, reached=round(reached, 6), position_mm=result_pose, centre_mm=centre,
          moved=moved if commit else [], would_move=moved, collisions=hits, notes=notes)



def _centre_mm(obj):
    """BUG-3922: the centre of *obj*'s bounding box in mm, or None when it has no shape to measure."""
    try:
        centre = obj.Shape.BoundBox.Center
        return [round(centre.x, 6), round(centre.y, 6), round(centre.z, 6)]
    except Exception:  # noqa: BLE001 - a component without a readable shape: the card names the origin only
        return None


# ---------------------------------------------------------------------- mass

def _stock_density(name: str):
    """kg/m3 of the stock FoamCAD material card called ``name`` (case-insensitive), or None."""
    cache = _stock_density.__dict__.setdefault("cache", {})
    key = name.strip().lower()
    if key not in cache:
        found = None
        try:
            import FoamApp
            import Materials  # type: ignore[import-not-found]
            for card in Materials.MaterialManager().Materials.values():
                if card.Name.lower() == key:
                    text = card.PhysicalProperties.get("Density")
                    if text:
                        found = FoamApp.Units.Quantity(text).getValueAs("kg/m^3").Value
                        break
        except Exception:  # noqa: BLE001 - a missing material module only means no stock lookup
            found = None
        cache[key] = found
    return cache[key]


def part_density(part, entry_keys, overrides: dict, default):
    """``(kg/m3 or None, source text)`` for one part, in the documented priority order."""
    from . import handlers as geometry
    from .assembly_export import part_metadata
    for key in entry_keys:
        if key in overrides:
            return overrides[key], f"override:{key}"
    typed = float(getattr(part, "FoamCADDensity", 0.0) or 0.0) if part is not None else 0.0
    if typed > 0.0:  # a density typed on the part (CAD.PART.PROPERTIES.SET) beats its material name
        return typed, "part density"
    material = part_metadata(part).get("material", "") if part is not None else ""
    if material:
        if material in overrides:
            return overrides[material], f"override:{material}"
        from .part_properties import material_entry  # noqa: PLC0415 - the material library (PLAN-034 R4b)
        entry = material_entry(part)
        if entry is not None and entry.density_kg_m3:
            return entry.density_kg_m3, f"library:{entry.id}"
        stock = _stock_density(material)
        if stock:
            return stock, f"material:{material}"
    if part is not None:
        try:
            shape_density = geometry.density_kg_m3(None, part)
        except Exception:  # noqa: BLE001
            shape_density = None
        if shape_density:
            return shape_density, "ShapeMaterial"
    if default is not None:
        return default, "default"
    return None, "none"


def _material_id(part) -> str:
    from .part_properties import material_entry  # noqa: PLC0415

    entry = material_entry(part) if part is not None else None
    return entry.id if entry is not None else ""


def mass_rollup(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.MASS: assembly mass, volume and centre of mass from per-part densities."""
    from . import handlers as geometry
    from . import assembly_scale
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    AO = _AO()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    default = (geometry.density_kg_m3(params["density"], None, "CAD.ASSEMBLY.MASS")
               if params.get("density") not in (None, "") else None)
    raw = params.get("densities") or {}
    if not isinstance(raw, dict):
        raise _fail(ctx, "densities must map a part name, label or material to a density")
    overrides = {str(k): geometry.density_kg_m3(v, None, "CAD.ASSEMBLY.MASS") for k, v in raw.items()}
    entries = _tools().leaf_occurrences(assembly)
    doc = _doc(ctx)
    rows, missing, skipped = [], [], []
    total_mass = total_volume = 0.0
    weighted = [0.0, 0.0, 0.0]
    for entry in entries:
        occurrence = entry["object"]
        chain = [doc.getObject(n) for n in entry["chain"][1:]]
        if any(o is not None and assembly_scale.is_suppressed(o) for o in chain):
            skipped.append(entry["name"])
            continue
        if any(o is not None and assembly_scale.is_lightweight(o) for o in chain):
            raise _fail(ctx, f"{occurrence.Label} is lightweight (a bounding-box stand-in); restore "
                             "its exact shape (Assembly > Lightweight off) before rolling up mass")
        solids = list(entry["shape"].Solids)
        volume = sum(abs(s.Volume) for s in solids)
        part = doc.getObject(entry["source"])
        keys = [entry["name"], entry["label"], entry["source"],
                str(getattr(part, "Label", ""))]
        density, source = part_density(part, keys, overrides, default)
        row = {"occurrence": entry["name"], "label": entry["label"], "path": entry["path"],
               "source": entry["source"], "volume_mm3": round(volume, 6),
               "density_kg_m3": density, "density_source": source, "mass_kg": None,
               "material_id": _material_id(part)}  # PLAN-034 R4b: the part's library material ("" if none)
        if density is None or not solids:
            missing.append(entry["label"])
            rows.append(row)
            continue
        mass = volume * density * 1.0e-9
        row["mass_kg"] = round(mass, 9)
        total_mass += mass
        total_volume += volume
        for solid in solids:
            share = abs(solid.Volume) * density * 1.0e-9
            centre = solid.CenterOfMass
            weighted[0] += centre.x * share
            weighted[1] += centre.y * share
            weighted[2] += centre.z * share
        rows.append(row)
    if not rows:
        raise _fail(ctx, f"{assembly.Name} has no part with a solid to weigh")
    centre = ([round(v / total_mass, 6) for v in weighted]
              if total_mass > 0 and math.isfinite(total_mass) else None)
    if missing:
        ctx.warnings.append("CAD.ASSEMBLY.MASS: no density for " + ", ".join(missing)
                            + "; give density=, densities= or a material (CAD.PART.METADATA.SET)")
    ctx.artifacts.append(OperationArtifact(kind="assembly_mass", payload={
        "assembly": assembly.Name, "rows": rows, "total_mass_kg": round(total_mass, 9),
        "total_volume_mm3": round(total_volume, 6), "center_of_mass_mm": centre,
        "unweighted": missing, "suppressed_skipped": skipped,
        "weighted_parts": sum(1 for r in rows if r["mass_kg"] is not None)}))


HANDLERS = {
    "CAD.ASSEMBLY.FLEXIBLE": set_flexible,
    "CAD.ASSEMBLY.DRAG": drag_solve,
    "CAD.ASSEMBLY.MASS": mass_rollup,
}

__all__ = ["HANDLERS", "part_density", "set_flexible", "drag_solve", "mass_rollup"]
