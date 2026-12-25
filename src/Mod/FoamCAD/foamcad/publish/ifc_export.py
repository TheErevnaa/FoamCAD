# SPDX-License-Identifier: LGPL-2.1-or-later
"""PUB.IFC_EXPORT (DR-7 / CR-22 / Q21): a declared IFC building subset, with a loss report.

FoamCAD solids carry no BIM semantics of their own, so the export is stated
rather than implied. Each exported object becomes one IFC element:

* its class is the one assigned (``assignments`` parameter, stored on the object as
  ``IfcClass``) or the stock BIM ``IfcType`` property when the object has one; any other
  solid becomes ``IfcBuildingElementProxy`` and the loss report says so;
* its position is the object's global placement (large coordinates are carried by
  the IfcSite placement or an IfcMapConversion, so element coordinates stay small);
* its body is the tessellated solid, shared through one IfcRepresentationMap when
  several elements have identical geometry;
* its GlobalId is derived once from the document and the object name and stored on the
  object (``IfcGlobalId``), so a re-export after editing a different element writes
  the same ids, and an edited element keeps its own.

Before anything is moved into place the file is read back with ``ifc_inspect`` (an
independent parser) and compared with what was meant to be written: hierarchy, units,
placements, counts, ids, properties. A mismatch refuses the export and writes nothing.
A report ``<file>.report.json`` lists every object, its IFC class and what was lost.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from ..replica.header import document_label, document_name
from . import ifc_inspect
from .ifc_writer import (
    CLASSES,
    GLOBAL_LOSSES,
    PROXY,
    SCHEMAS,
    SPACE,
    UNITS,
    Classification,
    ElementSpec,
    Frame,
    IfcWriteError,
    Mesh,
    ModelSpec,
    OpeningSpec,
    StoreySpec,
    derive_guid,
    is_guid,
    write_ifc,
)

STOREY_MODES = ("single", "by_group", "by_elevation")
OFFSET_MODES = ("site_placement", "map_conversion")
SCHEMA_ID = "foamcad.ifc_export/1"

#: Coordinates beyond this (mm) on an axis get a site offset on that axis.
LARGE_COORDINATE_MM = 1.0e6

#: Properties the export stores on an object so a re-export is stable.
PROP_GUID = "IfcGlobalId"
PROP_CLASS = "IfcClass"
PROP_STOREY = "IfcStorey"
PROP_ATTRIBUTES = "IfcAttributes"
PROP_GROUP = "FoamCAD IFC"
DOC_PROP = "IfcSpatialIds"
#: A void solid made by IFC import (BUG-1000): the host object's name, and the filling object's name.
PROP_OPENING_OF = "IfcOpeningOf"
PROP_FILLS = "IfcFills"

_ALIASES = {
    "wall": "IfcWall", "slab": "IfcSlab", "floor": "IfcSlab", "column": "IfcColumn", "beam": "IfcBeam",
    "member": "IfcMember", "plate": "IfcPlate", "covering": "IfcCovering", "roof": "IfcRoof",
    "railing": "IfcRailing", "door": "IfcDoor", "window": "IfcWindow", "footing": "IfcFooting", "buildingelementproxy": PROXY, "proxy": PROXY,
}
_ALIASES.update({name.lower(): name for name in CLASSES})


def infer_class(ifc_type: Any) -> str | None:
    """The declared-subset class for a BIM ``IfcType`` / class name, or None when outside it."""
    if not isinstance(ifc_type, str):
        return None
    return _ALIASES.get("".join(ifc_type.split()).lower())


def choose_offset(mins, maxs, threshold_mm: float = LARGE_COORDINATE_MM) -> tuple[float, float, float]:
    """The large-coordinate shift: per axis, the lower bound floored to a metre when beyond the threshold."""
    out = []
    for lo, hi in zip(mins, maxs):
        if max(abs(lo), abs(hi)) >= threshold_mm:
            out.append(math.floor(lo / 1000.0) * 1000.0 + 0.0)
        else:
            out.append(0.0)
    return (out[0], out[1], out[2])


def plan_storeys(records, mode: str, height_mm: float = 3000.0, elevations: dict | None = None):
    """(storeys [(name, elevation_mm)], assignment {record name: storey name}).

    ``records`` are dicts with name, zmin, group and storey (an explicit assignment or None).
    An explicit storey always wins; ``elevations`` overrides a storey's computed elevation.
    """
    if mode not in STOREY_MODES:
        raise ValueError(f"storey_mode must be one of {', '.join(STOREY_MODES)}; got {mode!r}")
    base = min((r["zmin"] for r in records), default=0.0)
    assignment: dict[str, str] = {}
    members: dict[str, list[float]] = {}
    fixed: dict[str, float] = {}
    for r in records:
        if r.get("storey"):
            name = str(r["storey"])
        elif mode == "by_group" and r.get("group"):
            name = str(r["group"])
        elif mode == "by_elevation":
            index = int(math.floor((r["zmin"] - base) / height_mm + 1e-9))
            name = f"Level {index}"
            fixed[name] = base + index * height_mm
        else:
            name = "Level 0"
            if mode == "single":
                fixed.setdefault(name, 0.0)
        assignment[r["name"]] = name
        members.setdefault(name, []).append(r["zmin"])
    storeys = []
    for name, zs in members.items():
        elevation = fixed.get(name, min(zs))
        if elevations and name in elevations:
            elevation = float(elevations[name])
        storeys.append((name, elevation))
    storeys.sort(key=lambda s: (s[1], s[0]))
    return storeys, assignment


def shape_key(vertices, triangles) -> str:
    """A key equal for two meshes that differ only by a translation (to 1e-3 mm)."""
    if not vertices:
        return ""
    lo = [min(v[i] for v in vertices) for i in range(3)]
    rounded = sorted({tuple(int(round((v[i] - lo[i]) / 1e-3)) for i in range(3)) for v in vertices})
    digest = hashlib.sha256(json.dumps([rounded, len(triangles)]).encode("ascii")).hexdigest()
    return digest[:20]


def mesh_volume(mesh: Mesh) -> float:
    total = 0.0
    for i, j, k in mesh.triangles:
        a, b, c = mesh.vertices[i], mesh.vertices[j], mesh.vertices[k]
        total += (a[0] * (b[1] * c[2] - b[2] * c[1]) + a[1] * (b[2] * c[0] - b[0] * c[2])
                  + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
    return abs(total)


# ----------------------------------------------------------------------------- report


@dataclass
class ReportRow:
    object: str
    label: str
    ifc_class: str
    mapping: str
    guid: str
    guid_origin: str
    storey: str
    type_group: str | None
    triangles: int
    volume_mm3: float
    mesh_volume_mm3: float
    notes: list[str] = field(default_factory=list)


def build_report(rows, excluded, options: dict, extra: dict | None = None) -> dict:
    objects = []
    for row in rows:
        losses = [f"exact B-Rep written as tessellation ({row.triangles} triangles)"]
        if row.ifc_class == PROXY and row.mapping.startswith("no BIM class"):
            losses.append("no BIM semantics: exported as IfcBuildingElementProxy (proxy)")
        losses.extend(row.notes)
        objects.append({
            "object": row.object, "label": row.label, "class": row.ifc_class, "mapping": row.mapping,
            "guid": row.guid, "guid_origin": row.guid_origin, "storey": row.storey,
            "type_group": row.type_group, "triangles": row.triangles,
            "brep_volume_mm3": row.volume_mm3, "mesh_volume_mm3": row.mesh_volume_mm3,
            "mesh_volume_error_mm3": round(row.volume_mm3 - row.mesh_volume_mm3, 9),
            "losses": losses,
        })
    report = {
        "schema": SCHEMA_ID,
        "options": dict(options),
        "counts": {
            "objects": len(rows),
            "proxies": sum(1 for r in rows if r.ifc_class == PROXY),
            "classified": sum(1 for r in rows if r.ifc_class != PROXY),
            "excluded": len(excluded),
            "typed_groups": len({r.type_group for r in rows if r.type_group}),
        },
        "objects": objects,
        "excluded": [{"object": name, "reason": reason} for name, reason in excluded],
        "global_losses": list(GLOBAL_LOSSES),
    }
    if extra:
        report.update(extra)
    return report


def summary_text(report: dict) -> str:
    """The loss summary shown after an export."""
    c = report["counts"]
    parts = [f"{c['objects']} object(s) written", f"{c['classified']} classified",
             f"{c['proxies']} as IfcBuildingElementProxy (no BIM class)"]
    if c["typed_groups"]:
        parts.append(f"{c['typed_groups']} shared geometry group(s)")
    if c["excluded"]:
        parts.append(f"{c['excluded']} left out")
    return "; ".join(parts)


# ----------------------------------------------------------------------------- verification


def _global_box(element):
    """The box of *element* in the model: ``(low corner, high corner)``."""
    frame = element.frame
    (xx, xy, xz), (zx, zy, zz) = frame.x_axis, frame.z_axis
    y_axis = (zy * xz - zz * xy, zz * xx - zx * xz, zx * xy - zy * xx)
    points = [[frame.origin[i] + v[0] * frame.x_axis[i] + v[1] * y_axis[i] + v[2] * frame.z_axis[i] for i in range(3)]
              for v in element.mesh.vertices]
    return [min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)]


def verify_readback(spec: ModelSpec, result: dict, expected_shift_mm=None) -> list[str]:
    """Differences between the model meant to be written and what the independent reader found."""
    bad: list[str] = list(result.get("problems", []))
    if result.get("schema") != SCHEMAS[spec.schema]:
        bad.append(f"schema reads {result.get('schema')!r}, expected {SCHEMAS[spec.schema]!r}")
    units = result.get("units", {})
    if units.get("length") != spec.unit:
        bad.append(f"length unit reads {units.get('length')!r}, expected {spec.unit!r}")
    for key, guid in (("project", spec.project_guid), ("site", spec.site_guid), ("building", spec.building_guid)):
        if (result.get(key) or {}).get("guid") != guid:
            bad.append(f"{key} id does not read back")
    agg = result.get("aggregates", {})
    if agg.get(spec.project_guid) != [spec.site_guid] or agg.get(spec.site_guid) != [spec.building_guid]:
        bad.append("project > site > building aggregation does not read back")
    if sorted(agg.get(spec.building_guid, [])) != sorted(s.guid for s in spec.storeys):
        bad.append("building > storey aggregation does not read back")
    shift = tuple(spec.site_offset_mm)
    if spec.offset_mode == "map_conversion":
        if result.get("shift_mm") is None or any(abs(result["shift_mm"][i] - shift[i]) > 1e-6 for i in range(3)):
            bad.append(f"map conversion reads {result.get('shift_mm')}, expected {shift}")
    elif result.get("site_origin_mm") is None or any(
            abs(result["site_origin_mm"][i] - shift[i]) > 1e-6 for i in range(3)):
        bad.append(f"site placement reads {result.get('site_origin_mm')}, expected {shift}")
    for storey in spec.storeys:
        got = result.get("storeys", {}).get(storey.guid)
        if got is None or got["name"] != storey.name:
            bad.append(f"storey {storey.name} does not read back")
        elif abs(got["origin_global_mm"][2] - storey.elevation_mm) > 1e-6 + 1e-12 * abs(storey.elevation_mm):
            bad.append(f"storey {storey.name} elevation reads {got['origin_global_mm'][2]}, "
                       f"expected {storey.elevation_mm}")
    elements = result.get("elements", {})
    if sorted(elements) != sorted(e.guid for e in spec.elements):
        bad.append(f"element ids differ: file has {len(elements)}, expected {len(spec.elements)}")
    groups: dict[tuple, int] = {}
    for e in spec.elements:
        if e.shape_key:
            groups[(e.shape_key, e.ifc_class)] = groups.get((e.shape_key, e.ifc_class), 0) + 1
    for e in spec.elements:
        got = elements.get(e.guid)
        if got is None:
            continue
        tag = f"{e.name} ({e.guid})"
        if got["class"] != e.ifc_class.upper():
            bad.append(f"{tag}: class reads {got['class']}, expected {e.ifc_class.upper()}")
        if got["name"] != e.name:
            bad.append(f"{tag}: name reads {got['name']!r}")
        if got["storey_name"] != e.storey:
            bad.append(f"{tag}: storey reads {got['storey_name']!r}, expected {e.storey!r}")
        for i in range(3):
            if abs(got["origin_global_mm"][i] - e.frame.origin[i]) > 1e-6 + 1e-12 * abs(e.frame.origin[i]):
                bad.append(f"{tag}: placement axis {i} reads {got['origin_global_mm'][i]!r}, "
                           f"expected {e.frame.origin[i]!r}")
                break
        if any(abs(got["z_axis"][i] - e.frame.z_axis[i]) > 1e-9 or abs(got["x_axis"][i] - e.frame.x_axis[i]) > 1e-9
               for i in range(3)):
            bad.append(f"{tag}: orientation does not read back")
        if got.get("bbox_min_global_mm") is not None and e.mesh.vertices:
            low, high = _global_box(e)
            read_box = (*got["bbox_min_global_mm"], *got["bbox_max_global_mm"])
            if any(abs(a - b) > 1e-3 + 1e-9 * abs(b) for a, b in zip(read_box, (*low, *high))):
                bad.append(f"{tag}: stands at {read_box}, expected {(*low, *high)}")
        if got["triangles"] != len(e.mesh.triangles):
            bad.append(f"{tag}: {got['triangles']} triangles read, {len(e.mesh.triangles)} written")
        expected_volume = mesh_volume(e.mesh)
        if abs(got["volume_mm3"] - expected_volume) > 1e-7 * max(1.0, expected_volume):
            bad.append(f"{tag}: volume reads {got['volume_mm3']!r}, expected {expected_volume!r}")
        shared = groups.get((e.shape_key, e.ifc_class), 0) >= 2 if e.shape_key else False
        if got["shared_geometry"] != shared:
            bad.append(f"{tag}: shared geometry reads {got['shared_geometry']}, expected {shared}")
        for pset, props in e.psets.items():
            read = got["psets"].get(pset)
            if read is None or sorted(read) != sorted(props):
                bad.append(f"{tag}: property set {pset} does not read back")
        wanted = sorted((c.system, c.reference) for c in e.classifications)
        if sorted(got["classifications"]) != wanted:
            bad.append(f"{tag}: classifications read {got['classifications']}, expected {wanted}")
        read_colour = got.get("colour")
        if (e.colour is None) != (read_colour is None) or (e.colour is not None and (
                not isinstance(read_colour, tuple) or any(abs(read_colour[i] - e.colour[i]) > 1e-6 for i in range(3)))):
            bad.append(f"{tag}: colour reads {read_colour}, expected {e.colour}")
        if (got.get("material") or "") != e.material:
            bad.append(f"{tag}: material reads {got.get('material')!r}, expected {e.material!r}")
        read_q = got.get("quantities") or {}
        if sorted(read_q) != sorted(e.quantities) or any(
                abs(read_q[n] - v) > 1e-6 * max(1.0, abs(v)) for n, v in e.quantities.items()):
            bad.append(f"{tag}: quantities read {read_q}, expected {e.quantities}")
    if len(result.get("types", {})) != sum(1 for n in groups.values() if n >= 2):
        bad.append("shared-geometry type count differs")
    return bad


# ----------------------------------------------------------------------------- document side


def _fail(ctx: HandlerContext, message: str):
    from .handlers import PublishError  # noqa: PLC0415 - handlers imports this module

    return PublishError(f"{ctx.command.command_id}: {message}")


def _choice(ctx: HandlerContext, key: str, allowed, default):
    value = ctx.command.params.get(key, default)
    if not isinstance(value, str) or value not in allowed:
        raise input_error(_fail(ctx, f"{key} must be one of {', '.join(allowed)}; got {value!r}"))
    return value


def _mm(value, what: str, ctx) -> float:
    from ..cad.units import UnitError, to_mm  # noqa: PLC0415

    try:
        return float(to_mm(value))
    except (UnitError, TypeError, ValueError) as exc:
        raise input_error(_fail(ctx, f"{what}: {exc}")) from None


def _props(obj) -> list:
    return list(getattr(obj, "PropertiesList", ()))


def _get(obj, name, default=None):
    return getattr(obj, name, default) if name in _props(obj) else default


def _set_prop(obj, name: str, value: str, doc_text: str, read_only: bool = False) -> bool:
    """Create or update a stored string property. True when the value changed."""
    was_touched = "Touched" in (getattr(obj, "State", None) or ())
    if name not in _props(obj):
        obj.addProperty("App::PropertyString", name, PROP_GROUP, doc_text)
        try:
            obj.setPropertyStatus(name, "NoRecompute")
        except Exception:  # noqa: BLE001 - older kernels have no such status
            pass
        if read_only:
            obj.setEditorMode(name, 1)
    elif getattr(obj, name) == value:
        return False
    setattr(obj, name, value)
    if not was_touched:  # an id is bookkeeping, not a model edit: do not force a recompute
        try:
            obj.purgeTouched()
        except Exception:  # noqa: BLE001
            pass
    return True


def _identity(placement) -> bool:
    return (placement.Base.Length < 1e-12 and abs(placement.Rotation.Angle) < 1e-12)


def _doc_key(doc) -> str:
    return str(getattr(doc, "Uid", "") or getattr(doc, "Name", ""))


def _is_placeholder(obj) -> bool:
    """An object that holds no shape (an IFC import's body-less element) but carries an IFC id."""
    shape = getattr(obj, "Shape", None)
    return shape is not None and (shape.isNull() or not shape.Faces) and not shape.Edges


def _restore_host(shape, cutters):
    """The host body with its holes filled back in, so the IFC host is uncut and the openings cut it.

    A cutter whose volume lies in an existing hole of the host (it overlaps no host material) is fused
    back; one that overlaps material means the host is uncut already and is left alone. Returns
    ``(shape, note or None)``; the cut host stays when the fused solid is not valid.
    """
    restored = shape
    note = None
    for cs in cutters:
        if cs is None or cs.isNull() or not cs.Solids or not shape.Solids:
            continue
        volume = abs(cs.Volume)
        if abs(restored.common(cs).Volume) > 1e-6 * volume + 1e-9:
            continue  # overlaps host material: not a hole in this host
        try:
            # only the part of the cutter inside the host's extent fills the hole: a cutter that runs through and
            # out of the host (as a door or window cutter does) must not leave its overhang fused onto the host
            box = restored.BoundBox
            import FoamApp  # noqa: PLC0415
            import Part  # noqa: PLC0415

            clip = Part.makeBox(box.XLength, box.YLength, box.ZLength, FoamApp.Vector(box.XMin, box.YMin, box.ZMin))
            filler = cs.common(clip)
            fused = restored.fuse(filler).removeSplitter() if filler.Solids else None
        except Exception:  # noqa: BLE001
            fused = None
        if fused is None or fused.isNull() or not fused.isValid() or len(fused.Solids) != len(restored.Solids):
            note = "the opening could not be fused back into its host; the host is written with the hole already cut"
            continue
        restored = fused
    if restored is not shape:
        placement = shape.Placement
        restored = restored.copy()
        restored.transformShape(placement.inverse().toMatrix())
        restored.Placement = placement
    return restored, note


def _has_faces(obj) -> bool:
    shape = getattr(obj, "Shape", None)
    return shape is not None and not shape.isNull() and bool(shape.Faces)


def candidate_rows(document) -> list[dict]:
    """The top-level shapes an export would write, with the class and storey each already resolves to."""
    from .model_bodies import bim_type, model_objects  # noqa: PLC0415

    rows = []
    for obj in model_objects(document, flatten=True, spaces=True):
        stored = infer_class(_get(obj, PROP_CLASS))
        stock = infer_class(_get(obj, "IfcType"))
        if stored:
            ifc_class, mapping = stored, "stored (IfcClass property)"
        elif stock:
            ifc_class, mapping = stock, "stock BIM IfcType property"
        elif bim_type(obj) == "Space":
            ifc_class, mapping = "", "BIM space: IfcSpace"
        else:
            ifc_class, mapping = "", "no BIM class: proxy"
        rows.append({"name": obj.Name, "label": obj.Label, "ifc_class": ifc_class, "mapping": mapping,
                     "storey": _get(obj, PROP_STOREY, "") or ""})
    return rows


def _property_type(kind: str, text: str):
    """The value *text* of an IFC Properties entry as the writer takes it: typed, or plain text when it is no *kind*."""
    try:
        if kind in ("IfcBoolean", "IfcLogical"):
            return {"type": kind, "value": {"true": True, "1": True, "false": False, "0": False}[text.strip().lower()]}
        if kind in ("IfcInteger", "IfcCountMeasure"):
            return {"type": kind, "value": int(text)}
        if kind == "IfcReal" or (kind.endswith("Measure") and kind != "IfcDescriptiveMeasure"):
            return {"type": kind, "value": float(text)}
    except (KeyError, ValueError):
        return text
    return {"type": kind, "value": text} if kind in ("IfcText", "IfcIdentifier") else text


def stock_attributes(obj) -> dict:
    """The IFC Properties and the Classification of a BIM element as `IfcAttributes` hold them (F-9-18)."""
    psets: dict = {}
    entries = _get(obj, "IfcProperties")
    for name, entry in (entries.items() if isinstance(entries, dict) else ()):
        name, _sep, pset = str(name).partition(";;")
        kind, sep, text = str(entry).partition(";;")
        psets.setdefault(pset or "Properties", {})[name] = _property_type(kind, text) if sep else str(entry)
    code = str(_get(obj, "StandardCode") or _get(obj, "Classification") or "").strip()
    # the dialog can put the name of the system in front: "Uniclass Ss_25_10", not "03 30 00"
    system, _sep, reference = code.partition(" ")
    if not reference or not re.match(r"[A-Za-z]{4}", system):
        system, reference = "Classification", code
    return {"psets": psets, "classifications": [{"system": system, "reference": reference}] if code else []}


def bim_parent(obj, ifc_type: str):
    """The level or building (by *ifc_type*) that holds *obj*, directly, through what holds it or through its host."""
    from .model_bodies import is_container  # noqa: PLC0415

    seen: set = set()
    row = [obj]
    while row:
        found = row.pop(0)
        if found.Name in seen:
            continue
        seen.add(found.Name)
        holders = [p for p in found.InList if is_container(p) and found in p.Group]
        for holder in holders:
            if str(_get(holder, "IfcType", "") or "") == ifc_type:
                return holder
        row += holders + list(_get(found, "Hosts") or ())
    return None


def level_names(levels) -> dict:
    """{level object name: storey name}: its label, made unique when two levels share one."""
    labels = [level.Label for level in levels]
    return {level.Name: level.Label if labels.count(level.Label) == 1 else f"{level.Label} ({level.Name})"
            for level in levels}


def _excluded(ctx: HandlerContext, exported: set[str]) -> list[tuple[str, str]]:
    from ..facade.dispatch import _consumes  # noqa: PLC0415
    from . import handlers as H  # noqa: PLC0415
    from ..scene.model import is_scene_object  # noqa: PLC0415
    from .model_bodies import is_container, left_out  # noqa: PLC0415

    out = []
    for obj in ctx.document.Objects:
        if obj.Name in exported or hasattr(obj, "BoundInput"):  # F-21-1: a stand-in shows a part listed itself
            continue
        if is_scene_object(obj):  # lights and view settings are no part of the model
            continue
        if _get(obj, PROP_OPENING_OF):
            host = _get(obj, PROP_OPENING_OF)
            out.append((obj.Name, f"void solid: written as an IfcOpeningElement of {host}" if host in exported
                        else f"void solid of {host}, which is not exported"))
            continue
        shape = getattr(obj, "Shape", None)
        if is_container(obj):
            out.append((obj.Name, "container; the spatial structure comes from the storey mode"))
            continue
        if shape is None or shape.isNull():
            if "Group" in _props(obj) and obj.TypeId in ("App::Part", "App::DocumentObjectGroup"):
                out.append((obj.Name, "container; the spatial structure comes from the storey mode"))
            continue
        if H._is_datum(obj):
            out.append((obj.Name, "reference geometry (origin, datum)"))
        elif not shape.Faces:
            out.append((obj.Name, "no faces (curve, sketch or point geometry)"))
        else:
            parent = next((p for p in obj.InList if _consumes(p, obj) and _has_faces(p)), None)
            out.append((obj.Name, f"consumed by {parent.Name}" if parent is not None
                        else left_out(obj, spaces=True) or "not selected"))
    return out


def element_finish(attrs: dict):
    """``(layers, profile, texture_url, texture_scale_mm)`` from ``IfcAttributes`` (BUG-743): "layers" is
    [{"material", "thickness"}] (mm), "profile" {"material", "x", "y"} (mm), "texture" {"url", "scale"}."""
    layers = [(str(l["material"]), float(l["thickness"])) for l in (attrs.get("layers") or [])]
    p = attrs.get("profile")
    profile = (str(p["material"]), float(p["x"]), float(p["y"])) if p else None
    t = attrs.get("texture") or {}
    return layers, profile, str(t.get("url") or ""), float(t.get("scale") or 1000.0)


def element_style(obj, attrs: dict) -> tuple[tuple[float, float, float] | None, str]:
    """``(colour, material)`` written for an object (BUG-743).

    Colour: what an IFC import stored (``IfcAttributes`` "colour"), else the object's shape colour in
    the GUI, else its imported face colours when they are all one colour. Material: the imported name,
    else the part's FoamCAD material property, else the stock ``Material`` object's label.
    """
    colour = attrs.get("colour")
    if colour is None:
        view = getattr(obj, "ViewObject", None)
        appearance = getattr(view, "ShapeAppearance", None) if view is not None else None
        if appearance:
            colour = tuple(appearance[0].DiffuseColor)[:3]
        else:
            kept = {tuple(round(float(c), 6) for c in tuple(f)[:3]) for f in (_get(obj, "FileColours") or ())}
            colour = kept.pop() if len(kept) == 1 else None
    if colour is not None:
        colour = tuple(round(min(1.0, max(0.0, float(c))), 6) for c in tuple(colour)[:3])
    material = str(attrs.get("material") or _get(obj, "FoamCADMaterial", "") or "")
    if not material:
        stock = _get(obj, "Material")
        material = str(getattr(stock, "Label", "") or "") if stock is not None and not isinstance(stock, str) else ""
    return colour, material


def face_colours_of(obj, attrs: dict, face_count: int):
    """One colour per B-Rep face (BUG-743), or None unless they differ: ``IfcAttributes`` "face_colours",
    else the GUI shape appearance when it holds one entry per face."""
    raw = attrs.get("face_colours")
    if raw is None:
        view = getattr(obj, "ViewObject", None)
        appearance = getattr(view, "ShapeAppearance", None) if view is not None else None
        raw = [tuple(m.DiffuseColor)[:3] for m in appearance] if appearance and len(appearance) > 1 else None
    if not raw or len(raw) != face_count:
        return None
    colours = [tuple(round(min(1.0, max(0.0, float(c))), 6) for c in tuple(f)[:3]) for f in raw]
    return colours if len(set(colours)) > 1 else None


def _tessellate(local_shape, deviation: float, face_colours=None) -> Mesh:
    if face_colours:
        verts, triangles, per_triangle = [], [], []
        for face, colour in zip(local_shape.Faces, face_colours):
            fv, ft = face.tessellate(deviation)
            base = len(verts)
            verts += [(v.x, v.y, v.z) for v in fv]
            triangles += [tuple(base + int(i) for i in t) for t in ft]
            per_triangle += [colour] * len(ft)
        closed = bool(local_shape.Shells) and all(sh.isClosed() for sh in local_shape.Shells)
        return Mesh(verts, triangles, closed, per_triangle)
    verts, faces = local_shape.tessellate(deviation)
    shells = local_shape.Shells
    closed = bool(shells) and all(s.isClosed() for s in shells)
    return Mesh([(v.x, v.y, v.z) for v in verts], [tuple(int(i) for i in f) for f in faces], closed)


def ifc_export(ctx: HandlerContext) -> None:
    """PUB.IFC_EXPORT: write the declared IFC building subset and its mapping / loss report."""
    import FoamApp  # noqa: PLC0415
    from ..cad.bim_ops import STOREY  # noqa: PLC0415
    from ..cad.partdesign import world_shape  # noqa: PLC0415
    from . import handlers as H  # noqa: PLC0415
    from .model_bodies import bim_type, export_shape, is_container, say_left_out  # noqa: PLC0415

    params = ctx.command.params
    if "path" not in params:
        raise input_error(_fail(ctx, f"requires parameter 'path'; given: {sorted(params)}"))
    path = os.path.abspath(str(params["path"]))
    if os.path.splitext(path)[1].lower() != ".ifc":
        raise input_error(_fail(ctx, f"writes an .ifc file, not {path}"))
    overwrite = bool(params.get("overwrite", False))
    if os.path.exists(path) and not overwrite:
        raise _fail(ctx, f"{path} exists; pass overwrite=True to replace it")
    schema = _choice(ctx, "schema", tuple(SCHEMAS), "IFC4")
    unit = _choice(ctx, "units", tuple(UNITS), "mm")
    storey_mode = _choice(ctx, "storey_mode", STOREY_MODES, "single")
    offset_mode = _choice(ctx, "offset_mode", OFFSET_MODES, "site_placement")
    persist = bool(params.get("persist", True))
    height_mm = _mm(params["storey_height"], "storey_height", ctx) if "storey_height" in params else 3000.0
    if height_mm <= 0:
        raise input_error(_fail(ctx, "storey_height must be positive"))
    if ctx.document is None:
        raise _fail(ctx, "needs an open document to read the solids from")
    doc = ctx.document

    objects = H._export_objects(ctx, flatten_containers=True, spaces=True)
    # void solids made by IFC import are not elements: each becomes an IfcOpeningElement of its host (BUG-1000),
    # also when only the host is named in ``objects``
    void_objects = [o for o in doc.Objects if _get(o, PROP_OPENING_OF)]
    objects = [o for o in objects if not _get(o, PROP_OPENING_OF)]
    assignments = params.get("assignments") or {}
    if not isinstance(assignments, dict):
        raise input_error(_fail(ctx, "assignments must map an object name to its settings"))
    # Cutter solids named by an assignment are voids of their host, not elements of their own (BUG-743);
    # body-less placeholders made by IFC import keep their ids and are written without a representation.
    cutter_names = {str(e.get("object")) for g in assignments.values() if isinstance(g, dict)
                    for e in (g.get("openings") or []) if isinstance(e, dict)}
    objects = [o for o in objects if o.Name not in cutter_names]
    if not params.get("objects"):
        taken = {o.Name for o in objects} | {v.Name for v in void_objects}
        objects += [o for o in doc.Objects if o.Name not in taken and _get(o, PROP_GUID) and _is_placeholder(o)
                    and not is_container(o) and not H._is_datum(o)]
    names = {o.Name for o in objects}
    unknown = [n for n in assignments if n not in names]
    if unknown:
        raise _fail(ctx, f"assignments name {', '.join(map(repr, unknown))}, which is not among the exported "
                    f"objects ({', '.join(sorted(names))})")
    deviation = H._deviation_mm(ctx, objects)
    levels = {o.Name: bim_parent(o, STOREY) for o in objects}
    storey_names = level_names({lv.Name: lv for lv in levels.values() if lv is not None}.values())

    # --- per object: class, frame, local mesh
    records = []
    for obj in objects:
        stored_json = _get(obj, PROP_ATTRIBUTES, "") or ""
        try:
            attrs = json.loads(stored_json) if stored_json else {}
        except ValueError:
            attrs = {}
        stock = stock_attributes(obj)
        given = assignments.get(obj.Name, {}) or {}
        if not isinstance(given, dict):
            raise input_error(_fail(ctx, f"assignment for {obj.Name} must be an object"))
        attrs = {**attrs, **{k: v for k, v in given.items() if k not in ("class", "storey")}}
        if "openings" not in given:
            # the opening records the import kept on the host hold the file's relationship ids (BUG-1000)
            records_by_guid = {str(o.get("guid")): o for o in (attrs.get("openings") or []) if isinstance(o, dict)}
            stored_voids = []
            for v in void_objects:
                if _get(v, PROP_OPENING_OF) != obj.Name:
                    continue
                guid = _get(v, PROP_GUID, "")
                filling = _get(v, PROP_FILLS, "") if _get(v, PROP_FILLS, "") in names else ""
                record = records_by_guid.get(guid, {})
                fill_guid = _get(doc.getObject(filling), PROP_GUID, "") if filling else ""
                stored_voids.append({
                    "object": v.Name, "name": str(json.loads(_get(v, PROP_ATTRIBUTES) or "{}").get("name") or v.Label),
                    "guid": guid, "filling": filling, "rel": str(record.get("rel") or ""),
                    "fill_rel": next((str(f.get("rel") or "") for f in record.get("fills") or ()
                                      if fill_guid and f.get("guid") == fill_guid), "")})
            if stored_voids:
                given = {**given, "openings": stored_voids}
        raw_class = given.get("class")
        if raw_class is not None:
            ifc_class, mapping = infer_class(raw_class), "assigned (assignments parameter)"
            if ifc_class is None:
                raise input_error(_fail(ctx, f"{obj.Name}: {raw_class!r} is outside the declared subset "
                                        f"({', '.join(CLASSES)})"))
        elif _get(obj, PROP_CLASS):
            ifc_class, mapping = infer_class(_get(obj, PROP_CLASS)), "stored (IfcClass property)"
            if ifc_class is None:
                raise _fail(ctx, f"{obj.Name}: stored IfcClass {_get(obj, PROP_CLASS)!r} is outside the "
                            f"declared subset ({', '.join(CLASSES)})")
        elif infer_class(_get(obj, "IfcType")):
            ifc_class, mapping = infer_class(_get(obj, "IfcType")), "stock BIM IfcType property"
        elif attrs.get("ifc_class") == SPACE:
            ifc_class, mapping = SPACE, "imported IfcSpace"
        elif bim_type(obj) == "Space":
            ifc_class, mapping = SPACE, "BIM space"
        else:
            ifc_class, mapping = PROXY, "no BIM class: proxy"
        # BUG-4760: an empty storey given here takes the stored one away
        storey = (given["storey"] if "storey" in given else _get(obj, PROP_STOREY)) or None
        level = levels[obj.Name]

        whole = shape = export_shape(obj)
        bodyless = shape.isNull() or not shape.Faces
        notes = []
        if attrs.get("ifc_class") and attrs["ifc_class"] != ifc_class and ifc_class == PROXY:
            notes.append(f"imported as {attrs['ifc_class']}, which is outside the declared subset; written as a proxy")
        if bodyless:
            base_pl = obj.Placement
            records.append({
                "obj": obj, "name": obj.Name, "label": obj.Label, "class": ifc_class, "mapping": mapping,
                "storey_given": storey, "level": storey_names[level.Name] if level is not None else None,
                "attrs": attrs, "stock": stock, "mesh": Mesh([], [], False),
                "notes": notes + ["no body: written without a representation, keeping its id, properties and relations"],
                "frame": Frame((base_pl.Base.x, base_pl.Base.y, base_pl.Base.z), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
                "zmin": base_pl.Base.z, "group": None,
                "bbox": (base_pl.Base.x, base_pl.Base.y, base_pl.Base.z) * 2, "volume": 0.0, "area": 0.0,
                "height": 0.0, "style": (None, ""), "key": "", "given": given, "frame_placement": base_pl,
                "bodyless": True,
            })
            continue
        cutters = [doc.getObject(str(e.get("object", ""))) for e in (given.get("openings") or [])
                   if isinstance(e, dict)]
        shape, restore_note = _restore_host(shape, [world_shape(c) for c in cutters if c is not None])
        if restore_note:
            notes.append(restore_note)
        elif shape is not whole:
            notes.append("holes filled back into the host body; the openings are written as IfcOpeningElements")
        placement = shape.Placement
        if _identity(placement):
            centre = shape.BoundBox.Center
            frame_placement = FoamApp.Placement(centre, FoamApp.Rotation())
            notes.append("geometry is baked into document coordinates; element origin set to its bounding-box centre")
        else:
            frame_placement = placement
        local = shape.copy()
        local.Placement = frame_placement.inverse().multiply(shape.Placement)
        face_colours = face_colours_of(obj, attrs, len(local.Faces))
        mesh = _tessellate(local, deviation, face_colours)
        if not mesh.triangles:
            raise _fail(ctx, f"{obj.Name} produced no triangles at {deviation:g} mm deviation")
        if not mesh.closed:
            notes.append("body is not a closed solid; written as an open triangulated face set")
        base = frame_placement.Base
        x_axis = frame_placement.Rotation.multVec(FoamApp.Vector(1, 0, 0))
        z_axis = frame_placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        group = obj.getParentGeoFeatureGroup()
        group = group or (obj.getParentGroup() if hasattr(obj, "getParentGroup") else None)
        records.append({
            "obj": obj, "name": obj.Name, "label": obj.Label, "class": ifc_class, "mapping": mapping,
            "storey_given": storey, "level": storey_names[level.Name] if level is not None else None,
            "attrs": attrs, "stock": stock, "mesh": mesh, "notes": notes,
            "frame": Frame((base.x, base.y, base.z), (z_axis.x, z_axis.y, z_axis.z), (x_axis.x, x_axis.y, x_axis.z)),
            "zmin": shape.BoundBox.ZMin, "group": group.Label if group is not None else None,
            "bbox": (shape.BoundBox.XMin, shape.BoundBox.YMin, shape.BoundBox.ZMin,
                     shape.BoundBox.XMax, shape.BoundBox.YMax, shape.BoundBox.ZMax),
            "volume": abs(sum(s.Volume for s in shape.Solids)) or abs(shape.Volume),
            "area": abs(shape.Area), "height": shape.BoundBox.ZLength,
            # Colour and material are the type's too: elements share geometry only when they agree. So is the place
            # of the mesh in the element's own frame: a body drawn in place and its moved twin differ there (F-9-7).
            "style": element_style(obj, attrs),
            "key": "%s|%r|%r|%r|%r" % (
                shape_key(mesh.vertices, mesh.triangles), element_style(obj, attrs), mesh.face_colours,
                element_finish(attrs)[2:], [round(min(v[i] for v in mesh.vertices), 3) + 0.0 for i in range(3)]),
            "given": given, "frame_placement": frame_placement, "bodyless": False,
        })

    # --- openings: ``assignments[name]["openings"] = [{"object": <document object>, "name": ...}]``; the
    # named object's solid is the void cut in that element (written as IfcOpeningElement); an optional
    # "filling": <exported object name> joins that element into the void (IfcRelFillsElement).
    for r in records:
        wanted = r["given"].get("openings") or []
        if not isinstance(wanted, (list, tuple)):
            raise input_error(_fail(ctx, f"{r['name']}: openings must be a list of {{'object': name}}"))
        r["openings"] = []
        inverse = r["frame_placement"].inverse()
        for n, entry in enumerate(wanted):
            cutter = doc.getObject(str(entry.get("object", ""))) if isinstance(entry, dict) else None
            if cutter is None or not getattr(cutter, "Shape", None) or cutter.Shape.isNull():
                raise input_error(_fail(ctx, f"{r['name']}: opening {entry!r} names no document object with a shape"))
            local_cutter = world_shape(cutter).copy()
            local_cutter.Placement = inverse.multiply(local_cutter.Placement)
            cutter_mesh = _tessellate(local_cutter, deviation)
            if not cutter_mesh.triangles:
                raise _fail(ctx, f"{r['name']}: opening object {cutter.Name} produced no triangles")
            stored_guid = str(entry.get("guid") or "")
            r["openings"].append(OpeningSpec(
                guid=stored_guid if is_guid(stored_guid) else derive_guid(_doc_key(doc), r["name"], "opening", str(n), cutter.Name),
                name=str(entry.get("name") or cutter.Label), frame=Frame(), mesh=cutter_mesh,
                rel_guid=str(entry.get("rel") or ""), fill_rel_guid=str(entry.get("fill_rel") or "")))
            r["openings"][-1].filling_guid = str(entry.get("filling") or "")  # object name until ids exist

    # --- storeys (an imported file's elevations stand until storey_elevations says otherwise)
    key = _doc_key(doc)
    spatial_text = _get(doc, DOC_PROP, "") if DOC_PROP in _props(doc) else ""
    try:
        spatial = json.loads(spatial_text) if spatial_text else {}
    except ValueError:
        spatial = {}
    stored_names = spatial.get("names") if isinstance(spatial.get("names"), dict) else {}
    elevations = {str(k): float(v) for k, v in (spatial.get("elevations") or {}).items()
                  if isinstance(v, (int, float))}
    elevations.update({storey_names[lv.Name]: float(lv.Placement.Base.z) for lv in levels.values() if lv is not None})
    elevations.update({str(k): _mm(v, f"storey_elevations[{k}]", ctx)
                       for k, v in (params.get("storey_elevations") or {}).items()})
    storeys, assignment = plan_storeys(
        [{"name": r["name"], "zmin": r["zmin"], "group": r["group"], "storey": r["storey_given"] or r["level"]}
         for r in records],
        storey_mode, height_mm, elevations)

    # --- large coordinates
    mins = [min(r["bbox"][i] for r in records) for i in range(3)]
    maxs = [max(r["bbox"][i + 3] for r in records) for i in range(3)]
    if "site_offset" in params and params["site_offset"] is not None:
        offset = tuple(_mm(v, "site_offset", ctx) for v in params["site_offset"])
        if len(offset) != 3:
            raise input_error(_fail(ctx, "site_offset must have three components"))
    else:
        offset = choose_offset(mins, maxs)
    effective_mode = offset_mode if any(offset) else "site_placement"

    # --- ids: stored, else derived once from the document and the object name
    used: set[str] = set()
    for r in records:
        stored = _get(r["obj"], PROP_GUID, "")
        r["guid"], r["guid_origin"] = None, "new"
        if stored and is_guid(stored) and stored not in used:
            r["guid"], r["guid_origin"] = stored, "stored"
        else:
            if stored and stored in used:
                r["guid_origin"] = "regenerated (the stored id was already used by another object)"
            attempt = 0
            guid = derive_guid(key, r["name"])
            while guid in used:
                attempt += 1
                guid = derive_guid(key, r["name"], "again", str(attempt))
            r["guid"] = guid
        used.add(r["guid"])
    by_name = {r["name"]: r["guid"] for r in records}
    for r in records:
        for opening in r["openings"]:
            if opening.filling_guid:
                if opening.filling_guid not in by_name:
                    raise input_error(_fail(ctx, f"{r['name']}: opening filling {opening.filling_guid!r} is not an "
                                            f"exported object"))
                opening.filling_guid = by_name[opening.filling_guid]

    def spatial_id(kind: str, name: str = "") -> str:
        slot = f"{kind}:{name}" if name else kind
        guid = spatial.get(slot)
        if not (guid and is_guid(guid) and guid not in used):
            guid = derive_guid(key, kind, name)
        spatial[slot] = guid
        used.add(guid)
        return guid

    project_guid = spatial_id("project")
    site_guid = spatial_id("site")
    building_guid = spatial_id("building")
    storey_specs = [StoreySpec(name, spatial_id("storey", name), elevation) for name, elevation in storeys]

    # --- the model
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in records:
        groups.setdefault((r["key"], r["class"]), []).append(r)
    elements = []
    for r in records:
        attrs = r["attrs"]
        psets = {str(k): dict(v) for k, v in r["stock"]["psets"].items()}
        for name, props in (attrs.get("psets") or {}).items():
            psets.setdefault(str(name), {}).update(props)
        volume_mesh = mesh_volume(r["mesh"])
        psets["Pset_FoamCADSource"] = {
            "SourceObject": r["name"], "SourceLabel": r["label"],
            "SolidVolume_mm3": r["volume"], "MeshVolume_mm3": volume_mesh, "DeviationMax_mm": deviation,
        }
        classifications = [Classification(str(c["system"]), str(c["reference"]), str(c.get("name", "")))
                           for c in (attrs.get("classifications") or r["stock"]["classifications"])]
        layers, profile, texture_url, texture_scale = element_finish(attrs)
        r["spec"] = ElementSpec(
            guid=r["guid"], name=str(attrs.get("name") or r["label"]), ifc_class=r["class"], frame=r["frame"],
            mesh=r["mesh"], storey=assignment[r["name"]], predefined=str(attrs.get("predefined", "NOTDEFINED")),
            shape_key=r["key"], psets=psets, classifications=classifications,
            description=str(attrs.get("description", "")), tag=r["name"],
            colour=r["style"][0], openings=r["openings"],
            material="" if (layers or profile) else r["style"][1],
            layers=layers, profile=profile, texture_url=texture_url, texture_scale_mm=texture_scale,
            quantities={} if r["bodyless"] else {"GrossVolume": r["volume"], "GrossSurfaceArea": r["area"],
                                                 "Height": r["height"]},
            bodyless=r["bodyless"], relations=dict(attrs.get("relations") or {}))
        elements.append(r["spec"])
    import time  # noqa: PLC0415

    buildings = {b.Name: b for b in (bim_parent(o, "Building") for o in objects) if b is not None}
    if len(buildings) > 1:
        ctx.warnings.append("The file holds one building; the levels of %s are all in it."
                            % ", ".join(b.Label for b in buildings.values()))
    drawn_name = next(iter(buildings.values())).Label if len(buildings) == 1 else ""
    version = ".".join(str(v) for v in FoamApp.Version()[:3])
    spec = ModelSpec(
        schema=schema, unit=unit, project_name=str(params.get("project_name") or stored_names.get("project") or document_label(doc)
                         or "FoamCAD project"),
        site_name=str(params.get("site_name") or stored_names.get("site") or "Site"),
        building_name=str(params.get("building_name") or stored_names.get("building") or drawn_name or "Building"),
        project_guid=project_guid, site_guid=site_guid, building_guid=building_guid, storeys=storey_specs,
        elements=elements, site_offset_mm=offset, offset_mode=effective_mode,
        crs_name=str(params.get("crs_name") or "FoamCAD:local"), file_name=os.path.basename(path),
        timestamp=time.strftime("%Y-%m-%dT%H:%M:%S"), application_version=version,
        tolerance_mm=max(deviation * 1e-3, 1e-6))
    try:
        text, index = write_ifc(spec)
    except IfcWriteError as exc:
        raise _fail(ctx, str(exc)) from None

    # --- independent read-back before anything is moved into place
    try:
        read = ifc_inspect.inspect_ifc(text)
    except ifc_inspect.IfcParseError as exc:
        raise _fail(ctx, f"the file did not parse when read back ({exc}); nothing was written") from None
    mismatches = verify_readback(spec, read)
    if mismatches:
        shown = "; ".join(mismatches[:5]) + (f" and {len(mismatches) - 5} more" if len(mismatches) > 5 else "")
        raise _fail(ctx, f"the file did not read back as the model, so it was not written: {shown}")

    # --- report
    type_name = {}
    for g_key, members in groups.items():
        if len(members) >= 2 and g_key[0]:
            type_name[g_key] = f"{g_key[1]} type of {members[0]['name']}"
    rows = [ReportRow(
        object=r["name"], label=r["label"], ifc_class=r["class"], mapping=r["mapping"], guid=r["guid"],
        guid_origin=r["guid_origin"], storey=assignment[r["name"]], type_group=type_name.get((r["key"], r["class"])),
        triangles=len(r["mesh"].triangles), volume_mm3=r["volume"], mesh_volume_mm3=mesh_volume(r["mesh"]),
        notes=list(r["notes"])) for r in records]
    report = build_report(
        rows, _excluded(ctx, names),
        options={"schema": schema, "units": unit, "storey_mode": storey_mode, "offset_mode": effective_mode,
                 "offset_mode_requested": offset_mode, "deviation_mm": deviation, "persist": persist,
                 "storey_height_mm": height_mm},
        extra={
            "file": path,
            "document": document_name(doc),  # BUG-2804: not a worker replica's
            "spatial": {
                "project": {"guid": project_guid, "name": spec.project_name},
                "site": {"guid": site_guid, "name": spec.site_name, "offset_mm": list(offset),
                         "carried_by": effective_mode if any(offset) else "none"},
                "building": {"guid": building_guid, "name": spec.building_name},
                "storeys": [{"name": s.name, "guid": s.guid, "elevation_mm": s.elevation_mm} for s in storey_specs],
            },
            "readback": {
                "reader": "foamcad.publish.ifc_inspect (independent STEP parser)",
                "mismatches": 0,
                "entities": read["entity_count"],
                "elements": len(read["elements"]),
                "representation_maps": index["representation_maps"],
                "mapped_items": index["mapped_items"],
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            },
        })
    if not any(offset):
        report["spatial"]["site"]["carried_by"] = "none"
    report["summary"] = summary_text(report)
    if offset_mode != effective_mode:
        ctx.warnings.append("offset_mode map_conversion was not used: no coordinate is large enough to need an offset")
    proxies = report["counts"]["proxies"]
    if proxies:
        ctx.warnings.append(f"{proxies} object(s) have no BIM class and were written as IfcBuildingElementProxy")

    # --- write staged, then move into place
    out = os.path.dirname(path)
    os.makedirs(out, exist_ok=True)
    report_path = path + ".report.json"
    staged = {path: path + ".pending", report_path: report_path + ".pending"}
    try:
        with open(staged[path], "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        with open(staged[report_path], "w", encoding="utf-8", newline="\n") as handle:
            json.dump(report, handle, indent=2, sort_keys=True)
            handle.write("\n")
        H.put_in_place(staged)
    except BaseException:
        for pending in staged.values():
            if os.path.exists(pending):
                os.remove(pending)
        raise
    say_left_out(ctx, objects, spaces=True)

    # --- remember ids and assignments on the objects (the only model change)
    if persist:
        for r in records:
            obj, changed = r["obj"], False
            changed |= _set_prop(obj, PROP_GUID, r["guid"], "IFC GlobalId, stable across re-exports", read_only=True)
            if r["mapping"].startswith(("assigned", "stored")):
                changed |= _set_prop(obj, PROP_CLASS, r["class"], "IFC class written for this object")
            if r["storey_given"]:
                changed |= _set_prop(obj, PROP_STOREY, str(r["storey_given"]), "IFC storey this object is placed in")
            elif _get(obj, PROP_STOREY):
                changed |= _set_prop(obj, PROP_STOREY, "", "")
            if r["attrs"]:
                changed |= _set_prop(obj, PROP_ATTRIBUTES, json.dumps(r["attrs"], sort_keys=True),
                                     "IFC names, properties and classifications (JSON)")
            if changed:
                ctx.modified.append(EntityRef("object", obj.Name))
        wanted = json.dumps(spatial, sort_keys=True)
        if DOC_PROP not in _props(doc):
            doc.addProperty("App::PropertyString", DOC_PROP, PROP_GROUP, "IFC ids of the project, site, building, storeys")
            changed_doc = True
        else:
            changed_doc = getattr(doc, DOC_PROP) != wanted
        if changed_doc:
            setattr(doc, DOC_PROP, wanted)
    ctx.artifacts.append(OperationArtifact(kind="ifc_export", path=path, payload=report))


__all__ = [
    "STOREY_MODES", "OFFSET_MODES", "infer_class", "choose_offset", "plan_storeys", "shape_key", "mesh_volume",
    "candidate_rows", "ReportRow", "build_report", "summary_text", "verify_readback", "ifc_export",
]
