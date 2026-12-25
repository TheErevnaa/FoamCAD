"""Native Assembly occurrence contract checks without a GUI session."""

from __future__ import annotations

import sys
import tempfile
import importlib.util
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_SOURCE_MODULE = _HERE / "foamcad" / "cad" / "assembly_operations.py"
_SPEC = importlib.util.spec_from_file_location("foamcad.cad._assembly_contract_source", _SOURCE_MODULE)
assembly_operations = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(assembly_operations)


def _facade(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(
                        _HERE / "Resources" / "capability-assurance-matrix.csv"),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    for operation, handler in assembly_operations.HANDLERS.items():
        facade.register(operation, handler)
    return facade, graph


def _run(facade, graph, serial, operation, succeeds=True, **params):
    serial[0] += 1
    result = facade.execute(Command(
        command_id=operation, actor=Actor.USER, source=Source.API,
        expected_revision=graph.head, idempotency_key=f"assembly-contract-{serial[0]}",
        params=params,
    ))
    if result.succeeded != succeeds:
        raise AssertionError(f"{operation}: expected success={succeeds}; "
                             f"got {result.status.value}: {result.message}")
    return result


def _world(obj):
    placement = obj.Placement
    parent = next((p for p in obj.InList if p.TypeId == "Assembly::AssemblyObject"
                   and obj in p.Group), None)
    while parent:
        placement = parent.Placement * placement
        parent = next((p for p in parent.InList if p.TypeId == "Assembly::AssemblyObject"
                       and parent in p.Group), None)
    return placement


def main():
    doc = FoamApp.newDocument("AssemblyContract")
    external = FoamApp.newDocument("ExternalSource")
    doc_name, external_name = doc.Name, external.Name
    tempdir = tempfile.TemporaryDirectory(prefix="foamcad_assembly_contract_")
    serial = [0]
    try:
        facade, graph = _facade(doc)
        local = doc.addObject("Part::Box", "Bolt")
        local.Length = 11
        local.Placement = FoamApp.Placement(
            FoamApp.Vector(4, 1, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 23))
        remote = external.addObject("Part::Box", "Bolt")
        remote.Length = 29
        doc.recompute()
        external.recompute()
        external.saveAs(str(Path(tempdir.name) / "ExternalSource.FCStd"))
        doc.saveAs(str(Path(tempdir.name) / "AssemblyContract.FCStd"))
        root = _run(facade, graph, serial, "CAD.ASSEMBLY.CREATE", name="Main").created[0].identifier
        second_root = _run(facade, graph, serial, "CAD.ASSEMBLY.CREATE", name="OtherRoot").created[0].identifier
        assert second_root != root
        assert not any(parent.TypeId == "Assembly::AssemblyObject"
                       for parent in doc.getObject(second_root).InList)
        nested = _run(facade, graph, serial, "CAD.ASSEMBLY.CREATE", parent=root,
                      name="Nested").created[0].identifier
        nested_obj = doc.getObject(nested)
        nested_obj.Placement = FoamApp.Placement(FoamApp.Vector(17, 4, 0),
                                                FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 67))
        # The insert card previews local XYZ in the clicked assembly.  The
        # committed native link must use the same local pose under rotation.
        guided = _run(facade, graph, serial, "CAD.ASSEMBLY.INSERT",
                      assembly=nested, source_document=doc.Name, source="Bolt",
                      position=[Quantity(20, "mm"), Quantity(-5, "mm"), Quantity(3, "mm")])
        guided_link = doc.getObject(guided.created[0].identifier)
        expected_world = nested_obj.Placement * FoamApp.Placement(
            FoamApp.Vector(20, -5, 3), guided_link.Placement.Rotation)
        assert (guided_link.Placement.Base - FoamApp.Vector(20, -5, 3)).Length < 1e-7
        assert (_world(guided_link).Base - expected_world.Base).Length < 1e-7
        assert (guided_link.Placement.Rotation.multVec(FoamApp.Vector(1, 0, 0))
                - local.Placement.Rotation.multVec(FoamApp.Vector(1, 0, 0))).Length < 1e-7
        guided_artifact = next(a.payload for a in guided.artifacts
                               if a.kind == "assembly_operation" and a.payload["operation"] == "insert")
        assert guided_artifact["local_position"] == [20.0, -5.0, 3.0]
        assert all(abs(a - b) < 1e-7 for a, b in zip(
            guided_artifact["world_position"], expected_world.Base))
        rejected = _run(facade, graph, serial, "CAD.ASSEMBLY.INSERT", succeeds=False,
                        assembly=root, source="Bolt")
        assert "several open documents" in rejected.message, rejected.message
        batch = _run(facade, graph, serial, "CAD.ASSEMBLY.INSERT", assembly=root,
                     sources=[{"document": doc.Name, "object": "Bolt"},
                              {"document": external.Name, "object": "Bolt"}])
        assert len(batch.created) == 2
        local_link = doc.getObject(batch.created[0].identifier)
        remote_link = doc.getObject(batch.created[1].identifier)
        assert local_link.LinkedObject is local
        assert remote_link.LinkedObject is remote
        assert local_link.Name != remote_link.Name
        local_link_name, remote_link_name = local_link.Name, remote_link.Name
        doc.undo()
        assert doc.getObject(local_link_name) is None and doc.getObject(remote_link_name) is None
        doc.redo()
        local_link = doc.getObject(local_link_name)
        remote_link = doc.getObject(remote_link_name)
        assert local_link is not None and remote_link is not None
        before = len(doc.Objects)
        _run(facade, graph, serial, "CAD.ASSEMBLY.INSERT", succeeds=False,
             assembly=root, sources=[{"document": doc.Name, "object": "Bolt"},
                                     {"document": doc.Name, "object": "Missing"}])
        assert len(doc.Objects) == before, "failed batch inserted a partial occurrence"
        assert local_link in doc.getObject(root).Group
        assert local_link not in doc.getObject(second_root).Group
        print("[PASS] two roots, explicit destination, qualified batch and ambiguous ID refusal")

        external_assembly = external.addObject("Assembly::AssemblyObject", "ExternalAssembly")
        external_assembly.Placement = FoamApp.Placement(
            FoamApp.Vector(9, -2, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 20))
        external_link = external_assembly.newObject("App::Link", "ExternalBoltLink")
        external_link.LinkedObject = remote
        external_link.Placement.Base = FoamApp.Vector(2, 0, 0)
        external.recompute()
        external.save()
        duplicates = _run(facade, graph, serial, "CAD.ASSEMBLY.DUPLICATE", assembly=root,
                          targets=[local_link.Name, remote_link.Name,
                                   {"document": external.Name, "object": external_link.Name}])
        assert len(duplicates.created) == 3
        duplicate = doc.getObject(duplicates.created[0].identifier)
        assert duplicate.LinkedObject is local
        pasted = doc.getObject(duplicates.created[2].identifier)
        assert pasted.LinkedObject is remote
        assert (_world(pasted).Base - _world(external_link).Base).Length < 1e-7
        duplicate.Placement = FoamApp.Placement(FoamApp.Vector(3, 5, 7), FoamApp.Rotation())
        assert local_link.Placement.Base != duplicate.Placement.Base
        local.Length = 14
        doc.recompute()
        assert duplicate.Shape.BoundBox.XLength == local_link.Shape.BoundBox.XLength

        independent = _run(facade, graph, serial, "CAD.ASSEMBLY.COPY.INDEPENDENT",
                           assembly=root, target=local_link.Name)
        assert len(independent.created) == 2
        clone_def = doc.getObject(independent.created[0].identifier)
        clone_link = doc.getObject(independent.created[1].identifier)
        assert clone_link.LinkedObject is clone_def and clone_def is not local
        clone_def.Length = 31
        doc.recompute()
        assert local.Length == 14 and clone_link.Shape.BoundBox.XLength != local_link.Shape.BoundBox.XLength
        cross_doc_copy = _run(facade, graph, serial, "CAD.ASSEMBLY.COPY.INDEPENDENT",
                              assembly=root, target=remote_link.Name)
        remote_clone = doc.getObject(cross_doc_copy.created[0].identifier)
        assert remote_clone.Document is doc and remote_clone is not remote
        remote_clone.Length = 45
        doc.recompute()
        assert remote.Length == 29 and remote_link.Shape.BoundBox.XLength != remote_clone.Shape.BoundBox.XLength
        print("[PASS] linked/pasted duplicates share source; independent copy edits alone")

        body = doc.addObject("PartDesign::Body", "BracketBody")
        sketch = body.newObject("Sketcher::SketchObject", "BracketProfile")
        corners = [FoamApp.Vector(0, 0, 0), FoamApp.Vector(8, 0, 0),
                   FoamApp.Vector(8, 6, 0), FoamApp.Vector(0, 6, 0)]
        for index in range(4):
            sketch.addGeometry(Part.LineSegment(corners[index], corners[(index + 1) % 4]), False)
        pad = body.newObject("PartDesign::Pad", "BracketPad")
        pad.Profile = sketch
        pad.Length = 5
        body.Tip = pad
        doc.recompute()
        assert not body.Shape.isNull()
        body_link_result = _run(facade, graph, serial, "CAD.ASSEMBLY.INSERT",
                                assembly=root, source_document=doc.Name, source=body.Name)
        body_link = doc.getObject(body_link_result.created[0].identifier)
        body_copy = _run(facade, graph, serial, "CAD.ASSEMBLY.COPY.INDEPENDENT",
                         assembly=root, target=body_link.Name)
        cloned_body = doc.getObject(body_copy.created[0].identifier)
        cloned_pad = cloned_body.Tip
        assert cloned_body is not body and cloned_pad is not pad
        assert cloned_pad.Profile[0] is not sketch
        assert cloned_pad.Profile[0].Document is doc
        copied_names = {ref.identifier for ref in body_copy.created}
        cloned_body_name = cloned_body.Name
        for name in copied_names:
            clone_obj = doc.getObject(name)
            assert clone_obj is not None
            assert all(dep.Name in copied_names for dep in clone_obj.OutList)
        doc.undo()
        assert all(doc.getObject(name) is None for name in copied_names)
        doc.redo()
        assert all(doc.getObject(name) is not None for name in copied_names)
        cloned_body = doc.getObject(cloned_body_name)
        cloned_pad = cloned_body.Tip
        cloned_pad.Length = 13
        doc.recompute()
        assert pad.Length == 5 and cloned_body.Shape.BoundBox.ZLength != body.Shape.BoundBox.ZLength
        print("[PASS] sketch-driven editable PartDesign body cloned with isolated dependencies")

        external_body = external.addObject("PartDesign::Body", "RemoteBody")
        external_sketch = external_body.newObject("Sketcher::SketchObject", "RemoteProfile")
        for index in range(4):
            external_sketch.addGeometry(
                Part.LineSegment(corners[index], corners[(index + 1) % 4]), False)
        external_pad = external_body.newObject("PartDesign::Pad", "RemotePad")
        external_pad.Profile = external_sketch
        external_pad.Length = 4
        external_body.Tip = external_pad
        external.recompute()
        external.save()
        remote_body_link_result = _run(facade, graph, serial, "CAD.ASSEMBLY.INSERT",
                                       assembly=root, source_document=external.Name,
                                       source=external_body.Name)
        remote_body_link = doc.getObject(remote_body_link_result.created[0].identifier)
        remote_body_copy = _run(facade, graph, serial, "CAD.ASSEMBLY.COPY.INDEPENDENT",
                                assembly=root, target=remote_body_link.Name)
        imported_body = doc.getObject(remote_body_copy.created[0].identifier)
        assert imported_body.Document is doc
        assert imported_body.Tip.Profile[0].Document is doc
        imported_names = {ref.identifier for ref in remote_body_copy.created}
        assert all(dep.Name in imported_names for name in imported_names
                   for dep in doc.getObject(name).OutList)
        imported_body.Tip.Length = 17
        doc.recompute()
        assert external_pad.Length == 4
        assert imported_body.Shape.BoundBox.ZLength != external_body.Shape.BoundBox.ZLength
        print("[PASS] saved cross-document editable body cloned and remapped locally")

        expression_part = doc.addObject("Part::Box", "ExpressionPart")
        expression_part.setExpression("Length", f"{local.Name}.Length * 2")
        doc.recompute()
        expression_link_result = _run(facade, graph, serial, "CAD.ASSEMBLY.INSERT",
                                      assembly=root, source_document=doc.Name,
                                      source=expression_part.Name)
        expression_link = doc.getObject(expression_link_result.created[0].identifier)
        count_before_refusal = len(doc.Objects)
        refused_expression = _run(
            facade, graph, serial, "CAD.ASSEMBLY.COPY.INDEPENDENT", succeeds=False,
            assembly=root, target=expression_link.Name)
        assert "expressions" in refused_expression.message
        assert len(doc.Objects) == count_before_refusal
        print("[PASS] expression dependency refuses independent copy atomically")

        linked_definition = doc.addObject("App::Link", "LinkedDefinition")
        linked_definition.LinkedObject = local
        linked_occurrence_result = _run(facade, graph, serial, "CAD.ASSEMBLY.INSERT",
                                        assembly=root, source_document=doc.Name,
                                        source=linked_definition.Name)
        linked_occurrence = doc.getObject(linked_occurrence_result.created[0].identifier)
        refused_link = _run(facade, graph, serial, "CAD.ASSEMBLY.COPY.INDEPENDENT",
                            succeeds=False, assembly=root, target=linked_occurrence.Name)
        assert "cannot be independently cloned" in refused_link.message
        print("[PASS] linked definitions refuse independent-copy label")

        source_pose = _world(local_link)
        cross_parent_copy = _run(
            facade, graph, serial, "CAD.ASSEMBLY.COPY.INDEPENDENT",
            assembly=nested,
            targets=[{"document": doc.Name, "object": local_link.Name}],
        )
        nested_copy = doc.getObject(cross_parent_copy.created[1].identifier)
        assert nested_copy in nested_obj.Group
        assert (_world(nested_copy).Base - source_pose.Base).Length < 1e-7
        assert (_world(nested_copy).Rotation.multVec(FoamApp.Vector(1, 0, 0))
                - source_pose.Rotation.multVec(FoamApp.Vector(1, 0, 0))).Length < 1e-7
        assert nested_copy.LinkedObject is not local
        print("[PASS] independent paste into rotated nested parent preserves world pose")

        before_pose = _world(duplicate)
        _run(facade, graph, serial, "CAD.ASSEMBLY.REPARENT", assembly=root,
             target=duplicate.Name, destination=nested)
        after_pose = _world(duplicate)
        assert (after_pose.Base - before_pose.Base).Length < 1e-7
        assert duplicate in nested_obj.Group and duplicate not in doc.getObject(root).Group
        _run(facade, graph, serial, "CAD.ASSEMBLY.REPARENT", succeeds=False,
             assembly=root, target=nested, destination=nested)
        child = _run(facade, graph, serial, "CAD.ASSEMBLY.CREATE", parent=nested,
                     name="NestedChild").created[0].identifier
        _run(facade, graph, serial, "CAD.ASSEMBLY.REPARENT", succeeds=False,
             assembly=root, target=nested, destination=child)
        _run(facade, graph, serial, "CAD.ASSEMBLY.RENAME", assembly=nested,
             target=duplicate.Name, label="Fastener")
        assert duplicate.Name != duplicate.Label == "Fastener"
        print("[PASS] rotated nested reparent preserves world pose and label preserves identity")

        ground = _run(facade, graph, serial, "CAD.ASSEMBLY.GROUND",
                      assembly=root, target=remote_link.Name)
        assert ground.created
        ground_joint = doc.getObject(ground.created[0].identifier)
        before_pose = _world(remote_link)
        # Reparent now migrates a lone ground joint with its occurrence
        # (joint_repair.reparent_plan "move_ground_to_destination").
        _run(facade, graph, serial, "CAD.ASSEMBLY.REPARENT",
             assembly=root, target=remote_link.Name, destination=nested)
        assert remote_link in nested_obj.Group and remote_link not in doc.getObject(root).Group
        assert (_world(remote_link).Base - before_pose.Base).Length < 1e-7
        assert ground_joint.ObjectToGround is remote_link
        assert any(ground_joint in g.Group for g in nested_obj.Group
                   if g.TypeId == "Assembly::JointGroup")
        grounded, ground_name = remote_link.Name, ground_joint.Name
        _run(facade, graph, serial, "CAD.ASSEMBLY.DELETE.OCCURRENCE",
             assembly=nested, target=grounded)
        assert doc.getObject(grounded) is None and doc.getObject(ground_name) is None  # BUG-5008
        doc.undo()
        remote_link, ground_joint = doc.getObject(grounded), doc.getObject(ground_name)
        assert remote_link in nested_obj.Group and ground_joint.ObjectToGround is remote_link
        print("[PASS] grounded occurrence reparents with its ground joint and is deleted with it")

        original_name = local_link.Name
        _run(facade, graph, serial, "CAD.ASSEMBLY.DELETE.OCCURRENCE",
             assembly=root, target=original_name)
        assert doc.getObject(original_name) is None and doc.getObject(clone_link.Name) is not None
        doc.undo()
        assert doc.getObject(original_name) is not None, "undo did not restore occurrence"
        doc.redo()
        assert doc.getObject(original_name) is None, "redo did not remove occurrence"
        print("[PASS] occurrence deletion leaves definition/siblings and supports undo/redo")

        doc.saveAs(str(Path(tempdir.name) / "AssemblyContract.FCStd"))
        clone_link_name, duplicate_name = clone_link.Name, duplicate.Name
        body_name, sketch_name, remote_clone_name = body.Name, sketch.Name, remote_clone.Name
        imported_body_name = imported_body.Name
        FoamApp.closeDocument(doc.Name)
        reopened = FoamApp.openDocument(str(Path(tempdir.name) / "AssemblyContract.FCStd"))
        try:
            restored = reopened.getObject(clone_link_name)
            assert restored is not None and restored.LinkedObject is not None
            assert reopened.getObject(duplicate_name).Label == "Fastener"
            assert reopened.getObject(nested).Group
            reopened_body = reopened.getObject(cloned_body_name)
            assert reopened_body is not None and reopened_body.Tip is not None
            assert reopened_body.Tip.Profile[0] is not reopened.getObject(sketch_name)
            assert reopened_body.Tip.Length == 13
            assert reopened.getObject(body_name).Tip.Length == 5
            assert reopened.getObject(remote_clone_name).Length == 45
            restored_imported = reopened.getObject(imported_body_name)
            assert restored_imported.Tip.Length == 17
            assert restored_imported.Tip.Profile[0].Document is reopened
            assert external_pad.Length == 4
        finally:
            FoamApp.closeDocument(reopened.Name)
        print("[PASS] occurrence identities and independent source survive save/reopen")
        return 0
    finally:
        for name in (doc_name, external_name):
            if name in FoamApp.listDocuments():
                FoamApp.closeDocument(name)
        tempdir.cleanup()


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
