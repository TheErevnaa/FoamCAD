# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly STEP export with an occurrence-aware BOM and audit manifest.

App side, so the CAD.ASSEMBLY.EXPORT facade op (agents, headless) and the
GUI's Export STEP / BOM command write the same files.

This path exports the selected native assembly through FoamCAD's Import STEP
writer. It is separate from FoamCAD's published fluid-region geometry export.
The JSON manifest is the precise native occurrence/placement record; STEP
consumers vary in how much of that structure they retain on import.
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
from collections import Counter
from pathlib import Path


def is_assembly(obj):
    return bool(obj is not None and getattr(obj, "isDerivedFrom", lambda *_: False)(
        "Assembly::AssemblyObject"))


def is_occurrence(obj):
    return getattr(obj, "TypeId", "") in ("App::Link", "Assembly::AssemblyLink")


def document_name(doc) -> str:
    """M7 D-B054-2: the Name of the user's document ``doc`` stands for. A routed export runs on a worker's scratch
    copy (``base_<hex>``); the BOM and manifest name the user's document, as the agent route does."""
    if doc is None:
        return ""
    from ..replica.header import document_name as standing  # noqa: PLC0415
    return standing(doc)


def identity(obj):
    return (document_name(getattr(obj, "Document", None)), getattr(obj, "Name", ""))


#: Part metadata written by CAD.PART.METADATA.SET: BOM column -> App property.
METADATA_FIELDS = {
    "part_number": "FoamCADPartNumber",
    "revision": "FoamCADRevision",
    "description": "FoamCADDescription",
    "material": "FoamCADMaterial",
    "fidelity": "FoamCADFidelity",
    "mass_source": "FoamCADMassSource",
}
BOM_COLUMNS = ("source_document", "source_object", "source_label", "quantity",
               *METADATA_FIELDS)


def part_metadata(obj):
    """The BOM metadata stored on a part, "" for anything not set."""
    return {field: str(getattr(obj, prop, "") or "") for field, prop in METADATA_FIELDS.items()}


def part_material(obj) -> dict:
    """PLAN-034 R4b: ``{material_id, density_kg_m3}`` of a part: its material's id in FoamCAD's material
    library ("" when the library does not know the material) and the density its mass uses (the one typed on
    the part, else the library's; None when neither is known)."""
    from .part_properties import DENSITY_PROPERTY, material_entry  # noqa: PLC0415 - imports this module

    entry = material_entry(obj)
    typed = float(getattr(obj, DENSITY_PROPERTY, 0.0) or 0.0)
    return {"material_id": entry.id if entry is not None else "",
            "density_kg_m3": typed if typed > 0.0 else (entry.density_kg_m3 if entry is not None else None)}


LIMITATIONS = (
    "STEP carries exact geometry and may carry product names and assembly "
    "structure, depending on the receiving STEP importer. Duplicate labels "
    "may be renamed on import. Native links, joints, grounding, editable "
    "feature history, suppression, and semantic regions are not certified "
    "for STEP round trip. Keep the .foamcad source for editing."
)


def _placement(value):
    base = value.Base
    rotation = value.Rotation
    return {
        "position_mm": [float(base.x), float(base.y), float(base.z)],
        "rotation_quaternion": [float(value) for value in rotation.Q],
    }


def _assembly_world(assembly):
    world = assembly.Placement
    current = assembly
    seen = {id(current)}
    while True:
        parents = [obj for obj in getattr(current, "InList", ()) or ()
                   if is_assembly(obj) and current in getattr(obj, "Group", ())]
        if not parents:
            return world
        if len(parents) != 1 or id(parents[0]) in seen:
            raise ValueError("Ambiguous or cyclic assembly ancestry")
        current = parents[0]
        seen.add(id(current))
        world = current.Placement * world


def _members(owner):
    """Owner's children with plain folders flattened away, each object once.

    A folder (App::DocumentObjectGroup) has no Placement but does carry a
    compound Shape, and an assembly lists a filed link both directly and in
    its folder (BUG-099).
    """
    out, seen = [], set()

    def add(children):
        for child in children or ():
            if id(child) in seen:
                continue
            seen.add(id(child))
            if getattr(child, "TypeId", "") == "Assembly::JointGroup":
                continue
            if getattr(child, "TypeId", "") == "App::DocumentObjectGroup":
                add(getattr(child, "Group", ()))
            else:
                out.append(child)

    add(getattr(owner, "Group", ()))
    return out


