# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly export identity, placement, and sidecar contracts."""
import json
import math
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.assembly_export import assembly_manifest, export_assembly


class Placement:
    def __init__(self, x=0, y=0, angle=0):
        self.Base = types.SimpleNamespace(x=x, y=y, z=0)
        self.angle = angle
        rad = math.radians(angle / 2)
        self.Rotation = types.SimpleNamespace(Q=(0, 0, math.sin(rad), math.cos(rad)))

    def __mul__(self, other):
        rad = math.radians(self.angle)
        x = self.Base.x + math.cos(rad) * other.Base.x - math.sin(rad) * other.Base.y
        y = self.Base.y + math.sin(rad) * other.Base.x + math.cos(rad) * other.Base.y
        return Placement(x, y, self.angle + other.angle)


class Object:
    def __init__(self, document, name, type_id, placement=None, source=None):
        self.Document = document
        self.Name = name
        self.Label = "Same label"
        self.TypeId = type_id
        self.Placement = placement or Placement()
        self.Group = []
        self.LinkedObject = source
        if type_id == "Part::Feature":
            self.Shape = object()

    def isDerivedFrom(self, type_id):
        return self.TypeId == type_id

    def hasExtension(self, _name):
        return False

    def getGlobalPlacement(self):
        return self.Placement


