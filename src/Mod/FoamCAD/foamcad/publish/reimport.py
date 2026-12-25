# SPDX-License-Identifier: LGPL-2.1-or-later
"""DOC.REIMPORT.STEP / DOC.REIMPORT.DXF: update an imported part or sketch from its file, keeping associations.

BUG-1884 (PLAN-015 N9-26 Q14). ``DOC.IMPORT.*`` always makes new objects, so a changed file never reached the
mates, drawing dimensions, sketch constraints or CFD regions that hang on the old ones. A reimport swaps the
geometry of the SAME object in place and then, through the C3 identity API (``foamcad.semantic.identity``),
sorts every association into

* **kept**       the same face/edge/geometry exists unchanged,
* **moved**      the same one exists elsewhere (re-attached, safe),
* **ambiguous**  several candidates (a split face, a repeated feature): nothing is picked, the mate is suspended
                 and the candidates are listed,
* **lost**       nothing compatible is left.

The same handler is the preview: run with ``ExecutionMode.PREVIEW_ONLY`` the facade executes it on a disposable
clone (``foamcad.facade.preview``), so the report is exactly what the commit would do and the model is untouched.
The report is the ``reimport_report`` artifact; CFD/semantic regions are reported by the facade's own
``reconciliation`` artifact (a region it cannot map sends the command to review instead of committing).

Scope, stated: STEP updates a plain imported ``Part::Feature`` from a file that holds that part (one solid, or
``solid=N`` to choose one); a parametric feature is refused (it is edited, not reimported). DXF updates a sketch
from a drawing: geometry is matched by edge identity, joined endpoints are regenerated from the file, and the
sketch's own other constraints are re-applied where their geometry still exists and still solves.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from ..facade.envelope import EntityRef, OperationArtifact

OP_STEP = "DOC.REIMPORT.STEP"
OP_DXF = "DOC.REIMPORT.DXF"
UNMAPPED = ("suspend", "remove", "refuse")
_SOURCE_PROP = "ImportSource"
_SETTINGS_PROP = "ImportSettings"  # BUG-4762: how a DXF was read, as JSON; F-9-9: a STEP body's scale
_CONTAINER_TYPES = ("App::Part", "App::DocumentObjectGroup", "PartDesign::Body")
# joints and drawing dimensions are reported by the mate and dimension rows, not as features
_SKIP_FEATURE_TYPES = ("App::Link", "Assembly::AssemblyLink", "Assembly::JointGroup", "Assembly::AssemblyObject",
                       "TechDraw::DrawPage", "TechDraw::DrawViewDimension")


# ------------------------------------------------------------------ small helpers

def _h():
    from ..cad import handlers  # noqa: PLC0415 - circular at import time
    return handlers


def _fail(op, message):
    return _h().GeometryError(f"{op}: {message}")


def _unmapped_policy(op, params):
    policy = params.get("unmapped", "suspend")
    if policy not in UNMAPPED:
        raise _fail(op, "unmapped must be suspend, remove or refuse")
    return policy


def _tolerance(op, params):
    from ..cad.units import to_mm  # noqa: PLC0415

    return to_mm(params["tolerance"]) if params.get("tolerance") is not None else 0.01


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _shape_info(shape):
    box = shape.BoundBox
    com = None
    try:
        com = [round(c, 6) for c in shape.CenterOfMass]
    except Exception:  # noqa: BLE001 - a shell or a compound without mass
        pass
    return {"solids": len(shape.Solids), "faces": len(shape.Faces), "edges": len(shape.Edges),
            "volume_mm3": round(shape.Volume, 6), "area_mm2": round(shape.Area, 6),
            "bbox_mm": [round(v, 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)],
            "center_of_mass_mm": com}


def _same_info(a, b):
    if (a["solids"], a["faces"], a["edges"]) != (b["solids"], b["faces"], b["edges"]):
        return False
    scale = max(1.0, abs(a["volume_mm3"]), abs(a["area_mm2"]))
    if abs(a["volume_mm3"] - b["volume_mm3"]) > 1e-7 * scale or abs(a["area_mm2"] - b["area_mm2"]) > 1e-7 * scale:
        return False
    if any(abs(x - y) > 1e-6 for x, y in zip(a["bbox_mm"], b["bbox_mm"])):
        return False
    if a["center_of_mass_mm"] and b["center_of_mass_mm"]:
        return all(abs(x - y) <= 1e-6 for x, y in zip(a["center_of_mass_mm"], b["center_of_mass_mm"]))
    return True


def _source_path(op, ctx, target, key):
    params = ctx.command.params
    raw = params.get(key)
    if not raw and _SOURCE_PROP in target.PropertiesList:
        raw = getattr(target, _SOURCE_PROP)
    if not raw:
        raise _fail(op, f"{target.Name} has no recorded source file; pass {key}= (the changed file)")
    path = Path(str(raw))
    if not path.exists():
        raise _fail(op, f"no such file: {path}")
    if not path.stat().st_size:
        raise _fail(op, f"{path.name} is empty")
    return path


def dxf_settings(units, scale, tolerance, layers, origin, anchor, open_chains):
    """BUG-4762: how a DXF is read, in mm and plain values (``layers`` None: all of them)."""
    return {"units": units, "scale": float(scale), "tolerance": float(tolerance),
            "layers": None if layers is None else list(layers), "origin": [float(v) for v in origin],
            "anchor": anchor, "open_chains": open_chains}


def import_settings(target):
    """The `dxf_settings` or `step_settings` *target* was last (re)imported with, or {} (made before they were kept)."""
    try:
        found = json.loads(getattr(target, _SETTINGS_PROP, "") or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def step_settings(scale, centre, placed):
    """F-9-9: how a STEP body was read: the scale, the point of the body's own frame it was scaled about, and the place
    the file gives it, from where it stands after the import (``placed``)."""
    at = (placed.Base - placed.Rotation.multVec(_vector(centre)) * (scale - 1)) / scale
    return {"scale": float(scale), "centre": [float(v) for v in centre], "place": [*at, *placed.Rotation.Q]}


def _vector(values):
    import FoamApp  # noqa: PLC0415

    return FoamApp.Vector(*values)


def _standing(place, scale, centre):
    """Where a body scaled about ``centre`` of its own frame stands when the file has it at ``place``, scaled about
    the origin of the file (the reverse of `step_settings`)."""
    import FoamApp  # noqa: PLC0415

    return FoamApp.Placement(place.Base * scale + place.Rotation.multVec(_vector(centre)) * (scale - 1),
                             place.Rotation)


def step_scale(target):
    """(scale, where from) of the last (re)import of a STEP body: its own settings, for one saved before they were kept
    the report of its import, or (1, "") when neither is there."""
    from ..prep import import_record  # noqa: PLC0415

    found = import_settings(target)
    if "scale" in found:
        return float(found["scale"]), "settings"
    reports = [r for r in import_record.records(target.Document) if r.get("operation_id") == "DOC.IMPORT.STEP"
               and isinstance(r.get("import_report"), dict)]
    for report in ([r for r in reports if target.Name in (r["import_report"].get("objects") or ())]
                   or [r for r in reports if r.get("path") == getattr(target, _SOURCE_PROP, "")]):
        return float((report["import_report"].get("import_options") or {}).get("scale", 1.0)), "report"
    return 1.0, ""


def _own(shape, scale=1.0, centre=(0.0, 0.0, 0.0)):
    """A copy of *shape* in its own frame (without its placement), scaled about *centre*."""
    import FoamApp  # noqa: PLC0415

    own = shape.copy()
    own.Placement = FoamApp.Placement()
    if scale != 1.0:
        own.scale(scale, _vector(centre))
    return own


def remember_source(target, path, settings=None):
    """The file *target* was last (re)imported from: what Update from File offers first; with *settings*, how."""
    if settings is not None:
        if _SETTINGS_PROP not in target.PropertiesList:
            target.addProperty("App::PropertyString", _SETTINGS_PROP, "Import",
                               "How the file was read the last time", 0, False, True)
        setattr(target, _SETTINGS_PROP, json.dumps(settings))
    if _SOURCE_PROP not in target.PropertiesList:
        target.addProperty("App::PropertyString", _SOURCE_PROP, "Import", "File this object was last (re)imported from")
    target.ImportSource = str(path)


# ------------------------------------------------------------------ what hangs on the object

def _affected(roots):
    """{name: object} of the roots and everything built on them."""
    found = {}
    for root in roots:
        found[root.Name] = root
        for obj in root.InListRecursive:
            found[obj.Name] = obj
    return found


def _old_shape_of(obj):
    import Part  # noqa: PLC0415

    try:
        shape = Part.getShape(obj, "", transform=False)
        return shape.copy() if shape is not None and not shape.isNull() else None
    except Exception:  # noqa: BLE001
        return None


class Snapshot:
    """Everything outside the object that refers to its geometry, captured BEFORE the geometry changes."""

    def __init__(self, doc, roots, tolerance):
        from ..cad import assembly_mates as mates  # noqa: PLC0415
        from ..cad import assembly_operations as AO  # noqa: PLC0415
        from ..cad import assembly_tools as tools  # noqa: PLC0415

        self.doc, self.roots, self.tolerance = doc, list(roots), tolerance
        self.affected = _affected(self.roots)
        root_names = {r.Name for r in self.roots}
        occurrences = []
        for obj in doc.Objects:
            linked = getattr(obj, "LinkedObject", None)
            if linked is None or obj.TypeId not in ("App::Link", "Assembly::AssemblyLink"):
                continue
            if linked.Name in self.affected or root_names & {o.Name for o in linked.OutListRecursive}:
                occurrences.append(obj)
        occurrences += [r for r in self.roots if r not in occurrences]  # a joint may name the object itself
        self.occurrences = occurrences
        self.old_sources = {}
        for occ in occurrences:
            shape = _old_shape_of(getattr(occ, "LinkedObject", None) or occ)
            if shape is not None:
                self.old_sources[occ.Name] = (shape, getattr(getattr(occ, "LinkedObject", None), "Name", occ.Name))
        self.assemblies = []
        for obj in doc.Objects:
            if AO._is_assembly(obj):
                work, local_before = tools._gather_connectors(obj, occurrences, mates)
                if work:
                    self.assemblies.append((obj, work, local_before))
        self.protected = {o.Name for o in doc.Objects if "Invalid" in o.State}
        from ..drawing import handlers as HD  # noqa: PLC0415

        # the dimensions' references as they were BEFORE the change: the recompute observer refreshes the live
        # ones, which would hide what moved
        import copy  # noqa: PLC0415

        self.dim_records = {d.Name: copy.deepcopy(HD._records(d)) for d in HD.tracked_dimensions(doc)
                            if any(r.get("source") in self.affected for r in HD._records(d))}

    # -- after the change
    def remap_mates(self, ctx, policy):
        from ..cad import assembly_joint_repair as joint_repair  # noqa: PLC0415
        from ..cad import assembly_mates as mates  # noqa: PLC0415
        from ..cad import assembly_tools as tools  # noqa: PLC0415

        rows, doomed = [], []
        for assembly, work, local_before in self.assemblies:
            kept, remapped, unmapped, ambiguous = tools._remap_connectors(
                ctx, assembly, work, local_before, self.old_sources, self.tolerance, mates, joint_repair)
            rows += [dict(r, kind="mate", status="kept", reference=f"{r['joint']}.{r['element']}") for r in kept]
            rows += [dict(r, kind="mate", status="moved", reference=f"{r['joint']}.{r['from']}") for r in remapped]
            for r in unmapped:
                status = "ambiguous" if r.get("ambiguous") else "lost"
                rows.append(dict(r, kind="mate", status=status, reference=f"{r['joint']}.{r['element']}"))
            doomed += sorted({r["joint"] for r in unmapped})
        if doomed and policy != "refuse":
            tools.apply_unmapped_joints(ctx, sorted(set(doomed)), policy)
        return rows

    def dimension_rows(self, commit):
        """One row per drawing-dimension reference on the object or anything built on it."""
        from ..drawing import handlers as HD  # noqa: PLC0415

        rows = []
        for dim in HD.tracked_dimensions(self.doc):
            records = self.dim_records.get(dim.Name)
            if not records:
                continue
            for rec in records:
                if rec.get("source") not in self.affected:
                    continue
                info = HD._resolve_record(self.doc, rec)
                if info["state"] == "ok":
                    status = "moved" if info.get("identity") == "moved" else "kept"
                elif info["state"] == "review":
                    status = "ambiguous"
                else:
                    status = "lost"
                rows.append({"kind": "dimension", "dimension": dim.Name, "reference": f"{rec['source']}.{rec['name']}",
                             "status": status, "to": info.get("edge") if status != "kept" else None,
                             "candidates": list(info.get("candidates") or []), "reason": info.get("reason", "")})
            if commit:
                HD.refresh_dimension(self.doc, dim)
        return rows

    def forget_file_names(self):
        """Drop the persistent element names of the roots' edges from the tracked dimensions.

        A STEP read invents its element names per read, so a name from the previous read says nothing about the
        new file (it would call every dimension "removed"). The edge is then found by its geometry (C3 rules)."""
        import json  # noqa: PLC0415

        from ..drawing import handlers as HD  # noqa: PLC0415

        names = {r.Name for r in self.roots}
        for dim in HD.tracked_dimensions(self.doc):
            records = HD._records(dim)
            if not any(r.get("source") in names and r.get("mapped") for r in records):
                continue
            for rec in self.dim_records.get(dim.Name, ()):
                if rec.get("source") in names:
                    rec["mapped"] = ""
            if getattr(dim, "FcRefs", ""):
                for rec in records:
                    if rec.get("source") in names:
                        rec["mapped"] = ""
                dim.FcRefs = json.dumps(records)
            if dim.FcSource in names:
                dim.FcMapped = ""

    def feature_rows(self):
        """Objects built on the changed ones that no longer rebuild (they were fine before)."""
        bad = []
        for name, obj in self.affected.items():
            if obj.TypeId in _SKIP_FEATURE_TYPES or obj in self.roots or name in self.protected                     or getattr(obj, "JointType", None) is not None:
                continue
            if "Invalid" in obj.State:
                bad.append({"kind": "feature", "feature": name, "reference": name, "status": "lost",
                            "reason": f"{name} ({obj.TypeId}) no longer rebuilds on the new geometry"})
        return bad


def _summary(rows):
    out = {"kept": 0, "moved": 0, "ambiguous": 0, "lost": 0}
    for row in rows:
        out[row["status"]] += 1
    return out


def _by_kind(rows):
    return {kind: [r for r in rows if r["kind"] == kind] for kind in ("mate", "dimension", "feature", "constraint",
                                                                      "geometry")}


def _refuse_text(rows):
    worst = [r for r in rows if r["status"] in ("ambiguous", "lost")]
    return "; ".join(f"{r['kind']} {r['reference']} {r['status']}" for r in worst[:8]) + (
        f" and {len(worst) - 8} more" if len(worst) > 8 else "")


# ------------------------------------------------------------------ STEP

def _read_step(op, path, solid, old_solids):
    import Part  # noqa: PLC0415

    try:
        shape = Part.read(str(path))
    except Exception as exc:  # noqa: BLE001
        raise _fail(op, f"{path.name} could not be read as a STEP file ({exc}); nothing was changed") from exc
    if shape.isNull() or not shape.Faces:
        raise _fail(op, f"{path.name} holds no geometry; nothing was changed")
    solids = list(shape.Solids)
    note = None
    if solids:
        if solid is not None:
            if not 1 <= int(solid) <= len(solids):
                raise _fail(op, f"solid must be 1..{len(solids)} ({path.name} holds {len(solids)} solid(s))")
            shape = solids[int(solid) - 1]
        elif len(solids) == 1:
            shape = solids[0]
        elif len(solids) == old_solids:
            shape = Part.makeCompound(solids)
        else:
            raise _fail(op, f"{path.name} holds {len(solids)} solids but the object has {old_solids}; pass "
                            f"solid=1..{len(solids)} to choose the one this object comes from. Nothing was changed")
    else:
        note = f"{path.name} holds no solid (a shell or loose faces); the object is updated with that"
    if not shape.isValid():
        raise _fail(op, f"the geometry read from {path.name} is not valid; nothing was changed. Repair it first "
                        f"(PREP.ANALYZE) or fix the file")
    return shape, note


def reimport_step(ctx) -> None:
    from ..cad.assembly_scale import exact_while  # noqa: PLC0415

    H = _h()
    params = ctx.command.params
    doc = H._doc(ctx)
    target = H._object(ctx, str(H._require(ctx, "target")))
    if target.TypeId != "Part::Feature":
        raise _fail(OP_STEP, f"{target.Name} is a {target.TypeId}, not an imported solid. Reimport updates a plain "
                             f"imported Part::Feature; a feature built in FoamCAD is edited with its own tool")
    policy = _unmapped_policy(OP_STEP, params)
    tolerance = _tolerance(OP_STEP, params)
    path = _source_path(OP_STEP, ctx, target, "path")
    if path.suffix.lower() not in (".step", ".stp"):
        raise _fail(OP_STEP, f"expects a .step or .stp file, got {path.suffix or '<no extension>'}")
    old_shape = target.Shape.copy()
    old_info = _shape_info(old_shape)
    file_shape, note = _read_step(OP_STEP, path, params.get("solid"), max(1, len(old_shape.Solids)))
    recorded, known = step_scale(target)
    scale = recorded
    if params.get("scale") is not None:
        from ..cad.units import to_scalar  # noqa: PLC0415

        scale = to_scalar(params["scale"], bare_ok=True)
    kept = import_settings(target)
    centre = kept.get("centre") or target.Placement.inverse().Base
    old_own = _own(old_shape)
    if known == "report" and recorded != 1.0:
        # saved before the centre was kept, and the body may have been moved since: the one that leaves it in its place
        centre = min((centre, file_shape.Placement.inverse().Base, (0.0, 0.0, 0.0)), key=lambda c: (
            _own(file_shape, recorded, c).BoundBox.Center - old_own.BoundBox.Center).Length)
        if scale == recorded:
            ctx.warnings.append(f"{OP_STEP}: {target.Label} was imported with scale {scale:g}; the new file was read "
                                f"with the same scale.")
    new_shape = _own(file_shape, scale, centre)
    placement, standing = target.Placement, _standing(file_shape.Placement, scale, centre)
    if kept.get("place"):  # the part itself stands elsewhere in the new file: the body goes with it
        import FoamApp  # noqa: PLC0415

        *at, x, y, z, w = kept["place"]
        before = _standing(FoamApp.Placement(_vector(at), FoamApp.Rotation(x, y, z, w)), recorded, centre)
        if not before.isSame(standing, 1e-6):
            placement = placement * before.inverse() * standing
    if placement == target.Placement and _same_info(_shape_info(old_own), _shape_info(new_shape)):
        raise _fail(OP_STEP, f"{path.name} describes the same geometry as {target.Name} (same solids, faces, volume "
                             f"{old_info['volume_mm3']:g} mm3 and position); there is nothing to update")
    if not known and params.get("scale") is None:
        was, now = old_own.BoundBox, new_shape.BoundBox
        sizes = [(a, b) for a, b in ((was.XLength, now.XLength), (was.YLength, now.YLength), (was.ZLength, now.ZLength))]
        factors = [b / a for a, b in sizes if a > 1e-6]
        if len(factors) == 3 and max(factors) - min(factors) < 1e-6 * max(factors) and abs(factors[0] - 1) > 1e-6:
            ctx.warnings.append(f"{OP_STEP}: The size changed by the factor {factors[0]:g}. If the first import had a "
                                f"scale, enter it under Scale and update again.")
    with exact_while(ctx, target):
        snapshot = Snapshot(doc, [target], tolerance)
        had_names = "FileFaceNames" in target.PropertiesList or "FileEdgeColours" in target.PropertiesList
        had_colours = "FileColours" in target.PropertiesList

        snapshot.forget_file_names()
        target.Shape = new_shape
        target.Placement = placement
        remember_source(target, path, step_settings(scale, centre, standing))
        doc.recompute()
        new_info = _shape_info(target.Shape)
        losses = []
        if had_colours:
            target.removeProperty("FileColours")
            losses.append("The face colours of the previous file were dropped: a reimport does not read colours. "
                          "Colours and assembly structure come back with a fresh DOC.IMPORT.STEP.")
        if had_names:
            for prop in ("FileFaceNames", "FileEdgeColours"):
                if prop in target.PropertiesList:
                    target.removeProperty(prop)
            from ..prep.handlers import _flat_step_face_data  # noqa: PLC0415

            _flat_step_face_data(doc, path, [target], file_shape)
        from ..cad.step_compare import step_length_unit  # noqa: PLC0415

        unit = step_length_unit(path)
        if unit and unit != "mm":
            ctx.warnings.append(f"{OP_STEP}: {path.name} declares its length unit as {unit}; the reader converted it "
                                f"to millimetres, so sizes are as modelled.")
        if note:
            ctx.warnings.append(f"{OP_STEP}: {note}")

        rows = snapshot.remap_mates(ctx, policy)
        if snapshot.assemblies:
            doc.recompute()
        rows += snapshot.dimension_rows(commit=policy != "refuse")
        rows += snapshot.feature_rows()
    _finish(ctx, OP_STEP, target, path, old_info, new_info, rows, policy, losses,
            extra={"file_unit": unit, "solid": params.get("solid")})


def _finish(ctx, op, target, path, old_info, new_info, rows, policy, losses, extra=None):
    H = _h()
    summary = _summary(rows)
    kinds = _by_kind(rows)
    report = {
        "operation": op, "target": target.Name, "file": os.path.basename(str(path)), "path": str(path),
        "sha256": _sha256(path), "old": old_info, "new": new_info, "policy": policy, "summary": summary,
        "mates": kinds["mate"], "dimensions": kinds["dimension"], "features": kinds["feature"],
        "constraints": kinds["constraint"], "geometry": kinds["geometry"],
        "regions": "semantic regions are reported in the reconciliation artifact; a region that cannot be "
                   "mapped sends the update to review instead of committing",
        "losses": losses, **(extra or {}),
    }
    ctx.artifacts.append(OperationArtifact(kind="reimport_report", payload=report))
    for loss in losses:
        ctx.warnings.append(f"{op}: {loss}")
    bad = [r for r in rows if r["status"] in ("ambiguous", "lost")]
    if bad:
        ctx.warnings.append(
            f"{op}: {summary['ambiguous']} association(s) ambiguous and {summary['lost']} lost "
            f"({_refuse_text(rows)}); nothing was re-attached by guess")
    broken = [r for r in rows if r["kind"] == "feature"]
    if broken:
        raise _fail(op, "these features no longer rebuild on the new geometry, so nothing was changed: "
                        + ", ".join(r["feature"] for r in broken))
    if policy == "refuse" and bad:
        raise _fail(op, "associations would be lost or ambiguous, so nothing was changed: " + _refuse_text(rows)
                    + "; use unmapped='suspend' to update and keep them flagged, or fix the file")
    H._record(ctx, target, created=False)
    ctx.modified.append(EntityRef("object", target.Name))


# ------------------------------------------------------------------ DXF

_DXF_SOURCE_KEYS = ("units", "scale", "tolerance", "layers", "origin", "anchor", "open_chains")


def _dxf_plan(op, ctx, path, last):
    """(plan, settings): a setting that is not given is that of the *last* (re)import (BUG-4762)."""
    from ..cad import dxf_import as D  # noqa: PLC0415
    from ..cad.units import UnitError, to_mm, to_scalar  # noqa: PLC0415

    params = ctx.command.params
    try:
        origin = params.get("origin")
        origin = last.get("origin", (0.0, 0.0)) if origin is None else (to_mm(origin[0]), to_mm(origin[1]))
        scale = last.get("scale", 1.0) if params.get("scale") is None else to_scalar(params["scale"], bare_ok=True)
        tol = (last.get("tolerance", D.DEFAULT_TOLERANCE_MM) if params.get("tolerance") is None
               else to_mm(params["tolerance"]))
        layers = params.get("layers", last.get("layers")) or None  # an empty list: all of them
        settings = dxf_settings(params.get("units", last.get("units", "auto")), scale, tol, layers, origin,
                                params.get("anchor", last.get("anchor", "origin")),
                                params.get("open_chains", last.get("open_chains", "construction")))
        drawing = D.read_any(str(path))
        plan = D.plan_import(drawing, **settings)
    except (D.DxfRefusal, UnitError, IndexError, TypeError) as exc:
        raise _fail(op, f"{exc}; nothing was changed") from None
    if not plan.prims:
        raise _fail(op, f"nothing to import from {os.path.basename(str(path))} after the layer filter; "
                        f"nothing was changed")
    ctx.warnings.extend(f"{op}: {note}" for note in drawing.notes)  # BUG-4864
    return plan, settings


def _geo_sig(geometry):
    from ..drawing import handlers as HD  # noqa: PLC0415

    try:
        return HD._edge_sig(geometry.toShape())
    except Exception:  # noqa: BLE001 - a point or an unsupported curve has no edge identity
        return None


def _classify_geometry(old_sigs, new_sigs):
    """{old index: (status, [new index], reason)} by the C3 edge-identity rules."""
    from ..semantic.identity import RefStatus, classify_edge_reference  # noqa: PLC0415

    live = {f"G{k}": sig for k, sig in new_sigs.items() if sig is not None}
    result = {}
    for index, sig in old_sigs.items():
        if sig is None:
            result[index] = ("lost", [], "this kind of geometry has no edge identity")
            continue
        resolution = classify_edge_reference(sig, live)
        keys = [int(c.key[1:]) for c in resolution.candidates]
        if resolution.status is RefStatus.SAME:
            result[index] = ("kept", keys[:1], "")
        elif resolution.status is RefStatus.MOVED:
            result[index] = ("moved", keys[:1], "; ".join(resolution.reasons))
        elif resolution.status is RefStatus.LOST:
            result[index] = ("lost", [], "; ".join(resolution.reasons))
        else:
            result[index] = ("ambiguous", keys, f"{resolution.status.value}: " + "; ".join(resolution.reasons))
    # one new entity can be the answer for only one old one: a look-alike that another old entity already is
    # (kept) is not a match; two old entities claiming the same new one are both ambiguous
    taken = {k for st, ks, _r in result.values() if st == "kept" for k in ks}
    for index, (status, keys, reason) in sorted(result.items()):
        if status == "moved" and keys and keys[0] in taken:
            result[index] = ("lost", [], f"its only look-alike (Geometry{keys[0]}) is already matched to another "
                                         f"entity; the entity is gone from the file")
    claims = {}
    for index, (status, keys, _r) in result.items():
        if status == "moved" and keys:
            claims.setdefault(keys[0], []).append(index)
    for key, owners in claims.items():
        if len(owners) > 1:
            for index in owners:
                result[index] = ("ambiguous", [key], f"Geometry{', Geometry'.join(map(str, owners))} all match "
                                                       f"Geometry{key}; nothing was re-attached by guess")
    return result


def reimport_dxf(ctx) -> None:
    from ..cad.assembly_scale import exact_while  # noqa: PLC0415

    H = _h()
    params = ctx.command.params
    doc = H._doc(ctx)
    sketch = H._object(ctx, str(H._require(ctx, "target")))
    if not sketch.TypeId.startswith("Sketcher::SketchObject"):
        raise _fail(OP_DXF, f"{sketch.Name} is a {sketch.TypeId}, not a sketch")
    policy = _unmapped_policy(OP_DXF, params)
    last = import_settings(sketch)
    tolerance = (last.get("tolerance", 0.01) if params.get("tolerance") is None
                 else _tolerance(OP_DXF, params))
    path = _source_path(OP_DXF, ctx, sketch, "file")
    if path.suffix.lower() not in (".dxf", ".dwg"):
        raise _fail(OP_DXF, f"expects a .dxf (or .dwg through the configured converter) file, got "
                            f"{path.suffix or '<no extension>'}")
    plan, settings = _dxf_plan(OP_DXF, ctx, path, last)

    with exact_while(ctx, sketch):
        snapshot = Snapshot(doc, [sketch], tolerance)
        old_geometry = [(sketch.Geometry[i], bool(sketch.getConstruction(i))) for i in range(sketch.GeometryCount)]
        old_sigs = {i: _geo_sig(g) for i, (g, _c) in enumerate(old_geometry)}
        old_constraints = list(sketch.Constraints)  # standalone objects: Sketcher.Constraint cannot be copied, and these are not live
        old_info = {"geometry": len(old_geometry), "constraints": len(old_constraints),
                    "bbox_mm": [round(v, 6) for v in (sketch.Shape.BoundBox.XMin, sketch.Shape.BoundBox.YMin,
                                                       sketch.Shape.BoundBox.XMax, sketch.Shape.BoundBox.YMax)]
                    if not sketch.Shape.isNull() else None}

        from ..cad import dxf_import as D  # noqa: PLC0415

        sketch.deleteAllGeometry()
        D.populate_sketch(ctx, sketch, plan)
        new_sigs = {k: _geo_sig(sketch.Geometry[k]) for k in range(sketch.GeometryCount)}
        if len(old_geometry) == sketch.GeometryCount and all(
                sig is not None and new_sigs.get(i) is not None and _edge_equal(sig, new_sigs[i])
                for i, sig in old_sigs.items()) and not _has_user_constraints(old_constraints):
            raise _fail(OP_DXF, f"{path.name} describes the same geometry as {sketch.Name} "
                                f"({len(old_geometry)} entities); there is nothing to update")
        new_info = {"geometry": sketch.GeometryCount, "constraints": len(sketch.Constraints),
                    "bbox_mm": None, "regions": len(plan.regions)}

        classes = _classify_geometry(old_sigs, new_sigs)
        rows = []
        for index, (status, keys, reason) in sorted(classes.items()):
            g = old_geometry[index][0]
            rows.append({"kind": "geometry", "reference": f"Geometry{index}", "geometry": type(g).__name__, "status": status,
                         "to": [f"Geometry{k}" for k in keys] if status != "kept" else None, "reason": reason})
        mapping = {i: v[1][0] for i, v in classes.items() if v[0] in ("kept", "moved") and v[1]}

        # the sketch's own constraints: regenerated endpoints (Coincident) come from the file; the rest are re-applied
        skipped_coincident = 0
        for number, c in enumerate(old_constraints):
            if c.Type == "Coincident":
                skipped_coincident += 1
                continue
            refs = [(attr, getattr(c, attr)) for attr in ("First", "Second", "Third")]
            gone = [(a, v) for a, v in refs if v >= 0 and v not in mapping]
            label = c.Name or f"{c.Type}{number}"
            if gone:
                rows.append({"kind": "constraint", "reference": label, "constraint": c.Type, "status": "lost",
                             "reason": "its geometry (" + ", ".join(f"Geometry{v}" for _a, v in gone)
                                       + ") has no unambiguous match in the file"})
                continue
            moved = any(classes[v][0] == "moved" for _a, v in refs if v >= 0)
            for attr, value in refs:
                if value >= 0:
                    setattr(c, attr, mapping[value])
            added = sketch.addConstraint(c)
            solved = sketch.solve()
            if solved != 0:
                sketch.delConstraint(added)
                sketch.solve()
                rows.append({"kind": "constraint", "reference": label, "constraint": c.Type, "status": "lost",
                             "reason": "it no longer fits the new geometry (solver result %d); dropped" % solved})
                continue
            if c.Name:
                try:
                    sketch.renameConstraint(added, c.Name)
                except Exception:  # noqa: BLE001 - a clashing name keeps the constraint, not its name
                    pass
            rows.append({"kind": "constraint", "reference": label, "constraint": c.Type,
                         "status": "moved" if moved else "kept", "reason": ""})
        doc.recompute()
        new_info["constraints"] = len(sketch.Constraints)
        if not sketch.Shape.isNull():
            box = sketch.Shape.BoundBox
            new_info["bbox_mm"] = [round(v, 6) for v in (box.XMin, box.YMin, box.XMax, box.YMax)]
        remember_source(sketch, path, settings)

        losses = []
        if skipped_coincident:
            losses.append(f"{skipped_coincident} Coincident constraint(s) of the old sketch were not copied: the joined "
                          f"endpoints are regenerated from the file")
        if (params.get("sync_regions", True) and plan.regions
                and any(o.TypeId == "Part::Feature" for o in sketch.InList)):
            from ..cad import features as _features  # noqa: PLC0415
            from ..cad.dxf_import import _proxy  # noqa: PLC0415

            # A synthetic command for the sync step: its `source` is not a parameter of this operation.
            getattr(_features, "sync_sketch_regions")(_proxy(ctx, {"source": sketch.Name}))
        doc.recompute()
        rows += snapshot.remap_mates(ctx, policy)
        rows += snapshot.dimension_rows(commit=policy != "refuse")
        rows += snapshot.feature_rows()
    from ..cad.sketch_surface import left_behind  # noqa: PLC0415

    behind = left_behind(sketch)
    _finish(ctx, OP_DXF, sketch, path, old_info, new_info, rows, policy, losses + behind,
            extra={"entities_in_file": len(plan.prims), "regions_in_file": len(plan.regions), "left_behind": behind})


def _edge_equal(a, b):
    from ..semantic.identity import _edge_same  # noqa: PLC0415

    return _edge_same(a, b)


def _has_user_constraints(constraints):
    return any(c.Type != "Coincident" for c in constraints)


HANDLERS = {OP_STEP: reimport_step, OP_DXF: reimport_dxf}