def occurrence_names(rows, key):
    """BUG-3696: rows of different parts under the same name (a 'Body' of every part file) are named by their
    occurrence too: 'Body (Housing)'. A part used once is named by its occurrence as well (R13-C2: 'Cut', the last
    feature of M9_hinge_final, is 'Cut (Hinge)'), unless a part number names the row or the occurrence is only the
    part's name numbered (BUG-4383: 'Base_1', 'Base001' add nothing, so the row stays 'Base'). ``key`` is the row's
    name column; the rows are changed in place (pure)."""
    parts = {}
    for row in rows:
        parts.setdefault(row[key], set()).add((row["source_document"], row["source_object"]))
    for row in rows:
        once = (row.get("total_quantity", row.get("quantity", 1)) == 1
                and row[key] == row.get("source_label", row[key])
                and not row.get("part_number")  # the docstring's "unless a part number names the row"
                and not re.fullmatch(re.escape(row[key]) + r"[_ ]?\d+", row["occurrence"] or ""))
        if row["occurrence"] and row["occurrence"] != row[key] and (len(parts[row[key]]) > 1 or once):
            row[key] = "%s (%s)" % (row[key], row["occurrence"])
    return rows


#: CAD.ASSEMBLY.LIGHTWEIGHT's record on an occurrence (assembly_scale.EXACT_PROPERTY): its exact definition.
EXACT_PROPERTY = "FoamCADExactSource"


def exact_source(occurrence, linked):
    """BUG-2798: the definition an occurrence stands for. A lightweight occurrence links a bounding-box stand-in
    (``PartA_LW``, "PartA (lightweight box)") but is still PartA: its BOM row, part number and source are PartA's.
    Anything else: ``linked``."""
    exact = exact_object(getattr(occurrence, "Document", None), getattr(occurrence, EXACT_PROPERTY, "") or "")
    return exact if exact is not None else linked


def exact_key(document, source) -> str:
    """BUG-4367: how an exact definition is recorded from *document*: its name, or ``Doc#Name`` when it lives in
    another (linked part) document."""
    other = getattr(source, "Document", None)
    if other is None or other is document or getattr(other, "Name", None) == getattr(document, "Name", None):
        return source.Name
    return f"{other.Name}#{source.Name}"


def open_documents():
    try:
        import FoamApp  # noqa: PLC0415
        return tuple(FoamApp.listDocuments().values())
    except ImportError:
        return ()


def exact_object(document, key):
    """The object an ``exact_key`` names, seen from *document*; None when it (or its document) is gone."""
    if not key or document is None:
        return None
    doc_name, qualified, name = key.rpartition("#")
    if qualified and doc_name != getattr(document, "Name", None):
        document = next((d for d in open_documents() if d.Name == doc_name), None)
        if document is None:
            return None
    return document.getObject(name)