class TestAssemblyExport(unittest.TestCase):
    def fixture(self):
        document = types.SimpleNamespace(Name="Design")
        root = Object(document, "Root", "Assembly::AssemblyObject", Placement(10, 0))
        part = Object(document, "Bolt", "Part::Feature")
        nested = Object(document, "Nested", "Assembly::AssemblyObject", Placement(0, 5, 90))
        root.Group = [Object(document, "BoltLink1", "App::Link", Placement(1, 0), part), nested]
        nested.Group = [Object(document, "BoltLink2", "App::Link", Placement(2, 0), part)]
        return root, part

    def test_repeated_definition_and_rotated_parent_are_distinct_occurrences(self):
        root, _part = self.fixture()
        manifest = assembly_manifest(root)
        self.assertEqual(manifest["occurrence_count"], 2)
        self.assertEqual(manifest["bom"][0]["quantity"], 2)
        rows = [row for row in manifest["nodes"] if row["leaf_part"]]
        self.assertEqual(len({row["path"] for row in rows}), 2)
        self.assertEqual(rows[0]["world_placement"]["position_mm"][:2], [11.0, 0.0])
        second = rows[1]["world_placement"]["position_mm"]
        self.assertAlmostEqual(second[0], 10.0)
        self.assertAlmostEqual(second[1], 7.0)

    def test_a_worker_copy_names_the_users_document(self):  # M7 D-B054-2
        from foamcad.replica.header import standing_in
        root, _part = self.fixture()
        with standing_in(root.Document, "assembly_two_blocks", "assembly-two-blocks"):
            manifest = assembly_manifest(root)
        self.assertEqual(manifest["scope"]["document"], "assembly_two_blocks")
        self.assertEqual({row["source_document"] for row in manifest["bom"]}, {"assembly_two_blocks"})
        self.assertEqual({row["identity"]["document"] for row in manifest["nodes"]}, {"assembly_two_blocks"})
        self.assertEqual(assembly_manifest(root)["scope"]["document"], "Design")

    def test_one_native_step_export_and_bom_sidecars(self):
        root, _part = self.fixture()
        calls = []

        def writer(objects, path):
            calls.append(objects)
            Path(path).write_bytes(b"ISO-10303-21;\nEND-ISO-10303-21;")

        with tempfile.TemporaryDirectory() as directory:
            step = Path(directory) / "assembly.step"
            result = export_assembly(root, step, writer=writer)
            self.assertEqual(calls, [[root]])
            self.assertEqual(result["occurrence_count"], 2)
            self.assertEqual(json.loads(Path(result["manifest"]).read_text())[
                "occurrence_count"], 2)
            self.assertIn("quantity", Path(result["bom"]).read_text())
            with self.assertRaises(FileExistsError):
                export_assembly(root, step, writer=writer)

    def test_unresolved_source_refuses_before_writing(self):
        root, _part = self.fixture()
        root.Group[0].LinkedObject = None
        with self.assertRaisesRegex(ValueError, "Unresolved occurrence"):
            assembly_manifest(root)

    def test_failed_overwrite_keeps_previous_export(self):
        root, _part = self.fixture()
        with tempfile.TemporaryDirectory() as directory:
            step = Path(directory) / "assembly.step"
            manifest = step.with_suffix(".assembly.json")
            bom = step.with_suffix(".bom.csv")
            for path in (step, manifest, bom):
                path.write_text("previous")

            def failed_writer(_objects, path):
                Path(path).write_text("incomplete")
                raise RuntimeError("STEP writer failed")

            with self.assertRaisesRegex(RuntimeError, "STEP writer failed"):
                export_assembly(root, step, overwrite=True, writer=failed_writer)
            self.assertEqual([path.read_text() for path in (step, manifest, bom)],
                             ["previous"] * 3)

    def test_folders_are_transparent_and_count_each_link_once(self):
        """BUG-099: a folder has a Shape but no Placement; a filed link is also a direct member."""
        root, part = self.fixture()
        folder = types.SimpleNamespace(Name="Group", TypeId="App::DocumentObjectGroup", Shape=object(),
                                       Group=[root.Group[0]])
        only_filed = Object(root.Document, "BoltLink3", "App::Link", Placement(3, 0), part)
        folder.Group.append(only_filed)
        root.Group.append(folder)
        manifest = assembly_manifest(root)
        self.assertEqual(manifest["occurrence_count"], 3)
        self.assertEqual(sorted(row["path"] for row in manifest["nodes"] if row["leaf_part"]),
                         ["Root/BoltLink1", "Root/BoltLink3", "Root/Nested/BoltLink2"])

    def test_bom_rows_carry_part_metadata(self):
        """BUG-048: the BOM reports what CAD.PART.METADATA.SET stored on the part."""
        root, part = self.fixture()
        part.FoamCADPartNumber = "QC-BOLT-001"
        part.FoamCADFidelity = "SUPPLIER_VERIFIED"
        row = assembly_manifest(root)["bom"][0]
        self.assertEqual((row["part_number"], row["fidelity"], row["material"], row["quantity"]),
                         ("QC-BOLT-001", "SUPPLIER_VERIFIED", "", 2))
        with tempfile.TemporaryDirectory() as directory:
            result = export_assembly(root, Path(directory) / "a.step",
                                     writer=lambda _o, path: Path(path).write_text("ISO"))
            header = Path(result["bom"]).read_text().splitlines()[0]
        self.assertTrue(header.startswith("source_document,source_object,source_label,quantity,"
                                          "part_number,revision,description,material,fidelity"))

    def test_lightweight_occurrence_keeps_its_part_row(self):  # PLAN-024 BUG-2798
        objects = {}
        document = types.SimpleNamespace(Name="Design", getObject=lambda name: objects.get(name))
        root = Object(document, "Root", "Assembly::AssemblyObject")
        part = Object(document, "PartA", "Part::Feature")
        part.Label, part.FoamCADPartNumber = "PartA", "P-001"
        proxy = Object(document, "PartA_LW", "Part::Feature")
        proxy.Label = "PartA (lightweight box)"
        proxy.FoamCADLightweightProxy = '{"source": "PartA", "bbox": []}'
        objects.update({o.Name: o for o in (root, part, proxy)})
        link = Object(document, "LA", "App::Link", Placement(), proxy)
        link.FoamCADExactSource = "PartA"
        root.Group = [link]
        row = assembly_manifest(root)["bom"][0]
        self.assertEqual((row["source_label"], row["part_number"]), ("PartA", "P-001"))


if __name__ == "__main__":
    unittest.main()
