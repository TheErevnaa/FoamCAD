# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify the §15.9 query facade against real geometry and real semantics.

§15.9's requirement is a promise to clients:

    Clients must not need to traverse arbitrary FoamCAD internals to build
    their UI or agent context.

`Test/test_query.py` proves the read models behave over stubs. This proves they
are *true*: every model is exercised against a document FoamCAD recomputed, a
region table filled by real Facade commands, and a package a real publish
wrote. A read model that agreed with a stub and disagreed with the kernel would
pass the unit suite and mislead every client.

Six properties are checked over that real state:

    every one of the ten models answers             (§15.9)
    each answer carries its schema version          (§15.9)
    each answer carries document + revision identity (§15.9, §16.2)
    each payload is JSON-serializable                (clients cross processes)
    asking twice returns byte-identical output       (§20.5 determinism)
    asking changes nothing                           (a read is a read)

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/query_facade_check.py
  or: python Distribution/run_checks.py --filter query_facade
"""

from __future__ import annotations

import json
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
    Facade,
    LifecycleState,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.query import (  # noqa: E402
    MODEL_VERSIONS,
    QueryStatus,
    RefusalReason,
    query_facade,
)
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable, new_publication_id  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "     ->"

_failures: list[str] = []
_counter = [0]


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


class _Selection:
    """Stands in for the GUI selection service (Contract 7 keeps it out of App/)."""

    def __init__(self, entries):
        self._entries = list(entries)

    def selection(self):
        return list(self._entries)


def main() -> int:
    print("=" * 72)
    print("FoamCAD query facade check (§15.9 read models)")
    print(
        f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
        f"{'.'.join(FoamApp.Version()[0:3])}"
    )
    print("=" * 72)

    # A real cut model: an enclosure with an obstacle removed. Chosen because
    # its operands stay in the document with live shapes, so `top_level` is a
    # fact the inventory must get right rather than a formality.
    doc = FoamApp.newDocument("queryfacade")
    block = doc.addObject("Part::Box", "Block")
    block.Length, block.Width, block.Height = 100.0, 60.0, 40.0
    tool = doc.addObject("Part::Cylinder", "Tool")
    tool.Radius, tool.Height = 8.0, 60.0
    tool.Placement.Base = FoamApp.Vector(50.0, 30.0, -10.0)
    cut = doc.addObject("Part::Cut", "Domain")
    cut.Base, cut.Tool = block, tool
    doc.recompute()

    regions = RegionTable()
    graph = RevisionGraph(root_actor="user")
    journal = OperationJournal()
    facade = Facade(
        graph=graph,
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=journal,
        document=doc,
    )
    register_naming(facade)
    register_publish(facade)

    def run(command_id, **params):
        _counter[0] += 1
        return facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key=f"queryfacade-{_counter[0]}",
                params=params,
            )
        )

    faces = [f"Domain.Face{i}" for i in range(1, len(cut.Shape.Faces) + 1)]
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
    run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Domain"])

    queries = query_facade(
        facade,
        providers={
            "selection": _Selection([f"{doc.Name}#Domain.Face1", f"{doc.Name}#Domain"]),
        },
    )

    def answer(query_id, **params):
        result = queries.ask(query_id, **params)
        if result.status is not QueryStatus.ANSWERED:
            reason = result.refusal.reason.value if result.refusal else "-"
            check(False, f"{query_id} answered (got {result.status.value}/{reason}: {result.message})")
            return {}
        return result.payload

    # ------------------------------------------------------------------
    print("\n[1] All ten §15.9 read models are registered and reachable")

    check(len(queries) == 10, f"{len(queries)}/10 queries registered")
    check(len(MODEL_VERSIONS) == 10, f"{len(MODEL_VERSIONS)}/10 models versioned")

    catalog = queries.catalog()
    available = [row["query_id"] for row in catalog["queries"] if row["available"]]
    check(
        len(available) == 10,
        f"{len(available)}/10 available with a document, a graph and a selection service",
    )
    check(
        catalog["read_models"]["envelope"]["document_bound"],
        "the catalogue reports the document binding (§15.6: discover, do not hardcode)",
    )
    gaps = queries.capability_gaps()
    print(f"{INFO} capability-matrix gap: {len(gaps)} QUERY.* row(s) missing (§6.8)")
    # Derived, not hard-coded at 11. The eleven QUERY.* rows have since been
    # added to the matrix, so the honest gap is now zero -- and an assertion
    # that the gap is 11 would fail because the gap CLOSED. What §3.10 actually
    # requires is that whatever gap exists is reported rather than hidden, so
    # compare against the registry.
    matrix = CapabilityRegistry.from_csv()
    expected = sorted(q for q in queries.query_ids() if q not in matrix)
    check(
        sorted(gaps) == expected,
        f"the capability-matrix gap is reported exactly ({len(gaps)} row(s)), "
        f"never assumed certified (§3.10)",
    )

    # ------------------------------------------------------------------
    print("\n[2] Document inventory reflects the real document (§15.9.1)")

    inventory = answer("QUERY.DOCUMENT_INVENTORY")
    names = [row["name"] for row in inventory["objects"]]
    check(names == ["Block", "Domain", "Tool"], f"every object is listed and sorted {names}")
    check(
        inventory["top_level"] == ["Domain"],
        f"the Boolean's operands are not top-level {inventory['top_level']}",
    )
    domain = next(r for r in inventory["objects"] if r["name"] == "Domain")
    check(
        domain["depends_on"] == ["Block", "Tool"],
        "the dependency edges match FoamCAD's own OutList",
    )
    check(
        domain["face_count"] == len(cut.Shape.Faces) and domain["face_count"] > 6,
        f"the cut's face count is read from the kernel ({domain['face_count']})",
    )
    check(
        abs(domain["volume_mm3"] - cut.Shape.Volume) < 1e-6,
        "the volume agrees with the shape it was read from",
    )
    check(
        abs(domain["bounding_box"]["x_length"] - 100.0) < 1e-6,
        "the bounding box is real geometry, not a placeholder",
    )
    check(
        len(domain["regions"]) >= 2,
        f"the object is linked to its semantic regions ({len(domain['regions'])})",
    )

    # ------------------------------------------------------------------
    print("\n[3] Geometry properties measure real faces (§15.9.2)")

    properties = answer("QUERY.GEOMETRY_PROPERTIES", target="Domain")
    check(
        len(properties["faces"]) == len(cut.Shape.Faces),
        f"every face is described ({len(properties['faces'])})",
    )
    check(
        "Plane" in properties["surface_types"] and "Cylinder" in properties["surface_types"],
        f"analytic surface types come from the kernel {properties['surface_types']}",
    )
    first = properties["faces"][0]
    check(
        abs(first["area_mm2"] - cut.Shape.Faces[0].Area) < 1e-6,
        "a face area matches OCCT's own measurement",
    )
    check(first["normal"] is not None, "an outward normal is resolved for a planar face")

    face_properties = answer("QUERY.GEOMETRY_PROPERTIES", target=f"{doc.Name}#Domain.Face1")
    check(
        face_properties.get("face", {}).get("reference") == "Face1",
        "a subelement reference resolves to that one face",
    )
    check(
        bool(face_properties["regions"]),
        f"and reports the region that claims it {face_properties['regions']}",
    )
    missing = queries.ask("QUERY.GEOMETRY_PROPERTIES", target="Nonexistent")
    check(
        missing.status is QueryStatus.REFUSED
        and missing.refusal.reason is RefusalReason.NOT_FOUND,
        "an unknown object is refused NOT_FOUND, not answered emptily",
    )

    # ------------------------------------------------------------------
    print("\n[4] Semantic regions and membership, per revision (§15.9.4, §12.18)")

    semantics = answer("QUERY.SEMANTIC_REGIONS")
    check(semantics["counts"]["regions"] == 3, f"three regions {semantics['counts']}")
    inlet = next(r for r in semantics["regions"] if r["display_name"] == "Inlet")
    check(inlet["role"] == "inlet" and inlet["critical"], "the inlet is critical (§12.15)")
    check(inlet["member_count"] == 1, "and owns exactly the face it was given")
    check(
        semantics["counts"]["members"] == len(cut.Shape.Faces) + 1,
        f"every face plus the volume is a member ({semantics['counts']['members']})",
    )
    check(
        semantics["export_names"] == sorted(semantics["export_names"]),
        "export names are reported in a stable order",
    )
    check(
        all(r["membership_status"] == "current" for r in semantics["regions"]),
        "membership is current for the head revision",
    )

    # ------------------------------------------------------------------
    print("\n[5] Current selection is resolved against document and regions (§15.9.3)")

    selection = answer("QUERY.CURRENT_SELECTION")
    check(selection["counts"]["entries"] == 2, "both selected entities are resolved")
    check(selection["counts"]["faces"] == 1, "the face is classified as a face")
    check(
        all(entry["exists"] for entry in selection["entries"]),
        "both resolve to objects that are in the document",
    )
    check(
        all(entry["regions"] for entry in selection["entries"]),
        "and each carries the region(s) that claim it -- the join §15.9 removes",
    )
    check(queries.ask("QUERY.CURRENT_SELECTION", actor=Actor.AGENT).answered,
          "an agent attached to the session may read its selection (BUG-2825)")

    # ------------------------------------------------------------------
    print("\n[6] Dependencies and stale state track the real document (§15.9.5, §3.11)")

    dependencies = answer("QUERY.DEPENDENCIES")
    check(len(dependencies["chain"]) == 9, "the whole §3.11 chain is reported")
    check(
        dependencies["artifacts"]["semantic_memberships"] == "CURRENT",
        "memberships are current on a fully named model",
    )
    check(
        dependencies["artifacts"]["mesh_revision"] != "CURRENT",
        "everything downstream stays stale until something reports otherwise (§3.14)",
    )
    check(
        not dependencies["evidence"]["touched_objects"],
        "a recomputed document has no touched features",
    )

    block.Length = 150.0
    doc.recompute()
    block.touch()
    touched = answer("QUERY.DEPENDENCIES")
    check(
        bool(touched["evidence"]["touched_objects"]),
        f"a touched feature is visible {touched['evidence']['touched_objects']}",
    )
    check(
        touched["artifacts"]["evaluated_geometry"] != "CURRENT",
        "and it makes evaluated geometry stale rather than silently current",
    )
    doc.recompute()

    # ------------------------------------------------------------------
    print("\n[7] Validation agrees with the gate that refuses a package (§15.9.6)")

    validation = answer("QUERY.VALIDATION")
    report = facade.validation(graph.head)
    check(
        validation["publishable"] == report.is_publishable,
        f"the query and the Facade gate agree ({validation['publishable']})",
    )
    check(
        validation["counts"]["findings"] == len(report.findings),
        "and report the same number of findings -- no friendlier read-side copy",
    )
    check(
        "VOLUME.NO_FLUID_VOLUME" in validation["gates_not_run"],
        "the gates that did not run are named rather than implied to have passed",
    )

    # ------------------------------------------------------------------
    print("\n[8] Capability discovery is honest about this runtime (§15.9.7, §3.10)")

    registry = CapabilityRegistry.from_csv()
    capabilities = answer("QUERY.CAPABILITIES")
    check(
        capabilities["counts"]["matrix_total"] == len(registry),
        f"every matrix row is discoverable ({capabilities['counts']['matrix_total']})",
    )
    check(
        "SEM.SURFACE.CREATE" in capabilities["bound_operations"]
        and "PUB.PUBLISH_PACKAGE" in capabilities["bound_operations"],
        "the operations this Facade actually registered are named",
    )
    inherited = answer("QUERY.CAPABILITIES", release_class="inherited")
    check(
        inherited["capabilities"] and not any(
            row["certified"] for row in inherited["capabilities"]
        ),
        "inherited availability is never presented as certification (§3.10)",
    )

    # ------------------------------------------------------------------
    print("\n[9] Revision comparison sees what a real command changed (§15.9.8)")

    before_head = graph.head
    result = run("SEM.RENAME.DISPLAY", region=inlet["sem_id"], name="Inlet A")
    check(
        result.status in (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW),
        f"a naming command advanced the revision ({result.status.value})",
    )
    comparison = answer(
        "QUERY.REVISION_COMPARISON", left=str(before_head), right=str(graph.head)
    )
    check(
        comparison["relationship"]["left_is_ancestor_of_right"],
        "the ancestry relationship is reported from the real graph",
    )
    check(
        comparison["relationship"]["common_ancestor"] == str(before_head),
        "and the common ancestor is the revision the command built on",
    )
    check(
        not comparison["regions"]["added"] and not comparison["regions"]["removed"],
        "a display rename adds and removes no region (§12.2: the ID does not move)",
    )
    renamed = answer("QUERY.SEMANTIC_REGIONS")
    check(
        any(r["display_name"] == "Inlet A" and r["sem_id"] == inlet["sem_id"]
            for r in renamed["regions"]),
        "the region kept its stable ID across the rename (§12.18)",
    )

    # ------------------------------------------------------------------
    print("\n[10] Publication status over a real package (§15.9.9)")

    out = Path(tempfile.mkdtemp(prefix="foamcad_query_"))
    published = run("PUB.PUBLISH_PACKAGE", output_dir=str(out))
    check(published.succeeded, f"a real package publishes ({published.status.value})")
    manifest_path = out / "manifest.json"
    check(manifest_path.exists(), "and a manifest was written")

    readiness = answer("QUERY.PUBLICATION_STATUS")
    check(
        readiness["readiness"]["gates_clear"],
        "publication status reports the head as gate-clear",
    )
    check(
        readiness["readiness"]["has_published_regions"],
        "and knows the model has regions marked for publication",
    )

    # §16.5: publication atomically binds an immutable revision to a package.
    head = graph.get(graph.head)
    publication_id = new_publication_id()
    head.bind_publication(publication_id)
    bound = answer("QUERY.PUBLICATION_STATUS")
    check(
        bound["counts"]["publications"] == 1,
        f"a bound publication is reported ({bound['counts']['publications']})",
    )
    check(
        bound["latest_publication"]["publication_id"] == str(publication_id),
        "with the publication ID the revision was bound to",
    )

    # ------------------------------------------------------------------
    print("\n[11] Job status reports the work that actually ran (§15.9.11, §21.1)")

    jobs = answer("QUERY.JOB_STATUS")
    check(
        jobs["counts"]["journal_entries"] == len(journal),
        f"every journal entry is accounted for ({jobs['counts']['journal_entries']})",
    )
    check(
        "SEM.SURFACE.CREATE" in jobs["journal"]["by_command"]
        and "PUB.PUBLISH_PACKAGE" in jobs["journal"]["by_command"],
        "the commands this session ran are named",
    )
    check(
        not jobs["journal"]["external_mutations"],
        "and nothing ungoverned reached the document through the Facade",
    )
    supervised = query_facade(
        facade,
        providers={"jobs": [{"job_id": "j1", "ok": True, "atomic": True, "committed": 4}]},
    )
    supervised_payload = supervised.ask("QUERY.JOB_STATUS").payload
    check(
        supervised_payload["counts"]["jobs"] == 1
        and supervised_payload["jobs"][0]["ok"],
        "a bound job service is reported alongside the journal",
    )

    # ------------------------------------------------------------------
    print("\n[12] Every model is versioned, provenanced, serializable, and pure")

    def params_for(query_id):
        if query_id == "QUERY.GEOMETRY_PROPERTIES":
            return {"target": "Domain"}
        if query_id == "QUERY.REVISION_COMPARISON":
            return {"left": str(before_head), "right": str(graph.head)}
        return {}

    answered = 0
    versioned = 0
    provenanced = 0
    serializable = 0
    deterministic = 0
    for query_id in queries.query_ids():
        result = queries.ask(query_id, **params_for(query_id))
        if result.status is not QueryStatus.ANSWERED:
            print(f"{INFO} {query_id}: {result.message}")
            continue
        answered += 1
        if result.model_version >= 1 and result.payload.get("model_version") == result.model_version:
            versioned += 1
        provenance = result.provenance
        if provenance and provenance.head_revision == str(graph.head) and (
            provenance.document == doc.Name or query_id == "QUERY.CAPABILITIES"
        ):
            provenanced += 1
        try:
            first = json.dumps(result.to_dict(), sort_keys=True)
            serializable += 1
        except (TypeError, ValueError) as exc:
            print(f"{INFO} {query_id} is not serializable: {exc}")
            continue
        second = json.dumps(
            queries.ask(query_id, **params_for(query_id)).to_dict(), sort_keys=True
        )
        if first == second:
            deterministic += 1

    total = len(queries)
    check(answered == total, f"{answered}/{total} models answered against real state")
    check(versioned == answered, f"{versioned}/{answered} carry a schema version (§15.9)")
    check(
        provenanced == answered,
        f"{provenanced}/{answered} carry document and revision provenance (§16.2)",
    )
    check(
        serializable == answered,
        f"{serializable}/{answered} payloads are JSON-serializable",
    )
    check(
        deterministic == answered,
        f"{deterministic}/{answered} are byte-identical when asked twice (§20.5)",
    )

    # Purity, measured over the real product state rather than asserted.
    objects_before = len(doc.Objects)
    regions_before = {str(k): len(v.members) for k, v in regions.memberships.items()}
    graph_before = (len(graph), graph.head)
    journal_before = len(journal)
    for query_id in queries.query_ids():
        queries.ask(query_id, **params_for(query_id))
    check(len(doc.Objects) == objects_before, "no query changed the document")
    check(
        {str(k): len(v.members) for k, v in regions.memberships.items()} == regions_before,
        "no query changed the region table (not even by asking for a membership)",
    )
    check(
        (len(graph), graph.head) == graph_before, "no query changed the revision graph"
    )
    check(len(journal) == journal_before, "no query appended to the operation journal")

    # ------------------------------------------------------------------
    print("\n" + "=" * 72)
    if _failures:
        print(f"QUERY FACADE CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        FoamApp.closeDocument(doc.Name)
        return 1
    print("QUERY FACADE CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    print("\n§15.9 read models: 10 of 10 implemented, versioned, and exercised")
    print("  1 document inventory        7  capability discovery")
    print("  2 geometry properties       8  revision comparison")
    print("  3 current selection         9  publication status")
    print("  4 semantic regions         10  job status")
    print("  5 dependencies/stale")
    print("  6 validation")
    print("\nOpen: the eleven QUERY.* operations have no Capability Assurance")
    print("Matrix rows (§6.8). Permission is governed by the query specs until")
    print("they land; `capability_gaps()` reports the gap at run time.")
    FoamApp.closeDocument(doc.Name)
    return 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