def assembly_manifest(assembly, missing=None):
    """Describe every occurrence path without collapsing repeated definitions.

    ``missing``: None refuses an occurrence whose part is not loaded (a STEP export cannot write it). A list (the
    BOM, BUG-3696 R13-C2) collects their paths instead and lists each as a row of its own, named by the occurrence,
    so one missing part file does not empty the whole bill of materials."""
    if not is_assembly(assembly):
        raise ValueError("Choose a native Assembly object as export scope")
    document = getattr(assembly, "Document", None)
    if document is None:
        raise ValueError("Assembly has no owning document")
    rows = []
    active_definitions = set()

    def walk(owner, world, path):
        for child in _members(owner):
            direct_part = (not is_occurrence(child) and not is_assembly(child)
                           and hasattr(child, "Shape")
                           and not child.Shape.isNull())
            if not (is_occurrence(child) or is_assembly(child) or direct_part):
                continue
            child_path = path + [child.Name]
            child_world = world * child.Placement
            source = getattr(child, "LinkedObject", None) if is_occurrence(child) else child
            if source is None and missing is not None:
                missing.append("/".join(child_path))
                rows.append({"path": "/".join(child_path), "metadata": {},
                             "identity": {"document": document_name(child.Document), "object": child.Name},
                             "label": str(child.Label), "type": "occurrence", "leaf_part": True,
                             "unresolved": True,
                             "source": {"document": "", "object": child.Name, "label": str(child.Label)},
                             "local_placement": _placement(child.Placement),
                             "world_placement": _placement(child_world)})
                continue
            if source is None:
                raise ValueError("Unresolved occurrence %s; STEP export refused" % "/".join(child_path))
            source = exact_source(child, source)
            source_doc, source_name = identity(source)
            if not source_doc or not source_name:
                raise ValueError("Source identity is incomplete at " + "/".join(child_path))
            row = {
                "path": "/".join(child_path),
                "metadata": part_metadata(source),
                "material": part_material(source),
                "identity": {"document": document_name(child.Document), "object": child.Name},
                "label": str(child.Label),
                "type": ("occurrence" if is_occurrence(child) else
                         "subassembly" if is_assembly(child) else "direct_part"),
                "leaf_part": not is_assembly(source),
                "source": {"document": source_doc, "object": source_name,
                           "label": str(getattr(source, "Label", source_name))},
                "local_placement": _placement(child.Placement),
                "world_placement": _placement(child_world),
            }
            rows.append(row)
            if is_assembly(source):
                key = identity(source)
                if key in active_definitions:
                    raise ValueError("Cyclic assembly definition at " + row["path"])
                active_definitions.add(key)
                try:
                    walk(source, child_world, child_path)
                finally:
                    active_definitions.remove(key)
            elif not hasattr(source, "Shape"):
                raise ValueError("Unsupported occurrence source at " + row["path"])

    root_world = _assembly_world(assembly)
    active_definitions.add(identity(assembly))
    walk(assembly, root_world, [assembly.Name])
    if not any(row["leaf_part"] for row in rows):
        raise ValueError("Assembly has no parts to export")
    counts = Counter(
        (row["source"]["document"], row["source"]["object"], row["source"]["label"])
        for row in rows if row["leaf_part"])
    # PLAN-034 R4b: each BOM row also carries its material's library id and density (not CSV columns)
    metadata = {(row["source"]["document"], row["source"]["object"]): {**row["metadata"], **(row.get("material") or {})}
                for row in rows if row["leaf_part"]}
    bom = [
        {"source_document": doc_name, "source_object": obj_name,
         "source_label": label, "quantity": count, **metadata[(doc_name, obj_name)]}
        for (doc_name, obj_name, label), count in sorted(counts.items())
    ]
    return {
        "schema": "foamcad.assembly-export.v1",
        "scope": {"document": document_name(document), "assembly": assembly.Name,
                  "label": str(assembly.Label)},
        "units": "mm",
        "occurrence_count": sum(item["quantity"] for item in bom),
        "nodes": rows,
        "bom": bom,
        "step_limitations": LIMITATIONS,
    }


def export_assembly(assembly, step_path, *, overwrite=False, writer=None):
    """Write one STEP plus JSON manifest and CSV BOM as a coherent set."""
    path = Path(step_path).resolve()
    if path.suffix.lower() not in (".step", ".stp"):
        raise ValueError("Assembly export path must end in .step or .stp")
    manifest = assembly_manifest(assembly)
    manifest_path = path.with_suffix(".assembly.json")
    bom_path = path.with_suffix(".bom.csv")
    outputs = (path, manifest_path, bom_path)
    if not overwrite and any(item.exists() for item in outputs):
        raise FileExistsError("Assembly STEP, manifest, or BOM already exists")
    if not path.parent.is_dir():
        raise ValueError("Export directory does not exist")
    if writer is None:
        import Import  # noqa: PLC0415 - native STEP writer, loaded in FoamCAD
        writer = Import.export
    temporary = [item.with_name(item.stem + ".foamcad-pending" + item.suffix)
                 for item in outputs]
    backups = [item.with_name(item.stem + ".foamcad-backup" + item.suffix)
               for item in outputs]
    if any(item.exists() for item in (*temporary, *backups)):
        raise FileExistsError("A pending assembly export already exists")
    installed = []
    success = False
    try:
        writer([assembly], str(temporary[0]))
        if not temporary[0].is_file() or temporary[0].stat().st_size == 0:
            raise RuntimeError("Native STEP writer produced no geometry")
        temporary[1].write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        with temporary[2].open("w", encoding="utf-8", newline="") as stream:
            table = csv.DictWriter(stream, fieldnames=BOM_COLUMNS, extrasaction="ignore")
            table.writeheader()
            table.writerows(manifest["bom"])
        if overwrite:
            for destination, backup in zip(outputs, backups):
                if destination.exists():
                    shutil.copy2(destination, backup)
        for source, destination in zip(temporary, outputs):
            os.replace(source, destination)
            installed.append(destination)
        success = True
    except Exception:
        for destination in installed:
            destination.unlink(missing_ok=True)
        for destination, backup in zip(outputs, backups):
            if backup.exists():
                os.replace(backup, destination)
        raise
    finally:
        for item in temporary:
            if item.exists():
                item.unlink()
        if success:
            for item in backups:
                item.unlink(missing_ok=True)
    return {"step": str(path), "manifest": str(manifest_path),
            "bom": str(bom_path), "occurrence_count": manifest["occurrence_count"],
            "limitations": LIMITATIONS}
