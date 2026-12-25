"""Native headless checks for joint impact repair and one-step undo."""

from __future__ import annotations

import sys
import json
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:] = [path for path in sys.path if path != str(HERE)]
sys.path.insert(0, str(HERE))
for _name in tuple(sys.modules):
    if _name == "foamcad" or _name.startswith("foamcad."):
        sys.modules.pop(_name, None)

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.cad import assembly_joint_repair as repair_model  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


def main():
    doc = FoamApp.newDocument("JointRepairNative")
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        count = [0]

        def run(operation, *, succeeds=True, **params):
            count[0] += 1
            result = facade.execute(Command(
                command_id=operation, actor=Actor.USER, source=Source.API,
                expected_revision=graph.head,
                idempotency_key=f"joint-repair-{count[0]}", params=params))
            assert result.succeeded == succeeds, (
                f"{operation}: {result.status.value}: {result.message}")
            return result

        first = doc.addObject("Part::Box", "First")
        second = doc.addObject("Part::Box", "Second")
        second.Placement.Base = FoamApp.Vector(30, 0, 0)
        doc.recompute()
        a = run("CAD.ASSEMBLY.CREATE", name="A").created[0].identifier
        b = run("CAD.ASSEMBLY.CREATE", name="B").created[0].identifier
        doc.getObject(a).Placement = FoamApp.Placement(
            FoamApp.Vector(10, 2, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 25))
        doc.getObject(b).Placement = FoamApp.Placement(
            FoamApp.Vector(-4, 8, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), -37))
        x = run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=a, source=first.Name).created[0].identifier
        y = run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=a, source=second.Name).created[0].identifier
        ground = run("CAD.ASSEMBLY.GROUND", assembly=a, target=x).created[0].identifier
        before = doc.getObject(a).Placement * doc.getObject(x).Placement
        moved = run("CAD.ASSEMBLY.REPARENT", assembly=a, target=x, destination=b)
        action = moved.artifacts[-1].payload["joint_impact"]["actions"]
        assert len(action) == 1 and action[0]["joint"] == ground
        assert doc.getObject(ground).ObjectToGround is doc.getObject(x)
        assert doc.getObject(ground) in doc.getObject(b).Group[0].Group
        after = doc.getObject(b).Placement * doc.getObject(x).Placement
        assert (after.Base - before.Base).Length < 1e-7
        axis = FoamApp.Vector(1, 0, 0)
        assert (after.Rotation.multVec(axis) - before.Rotation.multVec(axis)).Length < 1e-7
        doc.undo()
        assert doc.getObject(ground) in doc.getObject(a).Group[0].Group
        assert doc.getObject(x) in doc.getObject(a).Group
        doc.redo()
        assert doc.getObject(ground) in doc.getObject(b).Group[0].Group
        print("[PASS] grounded joint migrates with occurrence; undo/redo restores both")

        # Return the occurrence to A with its ground relation, then remove
        # ground deliberately to set up a paired joint fixture.
        run("CAD.ASSEMBLY.REPARENT", assembly=b, target=x, destination=a)
        doc.removeObject(ground)  # Fixture setup: native remove adapter accepts paired joints.
        joint_name = run("CAD.ASSEMBLY.JOINT.CREATE", assembly=a, joint_type="Fixed",
                         reference1=x + ".Face1", reference2=y + ".Face1").created[0].identifier
        joint = doc.getObject(joint_name)
        assert joint.FoamCADConnector1 and joint.FoamCADConnector2
        original_signature = repair_model.element_signature(doc.getObject(x), "Face1")
        original_pose = doc.getObject(x).Placement
        doc.getObject(x).Placement = FoamApp.Placement(
            FoamApp.Vector(7, 5, 2), FoamApp.Rotation(FoamApp.Vector(0, 1, 0), 31))
        assert repair_model.element_signature(doc.getObject(x), "Face1") == original_signature
        doc.getObject(x).Placement = original_pose
        print("[PASS] connector geometry identity ignores occurrence translation/rotation")
        crossed = run("CAD.ASSEMBLY.REPARENT", assembly=a, target=x, destination=b)  # PLAN-038 F-6-24
        assert doc.getObject(x) in doc.getObject(b).Group and joint.Suppressed
        assert any(joint.Label in text and "suppressed" in text for text in crossed.warnings), crossed.warnings
        doc.undo()
        joint = doc.getObject(joint_name)
        assert doc.getObject(x) in doc.getObject(a).Group and not joint.Suppressed
        print("[PASS] a joint that would cross the border is suppressed and named; undo restores it")

        joint.Reference1 = None
        repaired = run("CAD.ASSEMBLY.JOINT.REPAIR", assembly=a, joint=joint_name)
        assert repaired.artifacts[-1].payload["solver_code"] == 0
        assert joint.Reference1[0] is doc.getObject(x)
        doc.undo()
        assert doc.getObject(joint_name).Reference1 is None
        doc.redo()
        assert doc.getObject(joint_name).Reference1[0] is doc.getObject(x)
        print("[PASS] recorded connector identity repairs native link and supports undo/redo")

        joint = doc.getObject(joint_name)
        joint.Reference1 = None
        stale = json.loads(joint.FoamCADConnector1)
        stale["subelements"] = ["Face999", "Face999"]
        joint.FoamCADConnector1 = json.dumps(stale)
        remapped = run("CAD.ASSEMBLY.JOINT.REPAIR", assembly=a, joint=joint_name)
        impact = remapped.artifacts[-1].payload["impact"][0]
        assert impact["old"]["subelements"] == ["Face999", "Face999"]
        assert impact["new"]["subelements"] == ["Face1", "Face1"]
        assert doc.getObject(joint_name).Reference1[0] is doc.getObject(x)
        print("[PASS] uniquely matching geometry repairs renamed Face999 to native Face1")

        joint = doc.getObject(joint_name)
        joint.Reference1 = None
        first.Width = 19
        doc.recompute()
        changed = run("CAD.ASSEMBLY.JOINT.REPAIR", succeeds=False,
                      assembly=a, joint=joint_name)
        assert "topology changed" in changed.message and joint.Reference1 is None
        run("CAD.ASSEMBLY.JOINT.REPAIR", assembly=a, joint=joint_name,
            reference1=x + ".Face1")
        print("[PASS] valid Face1 with changed geometry refuses automatic rebind")

        saved = Path(tempfile.mktemp(prefix="foamcad_joint_renamed_", suffix=".FCStd"))
        doc.saveAs(str(saved))
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(str(saved))
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        reopened_joint = doc.getObject(joint_name)
        reopened_joint.Reference1 = None
        repaired_reopen = run("CAD.ASSEMBLY.JOINT.REPAIR", assembly=a, joint=joint_name)
        assert repaired_reopen.artifacts[-1].payload["solver_code"] == 0
        assert reopened_joint.Reference1[0] is doc.getObject(x)
        reopened_joint.Reference1 = None
        reopened_joint.removeProperty("FoamCADConnector1")
        legacy = run("CAD.ASSEMBLY.JOINT.REPAIR", succeeds=False,
                     assembly=a, joint=joint_name)
        assert "identity is unavailable" in legacy.message, legacy.message
        assert reopened_joint.Reference1 is None

        replacement = doc.addObject("Part::Feature", "SameNameSource")
        replacement.Shape = Part.makeBox(2, 3, 4)
        saved_ref = repair_model.reference_identity(
            [replacement, ["Face1", "Face1"]], create_stable=True)
        doc.removeObject(replacement.Name)
        replacement = doc.addObject("Part::Feature", "SameNameSource")
        replacement.Shape = Part.makeBox(2, 3, 4)
        try:
            repair_model.resolve_identity(doc, saved_ref, automatic=True)
        except ValueError as exc:
            assert "identity changed" in str(exc)
        else:
            raise AssertionError("same-name same-geometry replacement was rebound")
        print("[PASS] recreated same-name source is refused by persistent UUID")

        duplicate = doc.addObject("Part::Feature", "CoincidentFaces")
        duplicate.Shape = Part.makeCompound([Part.makeBox(2, 3, 4),
                                             Part.makeBox(2, 3, 4)])
        duplicate_ref = repair_model.reference_identity(
            [duplicate, ["Face1", "Face1"]], create_stable=True)
        try:
            repair_model.resolve_identity(doc, duplicate_ref, automatic=True)
        except ValueError as exc:
            assert "ambiguous" in str(exc)
        else:
            raise AssertionError("duplicate coincident face was auto rebound")
        print("[PASS] duplicate coincident face geometry refuses automatic repair")
        saved.unlink(missing_ok=True)
        print("[PASS] SaveAs/reopen repair works; legacy joint without provenance refuses")
        return 0
    finally:
        FoamApp.closeDocument(doc.Name)


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
