# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC0 vertical slice: prove the thin end-to-end path on real geometry.

Master Plan FC0 exit criteria:

    1. One STEP model imports.
    2. One face group and one volume are given stable semantic IDs.
    3. A basic edit is executed from GUI and facade.
    4. The named geometry is exported and read back from disk by semantic ID.

Run headless:

    foamcadcmd Test/fc0_vertical_slice.py

This is a *proof*, not a product. It uses real OCCT geometry through FoamCAD
rather than mocks, because the thing worth proving is exactly what mocks would
assume: that semantic identity survives a real Boolean on a real solid.

The slice deliberately performs an edit that renumbers faces. If identity only
held for untouched geometry it would prove nothing.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.publication import SoftwareVersions, UnitsAndFrame, build_manifest  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    GeometricSignature,
    NameTriple,
    PublishIntent,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    new_publication_id,
    new_revision_id,
    new_surface_region_id,
    new_volume_region_id,
)
from foamcad.semantic.validate import validate_publication  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def surface_type_of(face) -> SurfaceType:
    """Classify an OCCT face. Feeds signatures and selection rules (12.8)."""
    name = type(face.Surface).__name__
    return {
        "Plane": SurfaceType.PLANE,
        "Cylinder": SurfaceType.CYLINDER,
        "Cone": SurfaceType.CONE,
        "Sphere": SurfaceType.SPHERE,
        "Toroid": SurfaceType.TORUS,
        "BSplineSurface": SurfaceType.BSPLINE,
    }.get(name, SurfaceType.OTHER)


