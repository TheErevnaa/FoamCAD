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
            if getattr(child, "TypeId", "") == "Assembly::JointGroup" or hasattr(child, "BoundInput"):
                continue  # F-21-1: a stand-in shows a part held elsewhere, which is counted there
            if getattr(child, "TypeId", "") == "App::DocumentObjectGroup":
                add(getattr(child, "Group", ()))
            else:
                out.append(child)

    add(getattr(owner, "Group", ()))
    from ..facade.result_names import counted_twice  # noqa: PLC0415

    return [child for child in out if not counted_twice(child, out)]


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
    from .assembly_scale import definition, is_lightweight  # noqa: PLC0415 - imports this module

    exact = definition(occurrence) if is_lightweight(occurrence) else None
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


def _link_matrix(link):
    """F-22-16: what *link* adds to the frame of what is in the assembly it shows, its scale or mirroring and those of
    the links it goes through included; None when that is its placement alone."""
    if getattr(link, "TypeId", "") != "App::Link" or not hasattr(link, "getLinkedObject"):
        return None
    import FoamApp  # noqa: PLC0415
    matrix = link.getLinkedObject(True, FoamApp.Matrix(), True)[1]
    return None if matrix == link.Placement.toMatrix() else matrix


def _split(matrix) -> tuple:
    """``(placement, scale)`` of *matrix*, for ``placement * scale``; a mirroring is a negative first factor."""
    import FoamApp  # noqa: PLC0415
    columns = [matrix.col(i) for i in range(3)]
    scale = [round(column.Length, 9) for column in columns]
    if columns[0].cross(columns[1]).dot(columns[2]) < 0:
        scale[0] = -scale[0]
    x, y, z = (column / factor for column, factor in zip(columns, scale))
    base = matrix.col(3)
    return FoamApp.Placement(FoamApp.Matrix(x.x, y.x, z.x, base.x, x.y, y.y, z.y, base.y, x.z, y.z, z.z, base.z)), scale


def _flexible(obj) -> bool:
    return getattr(obj, "TypeId", "") == "Assembly::AssemblyLink" and not getattr(obj, "Rigid", True)


def occurrence_walk(assembly, exact=False):
    """Every component below *assembly* in tree order, those of sub-assemblies included: the one walk that the export
    record, the parts list, mass, interference and the drag check share.

    ``object``      the component; in a flexible instance its own member, which has its own place
    ``component``   the component of the definition it shows (the object itself elsewhere): names the row
    ``source``      the part or sub-assembly; None when it is gone. With *exact* a lightweight component gives its
                    part (the part's file is loaded for it), else its box, which is not walked into
    ``owner_world``, ``world``  the placement of the assembly the component stands in, and its own
    ``owner_matrix``, ``world_scale``  the same with what a mirrored or scaled sub-assembly adds (F-22-16): None as long
                    as ``owner_world`` says it all; a negative factor is a mirroring
    ``path``        the Names from *assembly* down to the component; ``names``: those and the definitions' Names
    ``suppressed``  left out by the user: nothing below it is walked
    """
    from .assembly_scale import definition, is_lightweight, is_suppressed  # noqa: PLC0415 - imports this module

    active = {identity(assembly)}

    def walk(owner, world, matrix, path, names, own_members):
        for child in _members(owner):
            link = is_occurrence(child)
            if not (link or is_assembly(child) or (hasattr(child, "Shape") and not child.Shape.isNull())):
                continue
            component, source = child, getattr(child, "LinkedObject", None) if link else child
            while own_members and is_occurrence(source):  # a flexible instance links the definition's components
                component, source = source, getattr(source, "LinkedObject", None)
            light = link and is_lightweight(child)
            if light and exact:
                source = definition(child)
            scale = [float(v) for v in getattr(child, "ScaleVector", None) or (1, 1, 1)]
            if matrix is None:
                here = world * child.Placement
            else:
                stretch = type(matrix)()
                stretch.scale(*scale)
                here, scale = _split(matrix * child.Placement.toMatrix() * stretch)
            item = {"object": child, "component": component, "source": source, "lightweight": light,
                    "owner_world": world, "owner_matrix": matrix, "world": here, "world_scale": scale,
                    "path": path + [child.Name],
                    "names": names | {child.Name, component.Name},
                    "suppressed": is_suppressed(child) or is_suppressed(component)}
            yield item
            if item["suppressed"] or not is_assembly(source):
                continue
            key = identity(source)
            if key in active:
                raise ValueError("Cyclic assembly definition at " + "/".join(item["path"]))
            active.add(key)
            flexible = _flexible(child)
            step = _link_matrix(child)
            if matrix is not None or step is not None:
                step = child.Placement.toMatrix() if step is None else step
                step = (world.toMatrix() if matrix is None else matrix) * step
            yield from walk(child if flexible else source, here, step, item["path"], item["names"], flexible)
            active.discard(key)

    yield from walk(assembly, _assembly_world(assembly), None, [assembly.Name], frozenset(), False)


