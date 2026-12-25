# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC5 check: import, repair, and defeaturing.

Master Plan FC5 exit criteria:

    1. Reference dirty-geometry corpus is classified correctly.
    2. Repairs do not silently exceed tolerance policy.
    3. Named-region impacts are reported and remapped.

Criterion 1 needs a dirty corpus, so this file builds one: a clean solid, an
open shell, a shape with a sliver face, a surface model, and a solid with small
holes. Each is a case artifact 5 will eventually own as a reference file; here
they are constructed so the check is self-contained and deterministic.

Criterion 2 is the one that matters most and is the easiest to fake. Passing it
means a repair that would exceed its budget leaves the geometry *unchanged* --
not changed with a warning attached, which is still a model the user did not
consent to.

Criterion 3 is PARTIAL at FC5 and reported as such: impacts are reported, but
remapping needs the reconciliation engine (WP-E4, RG2).

Run:  foamcadcmd Test/fc5_prepare_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Confirmation,
    ExecutionMode,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
from foamcad.prep import RepairPolicy, analyze  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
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


def run(facade, graph, command_id, **params):
    _counter[0] += 1
    confirmation = params.pop("_confirm", None)
    mode = params.pop("_mode", ExecutionMode.EXECUTE)
    return facade.execute(
        Command(
            command_id=command_id,
            actor=Actor.USER,
            source=Source.GUI,
            expected_revision=graph.head,
            idempotency_key=f"fc5-{_counter[0]}",
            params=params,
            mode=mode,
            confirmation=confirmation,
        )
    )


def _landed(result):
    """Committed; a review an earlier section left open is told with each later step and isn't the step's own."""
    return result.status is LifecycleState.COMMITTED or (
        result.status is LifecycleState.REQUIRES_REVIEW and "all of them pre-date this command" in result.message)


def _artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def _short_edge_copy(doc, source_name, name):
    """A copy of a body with a real heal defect: a 5e-5 mm chamfer on one edge.

    Healing a clean body is a no-op that PREP.HEAL refuses (TD-L5-008), so each
    heal below is given 7.07e-5 mm edges and a sliver face to remove.
    """
    shape = doc.getObject(source_name).Shape
    edge = next(e for e in shape.Edges if type(e.Curve).__name__ == "Line"
                and all(type(f.Surface).__name__ == "Plane"
                        for f in shape.ancestorsOfType(e, Part.Face)))
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape.makeChamfer(5e-5, [edge])
    doc.recompute()
    return obj.Name