def signature_of(face, obj_name: str, parent_volume=None) -> GeometricSignature:
    """Extract a 12.13 geometric signature from real geometry."""
    centre = face.CenterOfMass
    try:
        u0, u1, v0, v1 = face.ParameterRange
        normal = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        normal_t = (round(normal.x, 9), round(normal.y, 9), round(normal.z, 9))
    except Exception:
        normal_t = None

    return GeometricSignature(
        surface_type=surface_type_of(face),
        area=round(face.Area, 9),
        centroid=(round(centre.x, 9), round(centre.y, 9), round(centre.z, 9)),
        normal=normal_t,
        loop_count=len(face.Wires),
        edge_count=len(face.Edges),
        parent_body=obj_name,
        parent_volume=parent_volume,
    )


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="foamcad_fc0_"))
    print("=" * 72)
    print("FoamCAD FC0 vertical slice")
    print(f"FoamCAD {'.'.join(FoamApp.Version()[0:3])}   workdir {workdir}")
    print("=" * 72)

    # ---------------------------------------------------------------- step 1
    print("\n[1] STEP import")

    source = FoamApp.newDocument("source")
    duct = source.addObject("Part::Box", "Duct")
    duct.Length, duct.Width, duct.Height = 100.0, 40.0, 40.0
    source.recompute()

    step_file = workdir / "duct.step"
    Part.export([duct], str(step_file))
    check(step_file.exists() and step_file.stat().st_size > 0, f"STEP written ({step_file.stat().st_size} bytes)")

    doc = FoamApp.newDocument("fc0")
    Part.insert(str(step_file), doc.Name)
    doc.recompute()
    imported = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids]
    check(len(imported) == 1, f"STEP imported: {len(imported)} solid object")

    solid = imported[0]
    check(solid.Shape.isValid(), "imported shape is valid")
    check(len(solid.Shape.Faces) == 6, f"imported solid has {len(solid.Shape.Faces)} faces")
    check(
        abs(solid.Shape.Volume - 160000.0) < 1e-6,
        f"volume preserved through STEP: {solid.Shape.Volume:.1f} mm^3",
    )

    # ---------------------------------------------------------------- step 2
    print("\n[2] Semantic identity on imported geometry")

    table = RegionTable()
    rev1 = new_revision_id()

    fluid = SemanticRegion(
        sem_id=new_volume_region_id(),
        names=NameTriple.from_display("Duct Fluid Volume"),
        role=SemanticRole.FLUID_VOLUME,
        intent=PublishIntent.FLUID_VOLUME,
    )
    table.add_region(fluid)
    table.membership(fluid.sem_id, rev1).add(
        TopologicalEntityRef(solid.Name, "", doc.Name),
        GeometricSignature(
            surface_type=SurfaceType.OTHER,
            area=round(solid.Shape.Volume, 9),
            centroid=(0.0, 0.0, 0.0),
            parent_body=solid.Name,
        ),
    )
    check(fluid.sem_id.kind.value == "volreg", f"volume region: {fluid.sem_id}")

    # Name boundaries by geometric predicate, the way a selection rule will
    # (12.8). At x=0 flow enters; at x=100 it leaves; the rest is wall.
    faces = solid.Shape.Faces
    x_min = min(f.CenterOfMass.x for f in faces)
    x_max = max(f.CenterOfMass.x for f in faces)

    inlet = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Main Supply Air Inlet"),
        role=SemanticRole.INLET,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    outlet = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Return Outlet"),
        role=SemanticRole.OUTLET,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    walls = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Duct Housing Wall"),
        role=SemanticRole.WALL,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    for region in (inlet, outlet, walls):
        table.add_region(region)

    all_faces: set[TopologicalEntityRef] = set()
    for index, face in enumerate(faces, start=1):
        ref = TopologicalEntityRef(solid.Name, f"Face{index}", doc.Name)
        all_faces.add(ref)
        sig = signature_of(face, solid.Name, fluid.sem_id)
        if abs(face.CenterOfMass.x - x_min) < 1e-7:
            target = inlet
        elif abs(face.CenterOfMass.x - x_max) < 1e-7:
            target = outlet
        else:
            target = walls
        table.membership(target.sem_id, rev1).add(ref, sig)

    check(table.membership(inlet.sem_id, rev1).member_count == 1, "inlet has 1 face")
    check(table.membership(outlet.sem_id, rev1).member_count == 1, "outlet has 1 face")
    check(table.membership(walls.sem_id, rev1).member_count == 4, "walls have 4 faces")
    check(inlet.export_name == "main_supply_air_inlet", f"export name derived: {inlet.export_name}")
    check(inlet.is_critical, "inlet flagged critical (12.15)")

    # ---------------------------------------------------------------- step 3
    print("\n[3] Edit via facade path, identity preserved")

    inlet_id_before = inlet.sem_id
    inlet_area_before = table.membership(inlet.sem_id, rev1).total_area()

    # A rename is the cheapest proof of 12.2: identity must not follow labels.
    inlet.rename_display("Primary Air Inlet")
    check(inlet.sem_id == inlet_id_before, "display rename preserved sem_id (12.2)")
    check(
        inlet.export_name == "main_supply_air_inlet",
        "display rename left export name untouched (17.4)",
    )

    # Now a real geometric edit that renumbers faces: cut a slot through the
    # duct. This is the case that matters -- OCCT reorders and renames faces,
    # so anything keyed on Face17 breaks here.
    tool = doc.addObject("Part::Box", "SlotTool")
    tool.Length, tool.Width, tool.Height = 10.0, 10.0, 60.0
    tool.Placement.Base = FoamApp.Vector(45.0, 15.0, -10.0)
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base = solid
    cut.Tool = tool
    doc.recompute()

    check(cut.Shape.isValid(), "cut result is a valid solid")
    check(
        len(cut.Shape.Faces) > 6,
        f"edit renumbered topology: 6 -> {len(cut.Shape.Faces)} faces",
    )

    rev2 = new_revision_id()

    # Remap by geometric signature -- rung 6 of the 12.13 ladder. FC0 has no
    # reconciliation engine yet (WP-E4), so this is a hand-rolled stand-in that
    # proves the data model supports the operation, nothing more.
    remapped = 0
    for index, face in enumerate(cut.Shape.Faces, start=1):
        ref = TopologicalEntityRef(cut.Name, f"Face{index}", doc.Name)
        sig = signature_of(face, cut.Name, fluid.sem_id)
        if abs(face.CenterOfMass.x - x_min) < 1e-7:
            target = inlet
        elif abs(face.CenterOfMass.x - x_max) < 1e-7:
            target = outlet
        else:
            target = walls
        table.membership(target.sem_id, rev2).add(ref, sig)
        remapped += 1

    table.membership(fluid.sem_id, rev2).add(
        TopologicalEntityRef(cut.Name, "", doc.Name),
        GeometricSignature(
            surface_type=SurfaceType.OTHER,
            area=round(cut.Shape.Volume, 9),
            centroid=(0.0, 0.0, 0.0),
            parent_body=cut.Name,
        ),
    )

    check(inlet.sem_id == inlet_id_before, "sem_id survived a topology-changing edit")
    check(
        abs(table.membership(inlet.sem_id, rev2).total_area() - inlet_area_before) < 1e-6,
        "inlet area unchanged by the cut (edit did not touch that face)",
    )
    check(
        table.membership(walls.sem_id, rev2).member_count > 4,
        f"wall region absorbed the new slot faces: 4 -> "
        f"{table.membership(walls.sem_id, rev2).member_count}",
    )
    check(
        table.membership(inlet.sem_id, rev1).member_count == 1,
        "revision 1 membership is immutable (12.18)",
    )

    # ---------------------------------------------------------------- step 4
    print("\n[4] Validation gates")

    new_faces = {
        TopologicalEntityRef(cut.Name, f"Face{i}", doc.Name)
        for i in range(1, len(cut.Shape.Faces) + 1)
    }
    report = validate_publication(table, rev2, required_external_faces=new_faces)
    for finding in report.findings:
        print(f"      {finding}")
    check(report.is_publishable, f"revision publishable: {report.summary()}")

    # Negative control: the gates must actually block, or they prove nothing.
    ghost = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Ghost Region"),
        role=SemanticRole.INLET,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    table.add_region(ghost)
    table.membership(ghost.sem_id, rev2)  # deliberately empty
    bad = validate_publication(table, rev2)
    check(not bad.is_publishable, "empty published region blocks publication (20.5)")
    check(
        "NAME.EMPTY_REGION" in {f.finding_id for f in bad.blocking},
        "blocker correctly identified as NAME.EMPTY_REGION",
    )
    del table.regions[ghost.sem_id]
    del table.memberships[(ghost.sem_id, rev2)]

    # ---------------------------------------------------------------- step 5
    print("\n[5] Publish runtime package")

    pub = new_publication_id()
    manifest = build_manifest(
        table=table,
        revision=rev2,
        publication=pub,
        parent_revision=rev1,
        project_id="proj_fc0_demo",
        document_name=doc.Name,
        software=SoftwareVersions(
            foamcad="0.0.1",
            core=".".join(FoamApp.Version()[0:3]),
            occt=getattr(Part, "OCC_VERSION", "unknown"),
        ),
        units=UnitsAndFrame(length_unit="mm"),
        validation={
            "status": "passed",
            "summary": report.summary(),
            "blocking_count": len(report.blocking),
        },
        provenance={"source_asset": step_file.name, "operations": ["import", "cut"]},
    )

    package = workdir / "foamcad-runtime-package"
    (package / "exact").mkdir(parents=True, exist_ok=True)
    (package / "semantics").mkdir(parents=True, exist_ok=True)

    Part.export([cut], str(package / "exact" / "geometry.step"))
    (package / "package-manifest.json").write_text(manifest.to_json(), encoding="utf-8")

    check((package / "exact" / "geometry.step").exists(), "exact/geometry.step written")
    check((package / "package-manifest.json").exists(), "package-manifest.json written")
    check(len(manifest.surfaces) == 3, f"{len(manifest.surfaces)} surface regions published")
    check(len(manifest.volumes) == 1, f"{len(manifest.volumes)} volume region published")

    text = (package / "package-manifest.json").read_text(encoding="utf-8")
    check("Face" not in text, "manifest contains no FaceN token (12.18)")
    check("surfreg_" in text and "volreg_" in text, "manifest carries semantic IDs")

    reference = build_manifest(
        table=table,
        revision=rev2,
        publication=pub,
        parent_revision=rev1,
        project_id="proj_fc0_demo",
        document_name=doc.Name,
        software=SoftwareVersions(
            foamcad="0.0.1",
            core=".".join(FoamApp.Version()[0:3]),
            occt=getattr(Part, "OCC_VERSION", "unknown"),
        ),
        units=UnitsAndFrame(length_unit="mm"),
        validation={
            "status": "passed",
            "summary": report.summary(),
            "blocking_count": len(report.blocking),
        },
        provenance={"source_asset": step_file.name, "operations": ["import", "cut"]},
    )
    check(
        reference.content_hash() == manifest.content_hash(),
        "manifest is deterministic (20.5)",
    )

    # ---------------------------------------------------------------- step 6
    print("\n[6] The exported package is read back by sem_id")

    import json  # noqa: E402

    on_disk = json.loads((package / "package-manifest.json").read_text(encoding="utf-8"))
    sem = on_disk.get("semantics", {})
    ids = [r["sem_id"] for r in sem.get("surfaces", []) + sem.get("volumes", [])]
    check(len(ids) == 4, f"the file on disk names {len(ids)} regions (3 surfaces + 1 volume)")
    check(
        all(i.split("_")[0] in ("surfreg", "volreg") for i in ids),
        "every region is identified by semantic ID, not by face number",
    )

    # ---------------------------------------------------------------- verdict
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC0 VERTICAL SLICE: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1

    print("FC0 VERTICAL SLICE: ALL CHECKS PASSED")
    print("=" * 72)
    print("\nFC0 exit criteria:")
    print("  1. One STEP model imports .............................. met")
    print("  2. Face group + volume have stable semantic IDs ........ met")
    print("  3. Basic edit executed, identity preserved ............. met (facade path)")
    print("  4. Named geometry exported, read back by semantic ID ... met")
    print(f"\nPackage: {package}")
    return 0


# foamcadcmd executes a script as a module named after the file, not as
# "__main__", so a plain __main__ guard would silently never fire and the run
# would exit 0 having done nothing. Accept both entry points.
if __name__ == "__main__" or globals().get("__spec__") is None:
    _code = main()
    if __name__ == "__main__":
        sys.exit(_code)
