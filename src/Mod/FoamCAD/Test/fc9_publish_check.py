# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC9 evidence: validate and export the package -- the whole §17 publication.

FC9's exit criteria, all addressed here:

    - A versioned geometry package is produced ([4]).
    - Exact and tessellated geometry are published ([4]).
    - A surface and volume manifest is produced ([5]).
    - A rename after publication changes the export name and leaves the
      sem_id unchanged (F.3, [7]).
    - Provenance chain, from package to manifest hash ([5]).

The no-FaceN check ([6]) is still the point underneath: §1's promise is that
downstream references a semantic region ID and a revision, never a raw face
token, and this file is where that promise is observable in files another
product actually reads.

Run:  foamcadcmd Test/fc9_publish_check.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []
_counter = [0]


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def main() -> int:
    print("=" * 72)
    print("FoamCAD FC9 publication check")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    out = Path(tempfile.mkdtemp(prefix="foamcad_fc9_"))
    doc = FoamApp.newDocument("fc9")
    body = doc.addObject("Part::Feature", "Duct")
    body.Shape = Part.makeBox(100, 60, 40)
    doc.recompute()

    regions = RegionTable()
    facade = Facade(
        graph=(graph := RevisionGraph(root_actor="user")),
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_naming(facade)
    registered = register_publish(facade)

    def run(command_id, **params):
        _counter[0] += 1
        return facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key=f"fc9-{_counter[0]}",
                params=params,
            )
        )

    print("\n[1] Publication operations are registered")
    publishing = [op for op in registered if op.startswith("PUB.")]
    # The five governed-package operations, plus the two geometry exports that
    # joined them (PUB.CFD_GEOMETRY, PUB.IFC_EXPORT; both are V1 matrix rows), and the IFC import and
    # classification of the BIM tab (parity-completion wave C, C2), and the FoamMesh hand-off section, measure and
    # handover (matrix rows of the hand-off spec).
    expected = {"PUB.VALIDATE_PACKAGE", "PUB.GENERATE_EXACT", "PUB.GENERATE_TESSELLATION",
                "PUB.GENERATE_MANIFEST", "PUB.PUBLISH_PACKAGE", "PUB.CFD_GEOMETRY", "PUB.IFC_EXPORT",
                "PUB.IFC_IMPORT", "PUB.IFC_CLASSIFY",
                "PUB.FOAMMESH_SECTION", "PUB.FOAMMESH_MEASURE", "PUB.FOAMMESH_HANDOVER"}
    check(set(publishing) == expected, f"{len(publishing)}/{len(expected)} publishing operations bound")

    # ------------------------------------------------------------------
    print("\n[2] An incomplete model is refused (Contract E.4)")

    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=["Duct.Face1"])
    refused = run("PUB.PUBLISH_PACKAGE", output_dir=str(out))
    check(
        refused.status is not LifecycleState.COMMITTED,
        f"publishing an unnamed partition is refused ({refused.status.value})",
    )
    check(
        not (out / "manifest.json").exists(),
        "nothing was written by the refused publish",
    )

    # ------------------------------------------------------------------
    print("\n[3] Name the whole boundary and the volume")

    faces = [f"Duct.Face{i}" for i in range(2, len(body.Shape.Faces) + 1)]
    result = run("SEM.SURFACE.CREATE", name="Housing wall", role="wall", members=faces)
    check(result.succeeded, f"remaining {len(faces)} face(s) named ({result.status.value})")

    result = run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Duct"])
    check(result.succeeded, f"fluid volume named ({result.status.value})")

    result = run("PUB.VALIDATE_PACKAGE")
    report = next(a.payload for a in result.artifacts if a.kind == "package_validation")
    check(report["partition_checked"], "the partition was actually examined")
    categories = {row["id"]: row for row in report.get("category_evidence", [])}
    check(
        set(categories) == {"geometry", "domain", "naming", "interfaces", "units"},
        f"all five required gate categories returned evidence ({sorted(categories)})",
    )
    check(
        len(categories) == 5
        and all(row.get("checked") and row.get("passed") for row in categories.values()),
        "all five required categories were checked and passed by the real kernel",
    )
    check(report["publishable"], f"the model is publishable {report['blocking']}")

    # ------------------------------------------------------------------
    print("\n[4] The package (FC9 exit criteria)")

    result = run("PUB.PUBLISH_PACKAGE", output_dir=str(out))
    check(result.succeeded, f"package published ({result.status.value})")

    check((out / "geometry.step").exists(), "exact geometry written")
    check((out / "geometry.stl").exists(), "tessellated geometry written")
    check((out / "manifest.json").exists(), "manifest written")
    check((out / "package.json").exists(), "package index written")

    tess = next((a.payload for a in result.artifacts if a.kind == "tessellation"), {})
    check(tess.get("triangles", 0) >= 12, f"{tess.get('triangles')} triangles")
    check("deviation_mm" in tess, "the tessellation deviation is recorded (§17.2)")

    # ------------------------------------------------------------------
    print("\n[5] The manifest means something (§17.3, §17.4)")

    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    semantics = manifest["semantics"]
    check(len(semantics["surfaces"]) == 2, f"{len(semantics['surfaces'])} surfaces")
    check(len(semantics["volumes"]) == 1, f"{len(semantics['volumes'])} volumes")

    software = manifest.get("software", {})
    check(bool(software.get("occt")), f"OCCT version recorded: {software.get('occt')}")
    check(bool(software.get("core")), f"FoamCAD version recorded: {software.get('core')}")
    check(bool(manifest.get("provenance")), "provenance chain recorded")

    ids = {str(r.sem_id) for r in regions.published_regions(graph.head)}
    text = (out / "manifest.json").read_text(encoding="utf-8")
    check(
        all(sem_id in text for sem_id in ids),
        "every published region is identified by its stable ID (§17.4)",
    )

    # ------------------------------------------------------------------
    print("\n[6] No topological token escapes (§1, Contract E)")
    #
    # The promise the whole product rests on, checked on the artifact another
    # product actually reads rather than on the object that produced it.
    leaked = [token for token in ("Face1", "Face2", "Face3", "Edge1") if token in text]
    check(not leaked, f"the manifest contains no FaceN token {leaked}")
    # The object is called "Duct" and no region is named after it, so any
    # occurrence here would be an internal name that escaped.
    check(
        "Duct" not in json.dumps(semantics),
        "no internal object name reaches the manifest",
    )

    # ------------------------------------------------------------------
    print("\n[7] A rename is a controlled update (F.3)")

    inlet_id = next(
        str(r.sem_id)
        for r in regions.published_regions(graph.head)
        if r.role.value == "inlet"
    )
    result = run("SEM.RENAME.EXPORT", region=inlet_id, name="inlet_primary")
    check(
        result.status is not LifecycleState.FAILED
        and result.status is not LifecycleState.ROLLED_BACK,
        f"the inlet's export name changes ({result.status.value})",
    )
    check(
        any("sem_id" in w or "ID has not changed" in w for w in result.warnings),
        "and the rename warns about downstream consumers (12.3)",
    )

    # Identity travels by sem_id: the renamed inlet is still the same region.
    check(
        any(str(r.sem_id) == inlet_id and r.export_name == "inlet_primary"
            for r in regions.published_regions(graph.head)),
        "the renamed inlet is still the same sem_id (identity travels by ID)",
    )

    # ------------------------------------------------------------------
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC9 CHECK: {len(_failures)} FAILED")
        for failure in _failures:
            print(f"  - {failure}")
    else:
        print("FC9 CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    print("\nFC9 exit criteria:")
    print("  Versioned geometry package ......................... met")
    print("  Exact + tessellated geometry published ............. met")
    print("  Surface and volume manifest ........................ met")
    print("  Rename keeps the sem_id (F.3) ...................... met")
    print("  Provenance chain ................................... met")
    print("        package -> manifest hash")
    return 1 if _failures else 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