def components_below(objects) -> list:
    """The components (links) among *objects* and below them, each once: groups, parts, assemblies and the
    definitions of sub-assemblies are gone through; what the user suppressed is left out."""
    from ..publish.model_bodies import is_container  # noqa: PLC0415 - publish imports the CAD side
    from .assembly_scale import is_suppressed  # noqa: PLC0415 - imports this module

    out, seen = [], set()

    def add(obj):
        if obj is None or identity(obj) in seen:
            return
        seen.add(identity(obj))
        if is_occurrence(obj):
            if is_suppressed(obj):
                return
            if not _flexible(obj):
                shown = getattr(obj, "LinkedObject", None)
                if not is_occurrence(shown):  # else the component of a sub-assembly that this one repeats
                    out.append(obj)
                add(shown)
                return
        elif not (is_assembly(obj) or is_container(obj)):
            return
        for child in _members(obj):
            add(child)

    for obj in objects:
        add(obj)
    return out


def stand_ins(objects) -> tuple:
    """``(lightweight, without a part)``: the components among and below *objects* that do not show their part, and the
    lightweight ones that one of *objects* is built from (F-22-14, a file of before that was refused)."""
    from .assembly_scale import is_lightweight  # noqa: PLC0415 - imports this module

    light, gone = [], []
    for obj in components_below(objects):
        if is_lightweight(obj):
            light.append(obj)
        elif getattr(obj, "LinkedObject", None) is None:
            gone.append(obj)
    return light + [obj for obj in _boxes_built_in(objects) if obj not in light], gone


def _boxes_built_in(objects) -> list:
    """The lightweight components that a feature among or below *objects* is built from."""
    from .assembly_scale import box_of, features_built_from  # noqa: PLC0415 - imports this module

    memo, built = {}, []
    for doc in open_documents():
        for box in doc.findObjects("Part::Feature", "_LW"):
            for obj in box.InList:
                if is_occurrence(obj) and box_of(obj) is box:
                    features = {identity(o) for o in features_built_from([obj], memo)}
                    if features:
                        built.append((obj, features))
    if not built:
        return []
    below, pending = set(), list(objects)
    while pending:
        obj = pending.pop()
        if obj is not None and identity(obj) not in below:
            below.add(identity(obj))
            pending += [getattr(obj, "LinkedObject", None)] if is_occurrence(obj) else getattr(obj, "Group", None) or ()
    return [obj for obj, features in built if features & below]


def placed_compound(objects):
    """The shapes *objects* show now, where they stand in the document, as one compound."""
    import Part  # noqa: PLC0415

    shapes = []
    for obj in objects:
        shape = Part.getShape(obj)
        if shape.isNull():
            continue
        parent = obj.getParentGeoFeatureGroup()
        if parent is not None:
            shape = shape.copy(False)
            shape.Placement = parent.getGlobalPlacement() * shape.Placement
        shapes.append(shape)
    return Part.makeCompound(shapes)


def not_exact(objects, action: str) -> str:
    """Why *action* cannot have the shape of *objects*: a component's part is gone, or a component shows a box instead
    of its part. "" when all of them show their parts."""
    from .assembly_operations import missing_part  # noqa: PLC0415 - imports this module
    from .assembly_scale import lightweight_text  # noqa: PLC0415 - imports this module

    light, gone = stand_ins(objects)
    if gone:
        return "; ".join(missing_part(obj) for obj in gone[:3])
    return lightweight_text(light, action) if light else ""


def check_exportable(objects, command: str) -> None:
    """Refuse a file or hand-over that would hold a box, or nothing, in the place of a part."""
    text = not_exact(objects, "export")
    if text:
        from .assembly_operations import _helpers  # noqa: PLC0415 - imports this module

        raise _helpers()[0](f"{command}: {text}")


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
    for item in occurrence_walk(assembly, exact=True):
        if item["suppressed"]:
            continue
        child, source, path = item["object"], item["source"], "/".join(item["path"])
        label = str(item["component"].Label)
        if source is None and missing is None:
            raise ValueError("Unresolved occurrence %s; STEP export refused" % path)
        if source is None:
            missing.append(path)
            rows.append({"path": path, "metadata": {},
                         "identity": {"document": document_name(child.Document), "object": child.Name},
                         "label": label, "type": "occurrence", "leaf_part": True,
                         "unresolved": True,
                         "source": {"document": "", "object": child.Name, "label": label},
                         "local_placement": _placement(child.Placement),
                         "world_placement": _placement(item["world"])})
            continue
        source_doc, source_name = identity(source)
        if not source_doc or not source_name:
            raise ValueError("Source identity is incomplete at " + path)
        rows.append({
            "path": path,
            "metadata": part_metadata(source),
            "material": part_material(source),
            "identity": {"document": document_name(child.Document), "object": child.Name},
            "label": label,
            "type": ("occurrence" if is_occurrence(child) else
                     "subassembly" if is_assembly(child) else "direct_part"),
            "leaf_part": not is_assembly(source),
            "source": {"document": source_doc, "object": source_name,
                       "label": str(getattr(source, "Label", source_name))},
            "local_placement": _placement(child.Placement),
            "world_placement": _placement(item["world"]),
            **({} if item["world_scale"] == [1, 1, 1] else {"world_scale": item["world_scale"]}),
        })
        if not is_assembly(source) and not hasattr(source, "Shape"):
            raise ValueError("Unsupported occurrence source at " + path)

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
    refused = not_exact([assembly], "export")
    if refused:
        raise ValueError(refused)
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
        from ..publish.handlers import without_suppressed  # noqa: PLC0415 - publish imports the CAD side

        with without_suppressed([assembly]) as (written, _faces, _styles):
            writer(written, str(temporary[0]))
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
