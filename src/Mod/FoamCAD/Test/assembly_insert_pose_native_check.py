"""Headless native check: guided local XYZ matches committed nested link pose."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from Gui.assembly_guidance import GuideOverlay, connector_origin, insert_world_placement  # noqa: E402


def main():
    doc = FoamApp.newDocument("AssemblyInsertPose")
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        source = doc.addObject("Part::Box", "Source")
        source.Length, source.Width, source.Height = 11, 7, 3
        source.Placement = FoamApp.Placement(
            FoamApp.Vector(4, 1, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 23))
        doc.recompute()
        counter = [0]

        def run(operation, **params):
            counter[0] += 1
            result = facade.execute(Command(
                command_id=operation, actor=Actor.USER, source=Source.API,
                expected_revision=graph.head,
                idempotency_key=f"insert-pose-{counter[0]}", params=params))
            assert result.succeeded, f"{operation}: {result.status.value}: {result.message}"
            return result

        root = run("CAD.ASSEMBLY.CREATE", name="Root").created[0].identifier
        nested = run("CAD.ASSEMBLY.CREATE", parent=root, name="Nested").created[0].identifier
        nested_obj = doc.getObject(nested)
        nested_obj.Placement = FoamApp.Placement(
            FoamApp.Vector(17, 4, 2), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 67))
        xyz = (20.0, -5.0, 3.0)
        result = run("CAD.ASSEMBLY.INSERT", assembly=nested, source="Source",
                     source_document=doc.Name,
                     position=[Quantity(value, "mm") for value in xyz])
        link = doc.getObject(result.created[0].identifier)
        expected_local = FoamApp.Placement(FoamApp.Vector(*xyz), source.Placement.Rotation)
        expected_world = insert_world_placement(nested_obj, source, xyz)
        assert (expected_world.Base - (nested_obj.Placement * expected_local).Base).Length < 1e-7
        actual_world = nested_obj.Placement * link.Placement
        assert (link.Placement.Base - expected_local.Base).Length < 1e-7
        assert (actual_world.Base - expected_world.Base).Length < 1e-7
        basis = FoamApp.Vector(1, 0, 0)
        assert (actual_world.Rotation.multVec(basis)
                - expected_world.Rotation.multVec(basis)).Length < 1e-7
        artifact = next(a.payload for a in result.artifacts
                        if a.kind == "assembly_operation" and a.payload["operation"] == "insert")
        assert artifact["local_position"] == list(xyz)
        assert all(abs(a - b) < 1e-7 for a, b in zip(artifact["world_position"], expected_world.Base))
        print("[PASS] guided local XYZ and rotation equal committed native link pose under rotated parent")
        # Build transient Coin nodes with a headless scene graph stand-in. No
        # FoamCAD GUI is launched and the document receives no preview object.
        import FoamGui
        from pivy import coin
        scene = coin.SoSeparator()
        view = types.SimpleNamespace(getSceneGraph=lambda: scene)
        gui_doc = types.SimpleNamespace(activeView=lambda: view)
        before = len(doc.Objects)
        with patch.object(FoamGui, "getDocument", return_value=gui_doc, create=True):
            overlay = GuideOverlay()
            poses = overlay.show_insert(nested_obj, [source], xyz)
            assert len(poses) == 1 and scene.getNumChildren() == 1
            assert (poses[0].Base - actual_world.Base).Length < 1e-7
            overlay.clear()
            assert scene.getNumChildren() == 0
            label = overlay.show_joint(nested_obj, joint_type="Fixed",
                                       reference1=link.Name, reference2=link.Name,
                                       distance="2 mm", distance2="1 mm", angle="15 deg")
            assert "diagnostic code" in label and "report is unavailable" in label
            assert scene.getNumChildren() == 1
            overlay.clear()
            assert scene.getNumChildren() == 0
            try:
                overlay.show_joint(nested_obj, joint_type="Fixed",
                                   reference1=link.Name, reference2=link.Name,
                                   distance="2", distance2="", angle="")
            except ValueError as exc:
                assert "explicit unit" in str(exc)
            else:
                raise AssertionError("unitless joint offset was accepted")
            assert scene.getNumChildren() == 0
        origin, rotation, native = connector_origin(doc, link.Name + ".Face1")
        assert native, "a valid Face1 should use the native connector placement utility"
        import UtilsAssembly
        ref = [link, ["Face1", "Face1"]]
        expected_frame = UtilsAssembly.getJcsGlobalPlc(UtilsAssembly.findPlacement(ref), ref)
        assert (origin - expected_frame.Base).Length < 1e-7
        assert (rotation.multVec(FoamApp.Vector(0, 0, 1))
                - expected_frame.Rotation.multVec(FoamApp.Vector(0, 0, 1))).Length < 1e-7
        assert len(doc.Objects) == before
        print("[PASS] transient Coin ghost, native subface frame and invalid-offset refusal")
        return 0
    finally:
        FoamApp.closeDocument(doc.Name)


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