def _section(label: str, fn, *args) -> None:
    """Run one certify section, converting an abort into a visible failure.

    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing a traceback, so an exception escaping a section would stop every
    later section while the runner still graded the check on the partial
    [PASS] count it had already printed. A section that cannot run is a
    FAILURE of that section and must not silence the others -- the same rule
    10.3 states for batch defeaturing, and the same helper cad_corpus_check
    and direct_corpus_check use for it.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def certify_obj_import(facade, graph, workdir):
    """DOC.IMPORT.OBJ against corpus/import/obj (8.1, 8.2, 3.8, 3.10).

    The point of this section is what OBJ *cannot* do. Wavefront OBJ is a
    tessellated mesh format, so there is no exact B-rep to recover: the import
    is a sewn shell, `solids == 0`, and the operation says so in a warning
    every time.

    The row is `post_v1` with `automation_safety: review_required`, and the
    3.10 disclosure that carries is asserted where it actually lives: the
    registry refuses an automation actor outright (15.5). It is not asserted
    as a lifecycle state -- `review_required` does not set REQUIRES_REVIEW in
    this codebase, `human_review_required` does, and writing the check the
    other way round would have certified a rule the product does not have.

    Volumes and triangle counts come from the corpus goldens, which the
    authoring script derives from the construction arithmetic. This check
    never asks the importer what the answer should be.
    """
    import json  # noqa: PLC0415

    corpus = find_corpus("import", "obj")
    if not check(corpus is not None, "corpus/import/obj is present"):
        return
    cases = sorted(
        p for p in corpus.iterdir()
        if p.is_dir() and (p / "expected" / "truth.json").exists()
    )
    check(len(cases) >= 2, f"corpus/import/obj has {len(cases)} case(s)")

    for case_dir in cases:
        truth = json.loads(
            (case_dir / "expected" / "truth.json").read_text(encoding="utf-8")
        )
        name = case_dir.name
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        expect = truth["expect"]
        ref = case_dir / "input" / Path(truth["reference_file"]).name
        if not check(ref.exists(), f"obj/{name}: reference file present"):
            continue

        result = run(facade, graph, truth["operation"], path=str(ref))
        if not check(
            _landed(result) if expect["status"] == "COMMITTED" else result.status is LifecycleState[expect["status"]],
            f"obj/{name}: lands in {result.status.value} "
            f"(expected {expect['status']})",
        ):
            print(f"{INFO} {result.message}")
            continue

        # 3.10 / 15.5: the row is `review_required`, so the registry must not
        # answer "automation safe", and an agent asking permission must be
        # told which class it is getting. That is the honesty this row owes --
        # it is not refused, it is disclosed.
        capability = facade._capabilities.get(truth["operation"])
        _, reason = facade._capabilities.is_permitted(truth["operation"], actor="agent")
        check(
            capability.is_automation_safe is expect["automation_safe"]
            and "review_required" in reason,
            f"obj/{name}: automation is told this is review_required ({reason})",
        )

        report_payload = _artifact(result, "import_report")
        if not check(bool(report_payload and report_payload["inventory"]),
                     f"obj/{name}: an import report inventories the body"):
            continue
        body = report_payload["inventory"][0]

        # Volume comes from CAD.MEASURE, not from the import report: 9.1's
        # diagnosis reports 0 mm^3 for anything that is not a solid, which is
        # correct for a diagnostic and useless as a measurement. Reading the
        # diagnosis here would have certified 0 == 120000 against a tolerance
        # and called it a pass.
        measured = run(facade, graph, "CAD.MEASURE", target=result.created[0].identifier)
        props = measured.artifacts[0].payload if measured.succeeded and measured.artifacts else None
        if not check(props is not None, f"obj/{name}: CAD.MEASURE measured the shell"):
            continue
        rel = abs(props["volume_mm3"] - golden) / golden if golden else abs(props["volume_mm3"])
        check(
            rel <= tol,
            f"obj/{name}: V {props['volume_mm3']:.6f} vs closed-form "
            f"{golden:.6f} (rel {rel:.2e})",
        )
        check(
            body["faces"] == expect["faces"],
            f"obj/{name}: {body['faces']} triangles == closed-form "
            f"{expect['faces']}",
        )
        # The honest limit, asserted rather than described: a mesh import has
        # no solid, and the case file records 0 rather than hiding it.
        check(
            body["solids"] == expect["solids"] == 0,
            f"obj/{name}: {body['solids']} solids == {expect['solids']} "
            f"(OBJ carries no exact geometry)",
        )
        check(
            any("tessellated, not exact" in w for w in result.warnings),
            f"obj/{name}: the result says OBJ is not exact geometry (8.1)",
        )
        translation = (report_payload or {}).get("mesh_translation", {})
        check(
            translation.get("triangles") == expect["faces"]
            and translation.get("polygon_faces") == expect["polygon_faces"],
            f"obj/{name}: the report accounts for the file's own face records "
            f"({translation})",
        )

    # 8.2 step 2: the wrong translator for a format is refused. An OBJ handed
    # to the STL command would otherwise load -- both are meshes -- and the
    # user would never learn which translator ran.
    any_obj = next((c / "input" for c in cases), None)
    sample = next(any_obj.glob("*.obj")) if any_obj else None
    if sample is not None:
        result = run(facade, graph, "DOC.IMPORT.STL", path=str(sample))
        check(
            result.status is LifecycleState.ROLLED_BACK and "expects" in result.message,
            "an OBJ handed to DOC.IMPORT.STL is refused, not quietly read",
        )

    # 3.8: OBJ permits faces of any arity and the reader triangulates them.
    # That is a topology change the user did not ask for, so it must be
    # reported. Authored here rather than in the corpus because it is a
    # property of the *reader*, and the corpus goldens are all triangles.
    quad = workdir / "quad_cube.obj"
    quad.write_text(
        "\n".join(
            ["# a cube written with quad faces"]
            + [f"v {x} {y} {z}"
               for x, y, z in ((0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0),
                               (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10))]
            + ["f 1 4 3 2", "f 5 6 7 8", "f 1 2 6 5",
               "f 2 3 7 6", "f 3 4 8 7", "f 4 1 5 8"]
        ) + "\n",
        encoding="utf-8",
    )
    result = run(facade, graph, "DOC.IMPORT.OBJ", path=str(quad))
    if check(_landed(result), f"a quad-faced OBJ imports: {result.status.value}"):
        translation = (_artifact(result, "import_report") or {}).get("mesh_translation", {})
        # 6 quads -> 6*(4-2) = 12 triangles, i.e. 6 added. Closed form.
        check(
            translation.get("polygon_faces") == 6
            and translation.get("triangles_added_by_triangulation") == 6
            and translation.get("triangles") == 12,
            f"the 6 quad faces are reported as triangulated ({translation})",
        )
        check(
            any("triangulated on read" in w for w in result.warnings),
            "the triangulation is warned about, not absorbed silently (3.8)",
        )

    # A vertex cloud is not geometry, and must be refused rather than landing
    # in the document as an empty shape that measures zero.
    cloud = workdir / "points_only.obj"
    cloud.write_text("v 0 0 0\nv 10 0 0\nv 0 10 0\n", encoding="utf-8")
    result = run(facade, graph, "DOC.IMPORT.OBJ", path=str(cloud))
    check(
        result.status is LifecycleState.ROLLED_BACK
        and "no triangles" in result.message,
        f"an OBJ with no faces is refused: {result.message[:80]}",
    )


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="foamcad_fc5_"))
    print("=" * 72)
    print("FoamCAD FC5 prepare check")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    doc = FoamApp.newDocument("fc5")
    doc_name = doc.Name

    facade = Facade(
        graph=(graph := RevisionGraph(root_actor="user")),
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=(journal := OperationJournal()),
        document=doc,
    )
    register_cad(facade)
    registered = register_prep(facade)

    print("\n[1] Prepare operations are registered")
    check(len(registered) >= 16, f"{len(registered)} prep operations bound")

    registry = CapabilityRegistry.from_csv()
    for family in ("geometry_prep", "project_document"):
        v1 = {
            c.operation_id
            for c in registry.family(family)
            if c.release_class.value == "V1"
        }
        # PUB.IFC_IMPORT (DR-7) is a project_document row whose handler lives with the publish family.
        from foamcad.publish.handlers import HANDLERS as PUBLISH_HANDLERS
        uncovered = sorted(v1 - set(registered) - set(PUBLISH_HANDLERS))
        check(not uncovered, f"every V1 {family} operation has a handler {uncovered}")

    # ------------------------------------ criterion 1: classify the corpus
    print("\n[2] Classify the dirty-geometry corpus (exit criterion 1)")

    # A clean solid.
    clean = Part.makeBox(40, 30, 20)
    result = analyze(clean, "clean")
    check(result.classification() == "solid", f"clean box -> {result.classification()}")
    check(result.clean, f"clean box has no findings ({len(result.findings)})")

    # An open shell: a box missing a face.
    faces = clean.Faces[:-1]
    open_shell = Part.Shell(faces)
    result = analyze(open_shell, "open_shell")
    check(
        result.classification() == "open_shell",
        f"box missing a face -> {result.classification()}",
    )
    check(result.free_edges == 4, f"it reports 4 free edges ({result.free_edges})")
    check(
        any(f.finding_id == "GEOM.FREE_EDGES" for f in result.findings),
        "free edges are reported with a suggested repair",
    )
    finding = next(f for f in result.findings if f.finding_id == "GEOM.FREE_EDGES")
    check(finding.auto_repair_available, "the free-edge finding offers a repair (13.4)")
    check("PREP.SEW" in finding.suggested_action, "it names the repair to run")

    # A surface model.
    surface = Part.makePlane(10, 10)
    result = analyze(surface, "surface")
    check(
        result.classification() in ("open_shell", "surface"),
        f"a lone face -> {result.classification()}",
    )
    check(
        any(f.finding_id == "GEOM.NO_SOLID" for f in result.findings),
        "the absence of a solid is reported",
    )

    # A sliver face.
    sliver_box = Part.makeBox(40, 30, 1e-5)
    result = analyze(sliver_box, "sliver")
    check(
        any(f.finding_id == "GEOM.SLIVER_FACES" for f in result.findings)
        or any(f.finding_id == "GEOM.SHORT_EDGES" for f in result.findings),
        "a degenerate box is flagged as slivered or short-edged",
    )

    # An empty compound.
    result = analyze(Part.Compound([]), "empty")
    check(result.classification() == "empty", f"empty compound -> {result.classification()}")

    # Scale sanity: a model in metres read as millimetres.
    from foamcad.prep import scale_sanity

    tiny = Part.makeBox(0.0001, 0.0001, 0.0001)
    findings = scale_sanity(tiny, "tiny")
    check(
        any(f.finding_id == "SCALE.SUSPICIOUSLY_SMALL" for f in findings),
        "an implausibly small model is flagged for unit review (8.2)",
    )

    # ------------------------------------------------- import diagnostics
    print("\n[3] Import diagnostics (8.2)")

    source = FoamApp.newDocument("src")
    box = source.addObject("Part::Box", "B")
    box.Length, box.Width, box.Height = 50, 40, 30
    hole = source.addObject("Part::Cylinder", "H")
    hole.Radius, hole.Height = 3, 60
    hole.Placement.Base = FoamApp.Vector(25, 20, -10)
    cut = source.addObject("Part::Cut", "C")
    cut.Base, cut.Tool = box, hole
    source.recompute()

    step_file = workdir / "part.step"
    Part.export([cut], str(step_file))
    src_name = source.Name
    FoamApp.closeDocument(src_name)

    result = run(facade, graph, "DOC.IMPORT.STEP", path=str(step_file))
    check(result.succeeded, f"STEP imported through the Facade: {result.status.value}")
    import_report = _artifact(result, "import_report")
    check(import_report is not None, "an import report is produced (8.2)")
    if import_report:
        check(
            bool(import_report["inventory"]),
            "the report inventories the bodies (8.2 step 6)",
        )
        first = import_report["inventory"][0]
        print(f"{INFO} imported {import_report['objects']}, "
              f"{first['faces']} faces, classified {first['classification']}")

    imported_name = result.created[0].identifier

    # 3.8: the import must not have healed anything on the way in.
    result = run(facade, graph, "DOC.IMPORT.STEP", path=str(workdir / "nope.step"))
    check(
        result.status is LifecycleState.ROLLED_BACK,
        "a missing file is rejected, not silently skipped",
    )

    result = run(facade, graph, "DOC.IMPORT.IGES", path=str(step_file))
    check(
        result.status is LifecycleState.ROLLED_BACK
        and "expects" in result.message,
        "the wrong translator for a format is refused (8.2 step 2)",
    )

    # -------------------------------------------------------- PREP.ANALYZE
    print("\n[4] PREP.ANALYZE reports without touching (9.1, 3.8)")

    before_objects = len(doc.Objects)
    result = run(facade, graph, "PREP.ANALYZE", target=imported_name)
    check(result.succeeded, f"analyze: {result.status.value}")
    diagnosis = _artifact(result, "diagnosis")
    check(diagnosis is not None, "a diagnosis is produced")
    if diagnosis:
        check(
            diagnosis["classification"] == "solid",
            f"the imported part classifies as {diagnosis['classification']}",
        )
    check(
        len(doc.Objects) == before_objects,
        "analysis created nothing: it is read-only (3.8)",
    )

    # ----------------------------- criterion 2: tolerance is not exceeded
    print("\n[5] Repairs do not silently exceed tolerance (exit criterion 2)")

    result = run(
        facade, graph, "PREP.HEAL", target=_short_edge_copy(doc, imported_name, "DirtyPart"),
        policy="declared_tolerance", tolerance=Quantity(0.01, "mm"),
    )
    check(result.succeeded, f"heal within budget: {result.status.value}")
    record = _artifact(result, "operation_record")
    check(record is not None, "an operation record is produced (9.3)")
    if record:
        for field in ("tolerance", "max_deviation_mm", "topology", "validation"):
            check(field in record, f"the record carries {field} (9.3)")
        check(record["within_budget"], "the record confirms the repair stayed in budget")
        check(
            record["volume_before_mm3"] is not None
            and record["volume_after_mm3"] is not None,
            "before/after measurements are recorded (3.8)",
        )
        print(f"{INFO} deviation {record['max_deviation_mm']} mm, "
              f"budget {record['tolerance']['ceiling_mm']} mm")

    healed_name = result.created[0].identifier if result.succeeded else imported_name

    # STRUCTURAL_ONLY permits zero movement. Any repair that would move
    # geometry must be refused outright.
    volume_before = doc.getObject(healed_name).Shape.Volume
    objects_before = len(doc.Objects)

    result = run(
        facade, graph, "PREP.DEFEATURE.HOLE", target=healed_name,
        policy="structural_only", tolerance=Quantity(0.0, "mm"),
        max_diameter=Quantity(10.0, "mm"),
    )
    check(
        result.status is LifecycleState.ROLLED_BACK,
        f"removing a hole under a zero-movement policy is refused: "
        f"{result.status.value}",
    )
    check(
        "exceeds" in result.message and "unchanged" in result.message,
        "the refusal names the budget and says the geometry is unchanged",
    )
    check(
        abs(doc.getObject(healed_name).Shape.Volume - volume_before) < 1e-9,
        "the geometry really is unchanged after the refusal",
    )
    check(
        len(doc.Objects) == objects_before,
        "no partial result was left in the document",
    )

    # The record is emitted even on refusal: the user gets the evidence.
    record = _artifact(result, "operation_record")
    check(record is not None, "a record is emitted even when the repair is refused")
    if record:
        check(
            record["validation"] == "rejected_tolerance",
            f"the record says why it was rejected ({record['validation']})",
        )
        check(not record["within_budget"], "the record shows the budget was exceeded")

    # The same operation under an explicit unbounded policy proceeds -- the
    # difference is consent, not capability.
    result = run(
        facade, graph, "PREP.DEFEATURE.HOLE", target=healed_name,
        policy="unbounded", max_diameter=Quantity(10.0, "mm"),
    )
    check(
        result.succeeded,
        f"the same repair proceeds once the policy permits it: {result.status.value}",
    )
    if result.succeeded:
        defeatured = doc.getObject(result.created[0].identifier)
        check(
            defeatured.Shape.Volume > volume_before,
            f"the hole was filled: {volume_before:.1f} -> "
            f"{defeatured.Shape.Volume:.1f} mm^3",
        )
        record = _artifact(result, "operation_record")
        check(
            record and record["max_deviation_mm"] > 0,
            "the deviation is reported rather than hidden (3.8)",
        )
        check(
            any("topology" in w for w in result.warnings),
            "the topology change is warned about (12.14)",
        )

    # 15.5: unbounded healing needs explicit confirmation.
    unbounded_target = _short_edge_copy(doc, healed_name, "DirtyUnbounded")
    result = run(facade, graph, "PREP.HEAL", target=unbounded_target, policy="unbounded")
    check(
        result.status is LifecycleState.ROLLED_BACK
        and "confirmation" in result.message,
        "unbounded healing without confirmation is refused (15.5)",
    )

    result = run(
        facade, graph, "PREP.HEAL", target=unbounded_target, policy="unbounded",
        _confirm=Confirmation(granted_by="user", reason="accepting shape change"),
    )
    check(result.succeeded, f"unbounded healing proceeds once confirmed: {result.status.value}")

    # ------------------------------------------------ sew an open shell
    print("\n[6] Sewing and gap repair (9.2)")

    # Five loose faces of an open box: there is something to sew. Part.Shell of
    # makeBox faces is already sewn, so sewing it was a no-op (TD-L5-008).
    shell_obj = doc.addObject("Part::Feature", "OpenShell")
    shell_obj.Shape = Part.makeCompound([f.copy() for f in Part.makeBox(30, 20, 10).Faces[:-1]])
    doc.recompute()

    result = run(
        facade, graph, "PREP.SEW", target="OpenShell",
        tolerance=Quantity(0.01, "mm"),
    )
    check(result.succeeded, f"sew an open shell: {result.status.value}")
    sew_report = _artifact(result, "sew_report")
    if sew_report:
        print(f"{INFO} free edges {sew_report['free_edges_before']} -> "
              f"{sew_report['free_edges_after']}")
        check(
            sew_report["free_edges_after"] > 0,
            "sewing an intentionally open shell leaves it open, and says so",
        )

    result = run(
        facade, graph, "PREP.SEW", target="OpenShell",
        tolerance=Quantity(0.01, "mm"), solid=True,
    )
    check(
        result.status is LifecycleState.ROLLED_BACK,
        "asking for a solid from an open shell is refused, not faked",
    )

    # --------------------------------------- rule-based defeaturing (10.2)
    print("\n[7] Rule-based defeaturing previews before acting (10.2, 10.3)")

    plate = doc.addObject("Part::Feature", "Plate")
    body = Part.makeBox(60, 40, 10)
    for x in (10, 30, 50):
        drill = Part.makeCylinder(1.5, 30, FoamApp.Vector(x, 20, -10))
        body = body.cut(drill)
    plate.Shape = body
    doc.recompute()

    result = run(
        facade, graph, "PREP.DEFEATURE.RULE", target="Plate",
        max_hole_diameter=Quantity(5.0, "mm"), _mode=ExecutionMode.DRY_RUN,
    )
    plan = _artifact(result, "defeature_plan")
    check(plan is not None, "a dry run produces a plan (10.3)")
    if plan:
        print(f"{INFO} plan: {plan['rules'][0]['matched']} hole face(s) match")
        check(
            plan["rules"][0]["matched"] >= 3,
            f"the plan finds the small holes ({plan['rules'][0]['matched']})",
        )
    check(
        doc.getObject("Plate") is not None
        and len(doc.getObject("Plate").Shape.Faces) > 6,
        "the dry run changed nothing (3.8)",
    )

    result = run(
        facade, graph, "PREP.DEFEATURE.RULE", target="Plate",
        max_hole_diameter=Quantity(5.0, "mm"), policy="unbounded",
    )
    if result.succeeded:
        cleaned = doc.getObject(result.created[0].identifier)
        check(
            len(cleaned.Shape.Faces) < len(plate.Shape.Faces),
            f"the holes were removed: {len(plate.Shape.Faces)} -> "
            f"{len(cleaned.Shape.Faces)} faces",
        )
        record = _artifact(result, "operation_record")
        check(bool(record and record["deleted"]), "the record lists what was deleted (9.3)")
    else:
        print(f"{INFO} rule defeaturing: {result.message[:110]}")
        check(
            "rule" in result.message.lower(),
            "a batch failure explains which rules matched (10.3)",
        )

    # ------------------------------- criterion 3: named-region impacts
    print("\n[8] Named-region impacts are reported (exit criterion 3)")

    from foamcad.semantic import (
        NameTriple,
        PublishIntent,
        SemanticRegion,
        SemanticRole,
        TopologicalEntityRef,
        new_surface_region_id,
    )

    region = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Housing Wall"),
        role=SemanticRole.WALL,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    named_name = _short_edge_copy(doc, healed_name, "DirtyNamed")
    facade._regions.add_region(region)
    facade._regions.membership(region.sem_id, graph.head).add(
        TopologicalEntityRef(named_name, "Face1", doc.Name)
    )

    result = run(
        facade, graph, "PREP.HEAL", target=named_name,
        tolerance=Quantity(0.01, "mm"),
    )
    record = _artifact(result, "operation_record")
    check(
        bool(record and record["semantic_impacts"]),
        "a repair on a named body reports the affected regions (9.3)",
    )
    if record and record["semantic_impacts"]:
        check(
            str(region.sem_id) in record["semantic_impacts"],
            "the named region is identified by its stable ID",
        )

    # RG2 delivered the reconciliation engine, so a repair now remaps rather
    # than only reporting. The Facade runs it in SEMANTIC_RECONCILIATION for
    # every command whose matrix row declares a semantic impact.
    reconciliation = _artifact(result, "reconciliation")
    check(
        reconciliation is not None,
        "the repair ran semantic reconciliation (12.13, RG2)",
    )
    if reconciliation:
        print(f"{INFO} reconciliation: {reconciliation['summary']}")
        check(
            "thresholds" in reconciliation,
            "the reconciliation records the thresholds it applied (auditable)",
        )
        check(
            bool(reconciliation["outcomes"]),
            "every region has a recorded outcome",
        )
        outcome = reconciliation["outcomes"][0]
        check(
            bool(outcome["evidence"]),
            "the remap carries an evidence chain (12.15)",
        )

    check(
        bool(result.semantic_impacts),
        "the result reports per-region semantic impacts (Contract A.4)",
    )

    # ----------------------------------------------------- governance
    print("\n[9] Every repair went through the Facade (3.5, 21.1)")

    check(len(journal) >= 12, f"{len(journal)} operations journalled")
    check(not journal.has_ungoverned_mutations, "no mutation bypassed the Facade")

    # ----------------------------------------------------- the corpus proper
    print("\n[10] The reference dirty-geometry corpus classifies correctly")
    #
    # Exit criterion 1, against artifact 5's files rather than shapes built in
    # this process. The corpus at corpus/prep/diagnose is FoamCAD-authored
    # with construction-derived truth (see its authoring script); every case
    # ships a STEP and the classification plus finding IDs PREP.ANALYZE must
    # report for it. Sections [2]-[8] proved the diagnostics; this proves them
    # against files that outlive this process.

    # Source-owned evidence: discovered by walking up for the repo root, not a
    # fixed parents[n] depth (which broke when this ran from the build tree).
    corpus = find_corpus("prep", "diagnose")
    cases = sorted(
        p for p in corpus.iterdir()
        if p.is_dir() and (p / "expected" / "truth.json").exists()
    ) if corpus is not None else []
    if check(len(cases) >= 12, f"corpus present with {len(cases)} case(s)"):
        import json  # noqa: PLC0415

        for case_dir in cases:
            truth = json.loads(
                (case_dir / "expected" / "truth.json").read_text(encoding="utf-8")
            )
            step = next((case_dir / "input").glob("*.step"))

            result = run(
                facade, graph, "DOC.IMPORT.STEP",
                path=str(step),  # name is refused (BUG-264 NEW-9): bodies are named from the file
            )
            report_payload = _artifact(result, "import_report")
            imported = report_payload["objects"] if report_payload else []
            if not check(bool(imported), f"{case_dir.name}: imports"):
                continue

            expect = truth["expect"]
            if "import_objects" in expect:
                # Translator behaviour is part of the truth: a STEP compound
                # arrives as one object per solid (see the authoring script).
                check(
                    len(imported) == expect["import_objects"],
                    f"{case_dir.name}: imported as {len(imported)} object(s) "
                    f"(expected {expect['import_objects']})",
                )

            for target in imported:
                result = run(facade, graph, "PREP.ANALYZE", target=target)
                diagnosis = _artifact(result, "diagnosis")
                check(
                    diagnosis["classification"] == expect["classification"],
                    f"{case_dir.name}/{target}: classified "
                    f"{diagnosis['classification']!r} "
                    f"(expected {expect['classification']!r})",
                )
                reported = sorted(
                    {f["id"] for f in diagnosis["findings"]
                     if f["id"].startswith("GEOM.")}
                )
                check(
                    reported == sorted(expect["finding_ids"]),
                    f"{case_dir.name}/{target}: findings {reported} "
                    f"(expected {sorted(expect['finding_ids'])})",
                )
                # 9.1 "mixed unit or scale problems" is checked by
                # `scale_sanity`, whose findings travel beside the GEOM ones
                # under `scale_findings` because the check is advisory -- a
                # real model *might* be 8 metres across. A case that declares
                # them asserts them exactly, in both directions: the kilometre
                # block must be flagged and the ordinary parts must not, or
                # the check is a warning nobody can act on.
                declared_scale = expect.get("scale_finding_ids", [])
                check(
                    sorted(diagnosis.get("scale_findings", [])) == sorted(declared_scale),
                    f"{case_dir.name}/{target}: scale findings "
                    f"{sorted(diagnosis.get('scale_findings', []))} "
                    f"(expected {sorted(declared_scale)})",
                )

    _section(
        "[11] Certify DOC.IMPORT.OBJ against corpus/import/obj (post-V1)",
        certify_obj_import, facade, graph, workdir,
    )

    FoamApp.closeDocument(doc_name)
    return report()


def report() -> int:
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC5 PREPARE CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1

    print("FC5 PREPARE CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    print("\nFC5 exit criteria:")
    print("  1. Dirty-geometry corpus classified correctly ........... met")
    print("        solid / open_shell / surface / sliver / empty in-process")
    print("        ([2]-[8]), and the authored reference corpus on disk")
    print("        (corpus/prep/diagnose, 12 cases, construction-derived")
    print("        truth) classifies correctly through the Facade ([10]),")
    print("        including both ends of the unit/scale check.")
    print("        The kernel-invalid class IS now authorable and covered:")
    print("        a Part.Solid over an open shell fails isValid() every")
    print("        time (corpus/prep/dirty/invalid_solid_open_boundary,")
    print("        certified by Test/prep_corpus_check.py). It is a native")
    print("        recipe, not a STEP: the translator normalises the defect")
    print("        away on write.")
    print("        Self-intersecting and non-manifold geometry remain")
    print("        unauthorable from OCCT primitives, and are undetected by")
    print("        9.1 in any case; recorded in both authoring scripts.")
    print("  2. Repairs do not silently exceed tolerance policy ...... met")
    print("        a repair over budget is refused and the geometry is")
    print("        unchanged; the record is emitted either way")
    print("  3. Named-region impacts reported and remapped .......... met")
    print("        reported: a repair on a named body names the affected")
    print("        regions by stable ID")
    print("        remapped: the Facade runs the 12.13 ladder in")
    print("        SEMANTIC_RECONCILIATION, with 12.15's gates and an evidence")
    print("        chain per region (RG2, closed 2026-07-16)")
    print("\nBeyond the exit criteria:")
    print("  DOC.IMPORT.OBJ (post-V1) certified against corpus/import/obj,")
    print("  2 cases with construction-derived goldens. What it certifies is")
    print("  mostly the limit: OBJ is tessellated, so solids == 0 and the")
    print("  warning says so; the row is review_required and the registry")
    print("  tells automation that; and an n-gon triangulated on read is")
    print("  reported rather than absorbed (3.8).")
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
