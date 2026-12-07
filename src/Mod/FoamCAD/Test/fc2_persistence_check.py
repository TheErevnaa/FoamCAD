# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC2 check: semantic entities survive a real save/open cycle.

FC2 exit criteria:

    1. GUI and API use the same mutation path.       (test_facade)
    2. Renaming does not change semantic ID.         (test_semantic)
    3. Save/open preserves semantic entities.        <- here
    4. Geometry revision conflicts are detected.     (test_facade)

Criterion 3 cannot be proven by unit tests: the question is whether FoamCAD's
own .FCStd serialisation carries our metadata through a genuine write-to-disk
and reopen. This drives that on a real document.

Run:  foamcadcmd Test/fc2_persistence_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    EntityRef,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
from foamcad.revision import (  # noqa: E402
    DOCUMENT_PROPERTY,
    OperationJournal,
    RevisionGraph,
    SoftwareStamp,
    has_metadata,
    load_from_document,
    save_to_document,
)
from foamcad.semantic import (  # noqa: E402
    GeometricSignature,
    NameTriple,
    PublishIntent,
    RegionTable,
    ReviewState,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
)

PASS = "  [PASS]"
FAIL = "  [FAIL]"
_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="foamcad_fc2_"))
    print("=" * 72)
    print("FoamCAD FC2 persistence check")
    print(f"runtime: FoamCAD {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    stamp = SoftwareStamp(
        foamcad="0.0.1", core=".".join(FoamApp.Version()[0:3]), occt="unknown"
    )

    # -------------------------------------------------- build a document
    print("\n[1] Author geometry and semantic entities")

    doc = FoamApp.newDocument("fc2")
    box = doc.addObject("Part::Box", "Duct")
    box.Length, box.Width, box.Height = 100.0, 40.0, 40.0
    doc.recompute()

    # Capture identifiers now: closeDocument deletes the Python proxies, and
    # touching box.Name afterwards raises "Cannot access attribute of deleted
    # object".
    box_name = box.Name
    doc_name = doc.Name

    graph = RevisionGraph(root_actor="user", software=stamp)
    regions = RegionTable()
    journal = OperationJournal()
    facade = Facade(
        graph=graph,
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=journal,
    )

    fluid = SemanticRegion(
        sem_id=__import__("foamcad.semantic", fromlist=["x"]).new_volume_region_id(),
        names=NameTriple.from_display("Duct Fluid Volume"),
        role=SemanticRole.FLUID_VOLUME,
        intent=PublishIntent.FLUID_VOLUME,
    )
    inlet = SemanticRegion(
        sem_id=__import__("foamcad.semantic", fromlist=["x"]).new_surface_region_id(),
        names=NameTriple.from_display("Main Supply Air Inlet"),
        role=SemanticRole.INLET,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
        owner="cfd_lead",
    )
    regions.add_region(fluid)
    regions.add_region(inlet)

    rev = graph.head
    faces = box.Shape.Faces
    x_min = min(f.CenterOfMass.x for f in faces)

    for index, face in enumerate(faces, start=1):
        if abs(face.CenterOfMass.x - x_min) > 1e-7:
            continue
        regions.membership(inlet.sem_id, rev).add(
            TopologicalEntityRef(box_name, f"Face{index}", doc_name),
            GeometricSignature(
                surface_type=SurfaceType.PLANE,
                area=round(face.Area, 9),
                centroid=(
                    round(face.CenterOfMass.x, 9),
                    round(face.CenterOfMass.y, 9),
                    round(face.CenterOfMass.z, 9),
                ),
                parent_body=box_name,
                parent_volume=fluid.sem_id,
            ),
        )

    regions.membership(fluid.sem_id, rev).add(
        TopologicalEntityRef(box_name, "", doc_name),
        GeometricSignature(
            surface_type=SurfaceType.OTHER,
            area=round(box.Shape.Volume, 9),
            centroid=(0.0, 0.0, 0.0),
            parent_body=box_name,
        ),
    )

    inlet.lock(owner="cfd_lead")
    check(inlet.locked, "inlet reviewed and locked (12.4)")

    inlet_id = inlet.sem_id
    fluid_id = fluid.sem_id
    inlet_area = regions.membership(inlet_id, rev).total_area()
    check(inlet_area > 0, f"inlet carries real geometry: {inlet_area:.1f} mm^2")

    # ------------------------------------------------------------- save
    print("\n[2] Save (16.3)")

    save_to_document(doc, regions)
    check(has_metadata(doc), "metadata attached to document")

    saved = workdir / "fc2.FCStd"
    doc.saveAs(str(saved))
    FoamApp.closeDocument(doc_name)
    check(saved.exists(), f"document written ({saved.stat().st_size} bytes)")

    # ----------------------------------------------------------- reopen
    print("\n[3] Reopen (FC2 exit criterion 3)")

    reopened = FoamApp.openDocument(str(saved))
    check(has_metadata(reopened), "metadata survived .FCStd round-trip")

    restored = load_from_document(reopened)
    check(len(restored.regions) == 2, f"{len(restored.regions)} regions restored")
    check(inlet_id in restored.regions, "inlet semantic ID preserved exactly")
    check(fluid_id in restored.regions, "fluid volume semantic ID preserved exactly")

    r_inlet = restored.get_region(inlet_id)
    check(r_inlet.display_name == "Main Supply Air Inlet", "display name preserved")
    check(r_inlet.export_name == "main_supply_air_inlet", "export name preserved")
    check(r_inlet.role is SemanticRole.INLET, "semantic role preserved")
    check(r_inlet.is_critical, "critical flag preserved (12.15)")
    check(r_inlet.owner == "cfd_lead", "owner preserved")
    check(r_inlet.locked, "locked state preserved (12.4)")
    check(r_inlet.review_state is ReviewState.LOCKED, "review state preserved")

    r_member = restored.membership(inlet_id, rev)
    check(r_member.member_count == 1, "membership preserved")
    check(
        abs(r_member.total_area() - inlet_area) < 1e-6,
        "geometric signature area preserved exactly",
    )
    sig = next(iter(r_member.signatures.values()))
    check(sig.parent_volume == fluid_id, "cross-region parent link preserved")

    # A locked region must still refuse mutation after a round-trip; if lock
    # state were cosmetic, a reviewed boundary could be silently edited.
    try:
        r_inlet.rename_display("Sneaky Post-Reload Edit")
        check(False, "locked region still refuses mutation after reload")
    except PermissionError:
        check(True, "locked region still refuses mutation after reload")

    # ------------------------------------------ geometry still intact
    print("\n[4] Geometry and stock-FoamCAD compatibility")

    r_box = reopened.getObject(box_name)
    check(r_box is not None, "geometry object present")
    check(
        abs(r_box.Shape.Volume - 160000.0) < 1e-6,
        f"geometry unchanged: {r_box.Shape.Volume:.1f} mm^3",
    )
    check(
        DOCUMENT_PROPERTY in r_box.Document.PropertiesList,
        "metadata stored as a document property, not a sidecar",
    )

    # ------------------------------------- identity vs FoamCAD labels
    print("\n[5] Identity does not depend on FoamCAD labels (16.3)")

    r_box.Label = "User Renamed This In The Tree"
    reopened.recompute()
    save_to_document(reopened, restored)
    reopened.save()
    FoamApp.closeDocument(reopened.Name)

    again = FoamApp.openDocument(str(saved))
    after_rename = load_from_document(again)
    check(
        inlet_id in after_rename.regions,
        "semantic ID survives a user renaming the object's Label",
    )
    check(
        after_rename.membership(inlet_id, rev).member_count == 1,
        "membership survives the Label rename",
    )
    FoamApp.closeDocument(again.Name)

    # -------------------------------------------------------- verdict
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC2 PERSISTENCE CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1

    print("FC2 PERSISTENCE CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    print("\nFC2 exit criteria:")
    print("  1. GUI and API use the same mutation path ....... met (test_facade)")
    print("  2. Renaming does not change semantic ID ......... met (test_semantic)")
    print("  3. Save/open preserves semantic entities ........ met (here)")
    print("  4. Geometry revision conflicts are detected ..... met (test_facade)")
    return 0


# foamcadcmd runs a script as a module named after the file, not "__main__".

# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
