"""Native FoamCADCmd qualification for the Assembly facade adapters.

Run through the repository evidence runner, which supplies the bundled runtime
and executes this module once with ``runpy``::

    python Distribution/run_checks.py --filter assembly_operations_native_check --no-units
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


def _run(facade, graph, counter, operation, **params):
    counter[0] += 1
    result = facade.execute(
        Command(
            command_id=operation,
            actor=Actor.USER,
            source=Source.API,
            expected_revision=graph.head,
            idempotency_key=f"assembly-native-{counter[0]}",
            params=params,
        )
    )
    if not result.succeeded:
        raise RuntimeError(f"{operation}: {result.status.value}: {result.message}")
    return result


def main() -> int:
    doc = FoamApp.newDocument("assembly_native_check")
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(
            graph=graph,
            regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=doc,
        )
        register_all(facade)
        counter = [0]

        source = doc.addObject("Part::Box", "SourceBox")
        source.Length, source.Width, source.Height = 10, 20, 30
        second = doc.addObject("Part::Box", "SecondBox")
        second.Length, second.Width, second.Height = 8, 8, 8
        doc.recompute()

        created = _run(facade, graph, counter, "CAD.ASSEMBLY.CREATE", name="Assembly")
        assembly_name = created.created[0].identifier
        inserted = _run(
            facade, graph, counter, "CAD.ASSEMBLY.INSERT",
            fix_first=False,
            assembly=assembly_name, source=source.Name, name="SourceLink",
        )
        link_name = inserted.created[0].identifier
        inserted_second = _run(
            facade, graph, counter, "CAD.ASSEMBLY.INSERT",
            fix_first=False,
            assembly=assembly_name, source=second.Name, name="SecondLink",
        )
        second_link_name = inserted_second.created[0].identifier
        grounded = _run(
            facade, graph, counter, "CAD.ASSEMBLY.GROUND",
            assembly=assembly_name, target=link_name,
        )
        relation = _run(
            facade, graph, counter, "CAD.ASSEMBLY.JOINT.CREATE",
            assembly=assembly_name, name="NativeJoint", joint_type="Fixed",
            reference1=f"{link_name}", reference2=f"{second_link_name}",
        )
        relation_name = relation.created[0].identifier
        queried = _run(
            facade, graph, counter, "CAD.ASSEMBLY.JOINT.QUERY", assembly=assembly_name,
        )
        report = queried.artifacts[-1].payload
        if not any(row["name"] == relation_name for row in report["relations"]):
            raise AssertionError("native joint was missing from relation query")
        _run(
            facade, graph, counter, "CAD.ASSEMBLY.JOINT.EDIT", assembly=assembly_name,
            joint=relation_name, joint_type="Revolute",
        )
        _run(
            facade, graph, counter, "CAD.ASSEMBLY.JOINT.REMOVE", assembly=assembly_name,
            joint=relation_name,
        )
        if doc.getObject(relation_name) is not None:
            raise AssertionError("native joint remove left the relation object")
        print("[PASS] native joint create/query/edit/remove committed")
        solved = _run(
            facade, graph, counter, "CAD.ASSEMBLY.SOLVE", assembly=assembly_name,
        )

        assembly = doc.getObject(assembly_name)
        link = doc.getObject(link_name)
        if link.LinkedObject != source:
            raise AssertionError("native link lost its LinkedObject")
        if not any(
            hasattr(joint, "ObjectToGround") and joint.ObjectToGround == link
            for joint in assembly.Group[0].Group
        ):
            raise AssertionError("native grounded joint did not reference the link")
        if not solved.modified and "No change" not in f"{solved.message} {solved.warnings}":  # F-16-18: already solved
            raise AssertionError("native solve returned no modified semantic entities")
        print("[PASS] native create/insert/ground/solve committed")

        before = len(doc.Objects)
        counter[0] += 1
        rejected = facade.execute(
            Command(
                command_id="CAD.ASSEMBLY.INSERT",
                actor=Actor.USER,
                source=Source.API,
                expected_revision=graph.head,
                idempotency_key=f"assembly-native-{counter[0]}",
                params={"assembly": assembly_name, "source": "Missing", "fix_first": False},
            )
        )
        if rejected.succeeded or len(doc.Objects) != before:
            raise AssertionError("invalid native insertion changed the document")
        print("[PASS] invalid insert rejected without document mutation")

        path = Path(tempfile.mktemp(prefix="foamcad_assembly_native_", suffix=".FCStd"))
        doc.saveAs(str(path))
        FoamApp.closeDocument(doc.Name)
        reopened = FoamApp.openDocument(str(path))
        try:
            restored_assembly = reopened.getObject(assembly_name)
            restored_link = reopened.getObject(link_name)
            if restored_assembly is None or restored_link is None:
                raise AssertionError("assembly/link did not survive save/reopen")
            if restored_link.LinkedObject is None:
                raise AssertionError("link target did not survive save/reopen")
            if not any(
                hasattr(joint, "ObjectToGround")
                for joint in restored_assembly.Group[0].Group
            ):
                raise AssertionError("grounded joint did not survive save/reopen")
        finally:
            FoamApp.closeDocument(reopened.Name)
            path.unlink(missing_ok=True)
        print("[PASS] native assembly state survived save/reopen")
        return 0
    finally:
        if FoamApp.ActiveDocument is not None:
            try:
                FoamApp.closeDocument(FoamApp.ActiveDocument.Name)
            except Exception:
                pass


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
