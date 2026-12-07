# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native STEP/BOM smoke check on a nested assembly with repeated links."""
import json
import sys
import tempfile
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.assembly_export import export_assembly


def main():
    failures = []

    def check(ok, label):
        print("  [%s] %s" % ("PASS" if ok else "FAIL", label))
        if not ok:
            failures.append(label)

    doc = FoamApp.newDocument("AssemblyExportNative")
    try:
        root = doc.addObject("Assembly::AssemblyObject", "RootAssembly")
        root.Label = "Pump"
        part = doc.addObject("Part::Feature", "BoltDefinition")
        part.Label = "Bolt"
        part.Shape = Part.makeBox(2, 2, 4)
        first = root.newObject("App::Link", "BoltA")
        first.LinkedObject = part
        first.Placement.Base = FoamApp.Vector(4, 0, 0)
        nested = root.newObject("Assembly::AssemblyObject", "Nested")
        nested.Placement = FoamApp.Placement(
            FoamApp.Vector(10, 0, 0),
            FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 90))
        second = nested.newObject("App::Link", "BoltB")
        second.LinkedObject = part
        second.Placement.Base = FoamApp.Vector(3, 0, 0)
        doc.recompute()
        with tempfile.TemporaryDirectory(prefix="foamcad-assembly-export-") as directory:
            output = export_assembly(root, Path(directory) / "pump.step")
            manifest = json.loads(Path(output["manifest"]).read_text(encoding="utf-8"))
            check(output["occurrence_count"] == 2 and manifest["bom"][0]["quantity"] == 2,
                  "BOM counts both occurrences of the same source")
            positions = [row["world_placement"]["position_mm"] for row in
                         manifest["nodes"] if row["leaf_part"]]
            check(any(abs(p[0] - 10) < 1e-6 and abs(p[1] - 3) < 1e-6
                      for p in positions), "nested rotated world pose recorded")
            nested_output = export_assembly(nested, Path(directory) / "nested.step")
            nested_manifest = json.loads(Path(nested_output["manifest"]).read_text())
            nested_position = next(row["world_placement"]["position_mm"]
                                   for row in nested_manifest["nodes"] if row["leaf_part"])
            check(nested_output["occurrence_count"] == 1
                  and abs(nested_position[0] - 10) < 1e-6
                  and abs(nested_position[1] - 3) < 1e-6,
                  "nested-only scope preserves world pose and excludes siblings")
            check(Path(output["step"]).stat().st_size > 0, "native STEP is nonempty")
            # BUG-099: links filed in a folder (App::DocumentObjectGroup has no Placement) rolled the export back
            # with "object has no attribute 'Placement'"; the folder is walked through, not treated as a level.
            folder = root.newObject("App::DocumentObjectGroup", "Fasteners")
            third = doc.addObject("App::Link", "BoltC")
            third.LinkedObject = part
            third.Placement.Base = FoamApp.Vector(0, 7, 0)
            folder.addObject(third)
            doc.recompute()
            try:
                filed = export_assembly(root, Path(directory) / "filed.step")
                filed_manifest = json.loads(Path(filed["manifest"]).read_text(encoding="utf-8"))
                filed_positions = [row["world_placement"]["position_mm"] for row in filed_manifest["nodes"]
                                   if row["leaf_part"]]
                check(filed["occurrence_count"] == 3 and any(abs(p[1] - 7) < 1e-6 and abs(p[0]) < 1e-6
                                                             for p in filed_positions),
                      "BUG-099: a link filed in a folder exports as an occurrence at its own pose (3 occurrences)")
            except Exception as exc:  # noqa: BLE001 - the failure mode is an exception
                check(False, "BUG-099: a link filed in a folder exports (%r)" % (exc,))
            doc.removeObject(folder.Name)
            doc.removeObject(third.Name)
            doc.recompute()
            # STEP importer structure varies by reader; the native manifest is
            # exact occurrence evidence. Geometry round trip is still checked.
            import Import
            probe = FoamApp.newDocument("AssemblyExportRoundTrip")
            try:
                Import.insert(output["step"], probe.Name)
                probe.recompute()
                shapes = [obj.Shape for obj in probe.Objects if hasattr(obj, "Shape")
                          and not obj.Shape.isNull()]
                check(len(shapes) >= 2, "STEP imports both part occurrences")
                imported_root = next((obj for obj in probe.Objects if obj.TypeId == "App::Part"
                                      and obj.Label == "Pump"), None)
                imported_nested = next((obj for obj in probe.Objects if obj.TypeId == "App::Part"
                                        and obj.Label == "Nested"), None)
                check(imported_root is not None and imported_nested in imported_root.Group
                      and any(child.TypeId == "Part::Feature" for child in imported_nested.Group),
                      "STEP importer retains nested product structure")
                positions = [obj.getGlobalPlacement().Base for obj in probe.Objects
                             if obj.TypeId == "Part::Feature" and hasattr(obj, "Shape")]
                check(any(abs(p.x - 4) < 1e-6 and abs(p.y) < 1e-6 for p in positions)
                      and any(abs(p.x - 10) < 1e-6 and abs(p.y - 3) < 1e-6
                              for p in positions),
                      "STEP importer retains both occurrence world placements")
            finally:
                FoamApp.closeDocument(probe.Name)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("ASSEMBLY EXPORT: %d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
