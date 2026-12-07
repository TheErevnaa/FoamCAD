# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify the §15.9 query facade against the corpus/query/* goldens.

The Capability Assurance Matrix requires every V1 `certification_corpus` path to
exist AND be exercised. The ten QUERY.* rows point here:

  corpus/query/inventory     -> QUERY.DOCUMENT_INVENTORY
  corpus/query/geometry      -> QUERY.GEOMETRY_PROPERTIES
  corpus/query/selection     -> QUERY.CURRENT_SELECTION
  corpus/query/semantics     -> QUERY.SEMANTIC_REGIONS
  corpus/query/dependencies  -> QUERY.DEPENDENCIES
  corpus/query/validation    -> QUERY.VALIDATION
  corpus/query/capabilities  -> QUERY.CAPABILITIES
  corpus/query/revisions     -> QUERY.REVISION_COMPARISON
  corpus/query/publication   -> QUERY.PUBLICATION_STATUS
  corpus/query/jobs          -> QUERY.JOB_STATUS

`Test/query_facade_check.py` proves the ten models answer over real state.
This proves they answer *correctly*: every expectation was computed by
`corpus/query/authoring/author_cases.py` from the fixture's own dimensions and
from the commands this check issues, never read back from the model under test.
A 100x60x40 box has volume 240000 mm3 by arithmetic; three naming commands
create three regions by counting; a cut consumes two operands, so one of three
objects is top-level. The read model is judged against those, not against
itself.

A read model is not certified by returning data. Four further properties are
what make one trustworthy, and section 12 checks all four over every case:

    it states its schema version, and the version the corpus pinned  (§15.9)
    it states which document and which revision it read              (§16.2)
    it answers identically when asked twice                          (§20.5)
    it changes nothing -- document, regions, graph, journal          (§15.9)

Purity gets its own section (13) because the interesting form of it is not an
accident anyone would make. `RegionTable.membership()` is get-or-create: asking
it "which faces does this region own in this revision?" answers by *making* the
answer exist. `read_models` therefore reads `memberships` directly and never
calls it. Section 13 proves that positively -- a region with no membership row
still has none after all ten models have run -- and then calls
`membership()` itself to show the side effect is real and was avoided rather
than absent.

Not certified here, and why:

  * QUERY.CURRENT_SELECTION is exercised through an *injected* provider, which
    is the only form available headless -- the matrix row says `headless=n/a`
    for exactly this reason. What is certified is the resolution the model
    performs over whatever the provider supplies (object, kind, existence, the
    regions that claim it) and its refusal when no provider is bound. The real
    Gui.Selection service is NOT exercised; `corpus/query/selection` carries
    that limitation in its cases.
  * The matrix row says `automation_safe` and the matrix wins, so with a
    provider bound every actor is answered (BUG-2825: an attached agent reads
    the person's selection) -- see `selection/an_attached_agent_may_read_the_selection`.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/query_corpus_check.py
  or: python Distribution/run_checks.py --filter query
"""

from __future__ import annotations

import csv
import json
import math
import sys
from collections import Counter
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.query import MODEL_VERSIONS, QueryStatus, query_facade  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    NameTriple,
    RegionTable,
    SemanticRegion,
    new_publication_id,
    new_surface_region_id,
)
from foamcad.semantic.ids import new_revision_id  # noqa: E402

INFO = "     ->"
_failures: list[str] = []
_counter = [0]

#: The ten families, in §15.9's order, and the operation each certifies.
#: Written here rather than derived from the corpus so a family that silently
#: stopped being authored is a failure rather than a shorter loop.
FAMILIES = (
    ("inventory", "QUERY.DOCUMENT_INVENTORY"),
    ("geometry", "QUERY.GEOMETRY_PROPERTIES"),
    ("selection", "QUERY.CURRENT_SELECTION"),
    ("semantics", "QUERY.SEMANTIC_REGIONS"),
    ("dependencies", "QUERY.DEPENDENCIES"),
    ("validation", "QUERY.VALIDATION"),
    ("capabilities", "QUERY.CAPABILITIES"),
    ("revisions", "QUERY.REVISION_COMPARISON"),
    ("publication", "QUERY.PUBLICATION_STATUS"),
    ("jobs", "QUERY.JOB_STATUS"),
)

#: The Capability Assurance Matrix, read as a file. `QUERY.CAPABILITIES` is
#: checked against this rather than against the registry object it is itself
#: built from: a model compared with its own source cannot disagree with it.
_MATRIX_CSV = _HERE / "Resources" / "capability-assurance-matrix.csv"


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


# -- comparison --------------------------------------------------------------


def _close(got, want, tol):
    """Compare one observed value with its golden.

    Numbers are compared relatively against the corpus's own
    `tolerance_basis.derived_tol_rel`, because the goldens are closed forms and
    the only error being tolerated is OCCT's last bits. Everything else --
    counts, names, orderings, booleans -- is compared exactly, because there is
    no such thing as approximately six faces.
    """
    if isinstance(got, bool) or isinstance(want, bool):
        return got == want
    if isinstance(got, (int, float)) and isinstance(want, (int, float)):
        if want == 0:
            return abs(got) <= tol
        return abs(got - want) / abs(want) <= tol
    if isinstance(got, list) and isinstance(want, list):
        return len(got) == len(want) and all(_close(g, w, tol) for g, w in zip(got, want))
    return got == want


# -- fixtures ----------------------------------------------------------------


class Ctx:
    """One document, one wired Facade, one query facade builder.

    Built from the fixture the *corpus* declares, so the dimensions every
    golden was computed from and the dimensions the check models are literally
    the same numbers.
    """

    def __init__(self, fixture: dict):
        _counter[0] += 1
        self.fixture = fixture
        self.doc = FoamApp.newDocument(f"qcorpus{_counter[0]}")
        base = fixture["base"] if fixture["type"] == "cut" else fixture
        self.length = float(base["length"])
        self.width = float(base["width"])
        self.height = float(base["height"])

        block = self.doc.addObject("Part::Box", "Block")
        block.Length, block.Width, block.Height = self.length, self.width, self.height
        self.target_name = "Block"
        self.hole_radius = None
        if fixture["type"] == "cut":
            spec = fixture["tool"]
            self.hole_radius = float(spec["radius"])
            tool = self.doc.addObject("Part::Cylinder", "Tool")
            tool.Radius, tool.Height = self.hole_radius, float(spec["height"])
            tool.Placement.Base = FoamApp.Vector(*[float(c) for c in spec["position"]])
            cut = self.doc.addObject("Part::Cut", "Domain")
            cut.Base, cut.Tool = block, tool
            self.target_name = "Domain"
        self.doc.recompute()

        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.journal = OperationJournal()
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=self.journal,
            document=self.doc,
        )
        self.registered = sorted(
            set(register_naming(self.facade)) | set(register_publish(self.facade))
        )
        self.root = self.graph.head
        shape = self.doc.getObject(self.target_name).Shape
        self.faces = [f"{self.target_name}.Face{i}" for i in range(1, len(shape.Faces) + 1)]

    # -- driving ---------------------------------------------------------

    def run(self, command_id, **params):
        _counter[0] += 1
        return self.facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"qcorpus-{_counter[0]}",
                params=params,
            )
        )

    def queries(self, **providers):
        return query_facade(self.facade, providers=providers or None)

    def payload(self, query_id, *, queries=None, **params):
        result = (queries or self.queries()).ask(query_id, **params)
        if result.status is not QueryStatus.ANSWERED:
            reason = result.refusal.reason.value if result.refusal else "-"
            print(f"{INFO} {query_id} unexpectedly {result.status.value}/{reason}: {result.message}")
            return {}
        return result.payload

    # -- naming ----------------------------------------------------------

    def name_fully(self):
        """Inlet (one face), Walls (the rest), Air (the solid). Three regions.

        The partition §12.16 asks for: every face assigned exactly once, one
        fluid volume. Member count is therefore len(faces) + 1 by construction.
        """
        self.run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[self.faces[0]])
        self.run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=self.faces[1:])
        self.run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=[self.target_name])

    def name_surfaces_only(self):
        """Inlet and Walls, no volume region. Two regions."""
        self.run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[self.faces[0]])
        self.run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=self.faces[1:])

    def region(self, display_name):
        return next(r for r in self.regions.regions.values() if r.display_name == display_name)

    def membership_keys(self):
        return sorted((str(a), str(b)) for a, b in self.regions.memberships)

    def close(self):
        FoamApp.closeDocument(self.doc.Name)

    # -- construction-derived geometry -----------------------------------

    def normal_derived_area(self, normal):
        """The area a planar box face must have, given the axis it faces.

        A face whose normal points along x is bounded by the other two
        dimensions. This is arithmetic on the fixture, which is what lets a
        face's measured area be judged without knowing which face OCCT decided
        to call Face1.
        """
        if normal is None:
            return None
        axis = max(range(3), key=lambda i: abs(normal[i]))
        return (
            self.width * self.height,
            self.length * self.height,
            self.length * self.width,
        )[axis]

    @property
    def pierced_face_area(self):
        """The largest box face, less the disc the hole removed from it."""
        return self.length * self.width - math.pi * self.hole_radius**2


# -- scenarios ---------------------------------------------------------------
#
# Each returns a dict of *observed* values. The goldens live in the corpus.


def _bbox_lengths(box):
    return [box["x_length"], box["y_length"], box["z_length"]]


# -- 1. document inventory ---------------------------------------------------


def sc_inventory_bare_box(ctx):
    inv = ctx.payload("QUERY.DOCUMENT_INVENTORY")
    row = inv["objects"][0]
    return {
        "names": [r["name"] for r in inv["objects"]],
        "top_level": inv["top_level"],
        "objects": inv["counts"]["objects"],
        "top_level_count": inv["counts"]["top_level"],
        "with_shape": inv["counts"]["with_shape"],
        "solids": inv["counts"]["solids"],
        "faces": inv["counts"]["faces"],
        "named": inv["counts"]["named"],
        "touched": inv["counts"]["touched"],
        "invalid": inv["counts"]["invalid"],
        "by_type": inv["by_type"],
        "shape_type": row["shape_type"],
        "edge_count": row["edge_count"],
        "vertex_count": row["vertex_count"],
        "volume_mm3": row["volume_mm3"],
        "area_mm2": row["area_mm2"],
        "bbox_lengths": _bbox_lengths(row["bounding_box"]),
        "center_of_mass": row["center_of_mass"],
        "document_transient": inv["document"]["transient"],
        "is_valid": row["is_valid"],
    }


def sc_inventory_cut_domain(ctx):
    inv = ctx.payload("QUERY.DOCUMENT_INVENTORY")
    rows = {r["name"]: r for r in inv["objects"]}
    domain = rows["Domain"]
    return {
        "names": [r["name"] for r in inv["objects"]],
        "top_level": inv["top_level"],
        "objects": inv["counts"]["objects"],
        "top_level_count": inv["counts"]["top_level"],
        "with_shape": inv["counts"]["with_shape"],
        "solids": inv["counts"]["solids"],
        "faces": inv["counts"]["faces"],
        "by_type": inv["by_type"],
        "domain_depends_on": domain["depends_on"],
        "domain_used_by": domain["used_by"],
        "block_used_by": rows["Block"]["used_by"],
        "block_depends_on": rows["Block"]["depends_on"],
        "block_is_top_level": rows["Block"]["is_top_level"],
        "tool_is_top_level": rows["Tool"]["is_top_level"],
        "domain_face_count": domain["face_count"],
        "domain_volume_mm3": domain["volume_mm3"],
        "domain_area_mm2": domain["area_mm2"],
        "domain_bbox_lengths": _bbox_lengths(domain["bounding_box"]),
    }


def sc_inventory_named_domain(ctx):
    ctx.name_fully()
    inv = ctx.payload("QUERY.DOCUMENT_INVENTORY")
    rows = {r["name"]: r for r in inv["objects"]}
    domain = rows["Domain"]["regions"]
    return {
        "objects": inv["counts"]["objects"],
        "top_level": inv["top_level"],
        "named": inv["counts"]["named"],
        "domain_region_count": len(domain),
        "block_regions": rows["Block"]["regions"],
        "tool_regions": rows["Tool"]["regions"],
        "domain_regions_sorted": domain == sorted(domain),
    }


# -- 2. geometry properties --------------------------------------------------


def sc_geometry_box_object(ctx):
    geo = ctx.payload("QUERY.GEOMETRY_PROPERTIES", target="Block")
    shape = geo["shape"]
    faces = geo["faces"]
    placement = geo["object"]["placement"]
    return {
        "face_count": shape["face_count"],
        "surface_types": geo["surface_types"],
        "volume_mm3": shape["volume_mm3"],
        "area_mm2": shape["area_mm2"],
        "face_areas": sorted(f["area_mm2"] for f in faces),
        "solid_count": shape["solid_count"],
        "shell_count": shape["shell_count"],
        "edge_count": shape["edge_count"],
        "vertex_count": shape["vertex_count"],
        "shape_type": shape["shape_type"],
        "center_of_mass": shape["center_of_mass"],
        "bbox_lengths": _bbox_lengths(shape["bounding_box"]),
        "every_face_area_matches_its_normal": all(
            _close(f["area_mm2"], ctx.normal_derived_area(f["normal"]), 1.0e-9)
            for f in faces
        ),
        "is_closed": shape["is_closed"],
        "is_valid_shape": shape["is_valid_shape"],
        "subelement": geo["subelement"],
        "no_internal_faces": not any(f["is_internal"] for f in faces),
        "placement_position": placement["position"],
        "placement_angle_deg": placement["angle_deg"],
    }


def sc_geometry_box_face(ctx):
    geo = ctx.payload("QUERY.GEOMETRY_PROPERTIES", target="Block.Face1")
    face = geo["face"]
    return {
        "faces_returned": len(geo["faces"]),
        "reference": face["reference"],
        "surface_type": face["surface_type"],
        "subelement": geo["subelement"],
        "is_internal": face["is_internal"],
        "radius": face["radius"],
        "area_matches_normal_derived_area": _close(
            face["area_mm2"], ctx.normal_derived_area(face["normal"]), 1.0e-9
        ),
        # The per-face answer narrows; the object-level histogram must not.
        "surface_types_cover_whole_object": (
            sum(geo["surface_types"].values()) == geo["shape"]["face_count"]
        ),
        "regions": geo["regions"],
    }


def sc_geometry_cut_object(ctx):
    geo = ctx.payload("QUERY.GEOMETRY_PROPERTIES", target="Domain")
    shape = geo["shape"]
    faces = geo["faces"]
    tol = 1.0e-9
    cylinders = [f for f in faces if f["surface_type"] == "Cylinder"]
    planes = [f for f in faces if f["surface_type"] == "Plane"]
    plane_areas = sorted(f["area_mm2"] for f in planes)
    pierced = [f for f in planes if _close(f["area_mm2"], ctx.pierced_face_area, tol)]
    return {
        "face_count": shape["face_count"],
        "surface_types": geo["surface_types"],
        "volume_mm3": shape["volume_mm3"],
        "area_mm2": shape["area_mm2"],
        "cylinder_radius": cylinders[0]["radius"] if cylinders else None,
        "cylinder_area_mm2": cylinders[0]["area_mm2"] if cylinders else None,
        "cylinder_is_internal": bool(cylinders and cylinders[0]["is_internal"]),
        "cylinder_centroid": cylinders[0]["centroid"] if cylinders else None,
        "plane_face_areas": plane_areas,
        "pierced_face_count": len(pierced),
        "pierced_face_area_mm2": max(plane_areas) if plane_areas else None,
        "internal_face_count": sum(1 for f in faces if f["is_internal"]),
        "solid_count": shape["solid_count"],
        "edge_count": shape["edge_count"],
        "vertex_count": shape["vertex_count"],
        "bbox_lengths": _bbox_lengths(shape["bounding_box"]),
    }


def sc_geometry_refusals(ctx):
    queries = ctx.queries()
    unknown = queries.ask("QUERY.GEOMETRY_PROPERTIES", target="Nonexistent")
    subelement = queries.ask("QUERY.GEOMETRY_PROPERTIES", target="Block.Face99")
    empty = queries.ask("QUERY.GEOMETRY_PROPERTIES", target="")
    return {
        "unknown_object_reason": unknown.refusal.reason.value if unknown.refusal else None,
        "unknown_subelement_reason": (
            subelement.refusal.reason.value if subelement.refusal else None
        ),
        "empty_target_reason": empty.refusal.reason.value if empty.refusal else None,
        "unknown_object_answered": unknown.answered,
        "unknown_subelement_answered": subelement.answered,
        "empty_target_answered": empty.answered,
        # The remedy for "no such object" must name the objects there are.
        "remedy_names_the_alternatives": bool(
            unknown.refusal and "Block" in unknown.refusal.remedy
        ),
    }


# -- 3. current selection ----------------------------------------------------


def sc_selection_resolved(ctx):
    ctx.name_fully()
    # Supplied deliberately out of order: the payload must sort by
    # (object, subelement, reference), not by whatever the provider hands over.
    supplied = ["Ghost.Face1", f"{ctx.doc.Name}#Domain", "Domain.Face1"]
    sel = ctx.payload("QUERY.CURRENT_SELECTION", queries=ctx.queries(selection=supplied))
    entries = sel["entries"]
    by_key = {(e["object"], e["subelement"]): e for e in entries}
    ghost = by_key.get(("Ghost", "Face1"), {})
    return {
        "entries": sel["counts"]["entries"],
        "objects": sel["counts"]["objects"],
        "faces": sel["counts"]["faces"],
        "edges": sel["counts"]["edges"],
        "vertices": sel["counts"]["vertices"],
        "unresolved": sel["counts"]["unresolved"],
        "named": sel["counts"]["named"],
        "order": [[e["object"], e["subelement"]] for e in entries],
        "face_entry_region_count": len(by_key[("Domain", "Face1")]["regions"]),
        "object_entry_region_count": len(by_key[("Domain", "")]["regions"]),
        "ghost_exists": bool(ghost.get("exists")),
        "ghost_regions": ghost.get("regions", []),
    }


def sc_selection_unresolved(ctx):
    ctx.name_fully()
    sel = ctx.payload("QUERY.CURRENT_SELECTION", queries=ctx.queries(selection=["Ghost.Face1"]))
    entry = sel["entries"][0]
    return {
        "entries": sel["counts"]["entries"],
        "unresolved": sel["counts"]["unresolved"],
        "exists": entry["exists"],
        "regions": entry["regions"],
        "kind": entry["kind"],
        "object": entry["object"],
        "named": sel["counts"]["named"],
    }


def sc_selection_actors(ctx):
    ctx.name_fully()
    queries = ctx.queries(selection=[f"{ctx.doc.Name}#Domain"])
    seen = {}
    for actor in (Actor.USER, Actor.CLI, Actor.STUDY, Actor.AGENT, Actor.WORKER):
        seen[actor.value] = queries.ask("QUERY.CURRENT_SELECTION", actor=actor)
    observed = {f"{name}_answered": r.answered for name, r in seen.items()}
    for name, r in seen.items():
        if not r.answered:
            observed[f"{name}_reason"] = r.refusal.reason.value if r.refusal else None
    observed["every_actor_is_answered"] = all(r.answered for r in seen.values())
    return observed


def sc_selection_no_provider(ctx):
    ctx.name_fully()
    result = ctx.queries().ask("QUERY.CURRENT_SELECTION")
    return {
        "answered": result.answered,
        "reason": result.refusal.reason.value if result.refusal else None,
        "remedy_nonempty": bool(result.refusal and result.refusal.remedy),
        # Not "zero entries selected" -- no answer at all.
        "entries_absent": "entries" not in (result.payload or {}),
    }


# -- 4. semantic regions -----------------------------------------------------


def sc_semantics_named_domain(ctx):
    ctx.name_fully()
    sem = ctx.payload("QUERY.SEMANTIC_REGIONS")
    rows = {r["display_name"]: r for r in sem["regions"]}
    return {
        "regions": sem["counts"]["regions"],
        "published": sem["counts"]["published"],
        "critical": sem["counts"]["critical"],
        "locked": sem["counts"]["locked"],
        "empty": sem["counts"]["empty"],
        "members": sem["counts"]["members"],
        "table_total": sem["counts"]["table_total"],
        "by_kind": sem["by_kind"],
        "by_role": sem["by_role"],
        "by_membership_status": sem["by_membership_status"],
        "by_review_state": sem["by_review_state"],
        "export_names": sem["export_names"],
        "pending_review": sem["pending_review"],
        "order": [[r["kind"], r["display_name"]] for r in sem["regions"]],
        "inlet_member_count": rows["Inlet"]["member_count"],
        "inlet_critical": rows["Inlet"]["critical"],
        "inlet_total_area_mm2": rows["Inlet"]["total_area_mm2"],
        "walls_member_count": rows["Walls"]["member_count"],
        "air_member_count": rows["Air"]["member_count"],
        "members_are_sorted": all(
            r["members"] == sorted(r["members"]) for r in sem["regions"]
        ),
    }


def sc_semantics_root_revision(ctx):
    ctx.name_fully()
    sem = ctx.payload("QUERY.SEMANTIC_REGIONS", revision=str(ctx.root))
    provenance = sem["provenance"]
    return {
        "regions": sem["counts"]["regions"],
        "members": sem["counts"]["members"],
        "table_total": sem["counts"]["table_total"],
        "is_head": provenance["is_head"],
        "revision_is_the_root": provenance["revision"] == str(ctx.root),
        "head_is_reported_too": provenance["head_revision"] == str(ctx.graph.head),
        "parent_revision": provenance["parent_revision"],
        "by_kind": sem["by_kind"],
    }


def sc_semantics_orphan_region(ctx):
    """A region in the table with no membership at any revision.

    `RegionTable.membership()` would mint one as a side effect of being asked,
    so if any read model reached for it the (orphan, head) key would appear.
    The unchanged key set is the proof that none did.
    """
    ctx.name_fully()
    orphan = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Orphan"),
    )
    ctx.regions.add_region(orphan)

    before = ctx.membership_keys()
    queries = ctx.queries(selection=[f"{ctx.doc.Name}#Domain"])
    answered = 0
    for query_id in queries.query_ids():
        if queries.ask(query_id, **_params_for(ctx, query_id)).answered:
            answered += 1

    sem = ctx.payload("QUERY.SEMANTIC_REGIONS", queries=queries)
    return {
        "regions": sem["counts"]["regions"],
        "table_total": sem["counts"]["table_total"],
        "membership_keys_unchanged": ctx.membership_keys() == before,
        "orphan_absent_from_rows": all(
            r["sem_id"] != str(orphan.sem_id) for r in sem["regions"]
        ),
        "orphan_membership_absent": not ctx.regions.has_membership(
            orphan.sem_id, ctx.graph.head
        ),
        "every_model_answered": answered == len(queries),
    }


# -- 5. dependencies and stale state -----------------------------------------


def _dependencies(ctx):
    dep = ctx.payload("QUERY.DEPENDENCIES")
    observed = dict(dep["artifacts"])
    observed["chain"] = dep["chain"]
    observed["stale_count"] = len(dep["stale"])
    observed["publishable"] = dep["publishable"]
    observed.update(
        {
            "touched_objects": dep["evidence"]["touched_objects"],
            "invalid_objects": dep["evidence"]["invalid_objects"],
            "unhealthy_regions": dep["evidence"]["unhealthy_regions"],
            "unhealthy_region_count": len(dep["evidence"]["unhealthy_regions"]),
            "blocking_findings": dep["evidence"]["blocking_findings"],
            "external_mutations": dep["evidence"]["external_mutations"],
            "ungoverned_mutations": dep["evidence"]["ungoverned_mutations"],
            "revision_status": dep["evidence"]["revision_status"],
            "ancestry_depth": dep["revision"]["depth"],
            "revision_count": dep["revision"]["revision_count"],
            "open_drafts": dep["revision"]["open_drafts"],
            # §3.11 invalidation flows forward: nothing after publication may
            # be current while an upstream artifact is not.
            "stale_includes_downstream": all(
                artifact in dep["stale"]
                for artifact in (
                    "geometry_publication",
                    "mesh_revision",
                    "solver_case_revision",
                    "result_revision",
                    "report_revision",
                )
            ),
        }
    )
    return observed


def sc_dependencies_named_domain(ctx):
    ctx.name_fully()
    return _dependencies(ctx)


def sc_dependencies_touched(ctx):
    ctx.name_fully()
    ctx.doc.getObject("Block").touch()
    observed = _dependencies(ctx)
    inv = ctx.payload("QUERY.DOCUMENT_INVENTORY")
    observed["inventory_touched_count"] = inv["counts"]["touched"]
    return observed


def sc_dependencies_duplicate_export(ctx):
    ctx.name_fully()
    _force_duplicate_export(ctx)
    return _dependencies(ctx)


def sc_dependencies_empty_membership(ctx):
    ctx.name_surfaces_only()
    _empty_the_inlet(ctx)
    return _dependencies(ctx)


def _force_duplicate_export(ctx):
    """Drive two published regions onto one export name.

    Set on the table rather than through the Facade, because the Facade is
    right to refuse it (`SEM.RENAME.EXPORT` enforces §12.3 uniqueness). Two
    patches sharing an export name arrive by reload, import, or profile change
    -- which is exactly when a client needs the query to say so.
    """
    ctx.region("Walls").names.export_name = ctx.region("Inlet").export_name


def _empty_the_inlet(ctx):
    """Empty the inlet's membership while the region stays published."""
    membership = ctx.regions.memberships[(ctx.region("Inlet").sem_id, ctx.graph.head)]
    for ref in list(membership.members):
        membership.remove(ref)


# -- 6. validation -----------------------------------------------------------

_SEVERITY_ORDER = {"blocking_error": 0, "warning": 1, "recommendation": 2, "info": 3}


def _validation(ctx):
    val = ctx.payload("QUERY.VALIDATION")
    findings = val["findings"]
    ranks = [_SEVERITY_ORDER.get(f["severity"], 99) for f in findings]
    return {
        "findings": val["counts"]["findings"],
        "blocking": val["counts"]["blocking"],
        "warnings": val["counts"]["warnings"],
        "auto_repairable": val["counts"]["auto_repairable"],
        "publishable": val["publishable"],
        "blocking_ids": val["blocking_ids"],
        "summary": val["summary"],
        "finding_ids": [f["finding_id"] for f in findings],
        "gates": val["gates"],
        "gates_not_run": val["gates_not_run"],
        "first_finding_severity": findings[0]["severity"] if findings else None,
        "findings_sorted_by_severity": ranks == sorted(ranks),
        "unassigned_gate_not_run": "PARTITION.UNASSIGNED_FACE" in val["gates_not_run"],
        "fluid_volume_gate_not_run": "VOLUME.NO_FLUID_VOLUME" in val["gates_not_run"],
    }


def sc_validation_named_domain(ctx):
    ctx.name_fully()
    return _validation(ctx)


def sc_validation_bare_box(ctx):
    return _validation(ctx)


def sc_validation_duplicate_export(ctx):
    ctx.name_fully()
    _force_duplicate_export(ctx)
    observed = _validation(ctx)
    val = ctx.payload("QUERY.VALIDATION")
    duplicate = next(
        (f for f in val["findings"] if f["finding_id"] == "NAME.DUPLICATE_EXPORT"), {}
    )
    observed["duplicated_export_name"] = duplicate.get("entity")
    return observed


def sc_validation_overlap(ctx):
    ctx.name_fully()
    # A fourth published patch claiming a face Walls already holds.
    ctx.run("SEM.SURFACE.CREATE", name="Probe", role="wall", members=[ctx.faces[1]])
    observed = _validation(ctx)
    val = ctx.payload("QUERY.VALIDATION")
    overlap = next(
        (f for f in val["findings"] if f["finding_id"] == "PARTITION.OVERLAP"), {}
    )
    observed["overlap_entity_is_a_face"] = ".Face" in str(overlap.get("entity", ""))
    observed["region_count"] = ctx.payload("QUERY.SEMANTIC_REGIONS")["counts"]["regions"]
    return observed


def sc_validation_empty_region(ctx):
    ctx.name_surfaces_only()
    _empty_the_inlet(ctx)
    observed = _validation(ctx)
    sem = ctx.payload("QUERY.SEMANTIC_REGIONS")
    observed["empty_region_count"] = sem["counts"]["empty"]
    observed["region_count"] = sem["counts"]["regions"]
    return observed


# -- 7. capability discovery -------------------------------------------------


def _matrix_rows():
    """The Capability Assurance Matrix, parsed independently of the registry."""
    with _MATRIX_CSV.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def sc_capabilities_all(ctx):
    ctx.name_fully()
    cap = ctx.payload("QUERY.CAPABILITIES")
    rows = _matrix_rows()
    ids = [r["operation_id"] for r in cap["capabilities"]]
    return {
        "matrix_total_equals_csv_rows": cap["counts"]["matrix_total"] == len(rows),
        "operations_equal_matrix_total": (
            cap["counts"]["operations"] == cap["counts"]["matrix_total"]
        ),
        "rows_sorted_by_operation_id": ids == sorted(ids),
        "release_classes_match_csv": cap["by_release_class"] == dict(
            sorted(Counter(r["release_class"] for r in rows).items())
        ),
        "families_match_csv": cap["families"] == sorted(
            {r["capability_family"] for r in rows}
        ),
        "profile": cap["profile"],
        "mode": cap["mode"],
        "filter_release_class": cap["filter"]["release_class"],
        "certified_never_exceeds_operations": (
            cap["counts"]["certified"] <= cap["counts"]["operations"]
        ),
    }


def sc_capabilities_inherited(ctx):
    ctx.name_fully()
    inherited = ctx.payload("QUERY.CAPABILITIES", release_class="inherited")
    every = ctx.payload("QUERY.CAPABILITIES")
    rows = inherited["capabilities"]
    return {
        "rows_present": bool(rows),
        "certified": inherited["counts"]["certified"],
        "every_row_is_inherited": all(r["release_class"] == "inherited" for r in rows),
        "filter_release_class": inherited["filter"]["release_class"],
        "fewer_than_unfiltered": len(rows) < len(every["capabilities"]),
    }


def sc_capabilities_bound(ctx):
    ctx.name_fully()
    cap = ctx.payload("QUERY.CAPABILITIES")
    bound = set(cap["bound_operations"])
    unbound = set(cap["unbound_v1_operations"])
    matrix_ids = {r["operation_id"] for r in _matrix_rows()}
    return {
        # Compared against what the register_all calls themselves returned.
        "bound_equals_registered": sorted(bound) == ctx.registered,
        "unbound_v1_excludes_bound": not (unbound & bound),
        "unbound_v1_nonempty": bool(unbound),
        "bound_nonempty": bool(bound),
        "every_bound_row_is_in_the_matrix": bound <= matrix_ids,
    }


def sc_capabilities_bad_filter(ctx):
    result = ctx.queries().ask("QUERY.CAPABILITIES", release_class="not_a_release_class")
    remedy = result.refusal.remedy if result.refusal else ""
    return {
        "answered": result.answered,
        "reason": result.refusal.reason.value if result.refusal else None,
        "remedy_lists_valid_classes": all(
            name in remedy for name in ("V1", "post_v1", "research", "inherited", "excluded")
        ),
    }


# -- 8. revision comparison --------------------------------------------------


def _comparison(payload):
    relationship = payload["relationship"]
    regions = payload["regions"]
    parameters = payload["parameters"]
    added = regions["added"]
    return {
        "identical_revision": payload["identical_revision"],
        "changed": payload["changed"],
        "regions_added": len(added),
        "regions_removed": len(regions["removed"]),
        "membership_changed": len(regions["membership_changed"]),
        "regions_unchanged": regions["unchanged"],
        "left_is_ancestor_of_right": relationship["left_is_ancestor_of_right"],
        "right_is_ancestor_of_left": relationship["right_is_ancestor_of_left"],
        "left_distance_to_ancestor": relationship["left_distance_to_ancestor"],
        "right_distance_to_ancestor": relationship["right_distance_to_ancestor"],
        "validation_changed": payload["validation_status"]["changed"],
        "validation_before": payload["validation_status"]["before"],
        "validation_after": payload["validation_status"]["after"],
        "added_ids_are_sorted": added == sorted(added),
        "parameters_empty": not (
            parameters["added"] or parameters["removed"] or parameters["changed"]
        ),
        "operations_empty": not (
            payload["operations"]["added"] or payload["operations"]["removed"]
        ),
    }


def sc_revisions_root_to_head(ctx):
    ctx.name_fully()
    payload = ctx.payload(
        "QUERY.REVISION_COMPARISON", left=str(ctx.root), right=str(ctx.graph.head)
    )
    observed = _comparison(payload)
    observed["common_ancestor_is_left"] = (
        payload["relationship"]["common_ancestor"] == str(ctx.root)
    )
    return observed


def sc_revisions_self(ctx):
    ctx.name_fully()
    head = str(ctx.graph.head)
    payload = ctx.payload("QUERY.REVISION_COMPARISON", left=head, right=head)
    observed = _comparison(payload)
    observed["common_ancestor_is_left"] = (
        payload["relationship"]["common_ancestor"] == head
    )
    return observed


def sc_revisions_display_rename(ctx):
    """§12.2: renaming what a region is called moves no region."""
    created = ctx.run(
        "SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[ctx.faces[0]]
    )
    sem_id = next(
        a.payload for a in created.artifacts if a.kind == "semantic_region"
    )["sem_id"]
    before = ctx.graph.head
    ctx.run("SEM.RENAME.DISPLAY", region=sem_id, name="Inlet A")

    payload = ctx.payload(
        "QUERY.REVISION_COMPARISON", left=str(before), right=str(ctx.graph.head)
    )
    observed = _comparison(payload)
    observed["common_ancestor_is_left"] = (
        payload["relationship"]["common_ancestor"] == str(before)
    )
    sem = ctx.payload("QUERY.SEMANTIC_REGIONS")
    observed["sem_id_survives"] = any(r["sem_id"] == sem_id for r in sem["regions"])
    observed["display_name_after"] = next(
        r["display_name"] for r in sem["regions"] if r["sem_id"] == sem_id
    )
    return observed


def sc_revisions_bad_request(ctx):
    ctx.name_surfaces_only()
    queries = ctx.queries()
    head = str(ctx.graph.head)
    missing = queries.ask("QUERY.REVISION_COMPARISON", left=head)
    # A surface-region ID is well formed and is not a revision.
    wrong_kind = queries.ask(
        "QUERY.REVISION_COMPARISON",
        left=str(ctx.region("Inlet").sem_id),
        right=head,
    )
    # Well formed, right kind, in no graph.
    absent = queries.ask(
        "QUERY.REVISION_COMPARISON", left=str(new_revision_id()), right=head
    )
    return {
        "missing_right_answered": missing.answered,
        "missing_right_reason": missing.refusal.reason.value if missing.refusal else None,
        "wrong_kind_answered": wrong_kind.answered,
        "wrong_kind_reason": wrong_kind.refusal.reason.value if wrong_kind.refusal else None,
        "absent_revision_answered": absent.answered,
        "absent_revision_reason": absent.refusal.reason.value if absent.refusal else None,
    }


# -- 10. publication status --------------------------------------------------


def _publication(ctx):
    pub = ctx.payload("QUERY.PUBLICATION_STATUS")
    readiness = pub["readiness"]
    return {
        "publications": pub["counts"]["publications"],
        "revisions": pub["counts"]["revisions"],
        "published_regions": pub["counts"]["published_regions"],
        "latest_publication": pub["latest_publication"],
        "gates_clear": readiness["gates_clear"],
        "publishable": readiness["publishable"],
        "has_published_regions": readiness["has_published_regions"],
        "blocking": readiness["blocking"],
        "blocking_count": readiness["blocking_count"],
        "revision_status": readiness["revision_status"],
        "validation_status": readiness["validation_status"],
        "externally_modified": readiness["externally_modified"],
        "developer_modified": readiness["developer_modified"],
        "provider_bound": pub["provider_bound"],
    }


def sc_publication_unpublished(ctx):
    ctx.name_fully()
    return _publication(ctx)


def sc_publication_bound(ctx):
    """§16.5: publication atomically binds an immutable revision to a package."""
    ctx.name_fully()
    publication_id = new_publication_id()
    ctx.graph.get(ctx.graph.head).bind_publication(publication_id)

    observed = _publication(ctx)
    latest = observed.pop("latest_publication") or {}
    observed["latest_id_is_the_minted_id"] = (
        latest.get("publication_id") == str(publication_id)
    )
    observed["latest_is_head"] = bool(latest.get("is_head"))
    observed["publication_revision_is_head"] = (
        latest.get("revision") == str(ctx.graph.head)
    )
    return observed


def sc_publication_blocked(ctx):
    ctx.name_fully()
    _force_duplicate_export(ctx)
    observed = _publication(ctx)
    observed.pop("latest_publication", None)
    return observed


# -- 11. job status ----------------------------------------------------------


def _jobs(ctx, queries=None):
    payload = ctx.payload("QUERY.JOB_STATUS", queries=queries)
    journal = payload["journal"]
    return {
        "journal_entries": payload["counts"]["journal_entries"],
        "by_command": journal["by_command"],
        "by_status": journal["by_status"],
        "by_actor": journal["by_actor"],
        "recent": len(journal["recent"]),
        "jobs": payload["counts"]["jobs"],
        "ok": payload["counts"]["ok"],
        "rolled_back": payload["counts"]["rolled_back"],
        "cancelled": payload["counts"]["cancelled"],
        "provider_bound": payload["provider_bound"],
        "ungoverned_mutations": journal["ungoverned_mutations"],
        "external_mutations": journal["external_mutations"],
        "job_ids": [j["job_id"] for j in payload["jobs"]],
        "first_job_ok": bool(payload["jobs"]) and payload["jobs"][0]["ok"],
        "second_job_rolled_back": (
            len(payload["jobs"]) > 1 and payload["jobs"][1]["rolled_back"]
        ),
    }


def sc_jobs_named_domain(ctx):
    ctx.name_fully()
    observed = _jobs(ctx)
    # The histogram is fixed by the three commands this check issued.
    observed["journal_matches_commands_run"] = (
        observed["journal_entries"] == len(ctx.journal)
    )
    return observed


def sc_jobs_bare_box(ctx):
    return _jobs(ctx)


def sc_jobs_provider(ctx):
    ctx.name_fully()
    supplied = [
        {"job_id": "job-b", "ok": False, "atomic": True, "rolled_back": True, "failed": 1},
        {"job_id": "job-a", "ok": True, "atomic": True, "committed": 3},
    ]
    observed = _jobs(ctx, queries=ctx.queries(jobs=supplied))
    observed["supplied_out_of_order"] = [j["job_id"] for j in supplied] != sorted(
        j["job_id"] for j in supplied
    )
    return observed


SCENARIOS = {
    "inventory_bare_box": sc_inventory_bare_box,
    "inventory_cut_domain": sc_inventory_cut_domain,
    "inventory_named_domain": sc_inventory_named_domain,
    "geometry_box_object": sc_geometry_box_object,
    "geometry_box_face": sc_geometry_box_face,
    "geometry_cut_object": sc_geometry_cut_object,
    "geometry_refusals": sc_geometry_refusals,
    "selection_resolved": sc_selection_resolved,
    "selection_unresolved": sc_selection_unresolved,
    "selection_actors": sc_selection_actors,
    "selection_no_provider": sc_selection_no_provider,
    "semantics_named_domain": sc_semantics_named_domain,
    "semantics_root_revision": sc_semantics_root_revision,
    "semantics_orphan_region": sc_semantics_orphan_region,
    "dependencies_named_domain": sc_dependencies_named_domain,
    "dependencies_touched": sc_dependencies_touched,
    "dependencies_duplicate_export": sc_dependencies_duplicate_export,
    "dependencies_empty_membership": sc_dependencies_empty_membership,
    "validation_named_domain": sc_validation_named_domain,
    "validation_bare_box": sc_validation_bare_box,
    "validation_duplicate_export": sc_validation_duplicate_export,
    "validation_overlap": sc_validation_overlap,
    "validation_empty_region": sc_validation_empty_region,
    "capabilities_all": sc_capabilities_all,
    "capabilities_inherited": sc_capabilities_inherited,
    "capabilities_bound": sc_capabilities_bound,
    "capabilities_bad_filter": sc_capabilities_bad_filter,
    "revisions_root_to_head": sc_revisions_root_to_head,
    "revisions_self": sc_revisions_self,
    "revisions_display_rename": sc_revisions_display_rename,
    "revisions_bad_request": sc_revisions_bad_request,
    "publication_unpublished": sc_publication_unpublished,
    "publication_bound": sc_publication_bound,
    "publication_blocked": sc_publication_blocked,
    "jobs_named_domain": sc_jobs_named_domain,
    "jobs_bare_box": sc_jobs_bare_box,
    "jobs_provider": sc_jobs_provider,
}


def _params_for(ctx, query_id):
    """Whatever a query needs beyond its bindings, for a whole-catalogue sweep."""
    if query_id == "QUERY.GEOMETRY_PROPERTIES":
        return {"target": ctx.target_name}
    if query_id == "QUERY.REVISION_COMPARISON":
        return {"left": str(ctx.root), "right": str(ctx.graph.head)}
    return {}


# -- the corpus sweep --------------------------------------------------------


_exercised = [0]


def certify_family(family, operation):
    corpus = find_corpus("query", family)
    if corpus is None:
        check(False, f"corpus/query/{family} exists (matrix certification_corpus path)")
        return

    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/query/{family} present with {len(cases)} case(s)")
    check(
        (corpus / "INDEX.json").exists(), f"corpus/query/{family}/INDEX.json is present"
    )

    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        if not check(
            truth["operation"] == operation,
            f"{family}/{case.name}: operation is {operation}",
        ):
            continue
        if not check(
            truth["model_version"] == MODEL_VERSIONS.get(truth["model"]),
            f"{family}/{case.name}: {truth['model']} v{truth['model_version']} "
            f"matches the runtime's MODEL_VERSIONS (§15.9)",
        ):
            continue
        scenario = truth["scenario"]
        handler = SCENARIOS.get(scenario)
        if not check(handler is not None, f"{family}/{case.name}: scenario {scenario} known"):
            continue

        tol = truth["tolerance_basis"]["derived_tol_rel"]
        ctx = Ctx(truth["fixture"])
        try:
            observed = handler(ctx)
        finally:
            ctx.close()
        # A module-level tally, not a return value: `_section` reports what a
        # section did rather than passing its result back, and a section that
        # aborts must still leave the count of what it managed to exercise.
        _exercised[0] += 1

        for key, want in sorted(truth["expect"].items()):
            got = observed.get(key)
            check(
                _close(got, want, tol),
                f"{family}/{case.name}: {key} == {want!r} (got {got!r})",
            )


# -- cross-cutting properties ------------------------------------------------


def certify_model_contract():
    """What makes a read model trustworthy, over every one of the ten.

    Versioned, provenanced, deterministic, and inert. Checked on one fixture
    that exercises every model at once rather than per case, because these are
    properties of the *models*, not of any scenario.
    """
    ctx = Ctx({"type": "cut", "base": {"length": 100.0, "width": 60.0, "height": 40.0},
               "tool": {"radius": 8.0, "height": 60.0, "position": [50.0, 30.0, -10.0]}})
    try:
        ctx.name_fully()
        queries = ctx.queries(selection=[f"{ctx.doc.Name}#Domain"])
        head = str(ctx.graph.head)

        answered = versioned = provenanced = deterministic = 0
        total = len(queries)
        for query_id in queries.query_ids():
            params = _params_for(ctx, query_id)
            result = queries.ask(query_id, **params)
            if not result.answered:
                print(f"{INFO} {query_id}: {result.message}")
                continue
            answered += 1
            if (
                result.model_version == MODEL_VERSIONS.get(result.model)
                and result.payload.get("model_version") == result.model_version
                and result.payload.get("model") == result.model
            ):
                versioned += 1
            provenance = result.provenance
            if (
                provenance is not None
                and provenance.head_revision == head
                # Capability discovery is about the runtime, not the document.
                and (provenance.document == ctx.doc.Name or query_id == "QUERY.CAPABILITIES")
            ):
                provenanced += 1
            first = json.dumps(result.to_dict(), sort_keys=True, default=str)
            second = json.dumps(
                queries.ask(query_id, **params).to_dict(), sort_keys=True, default=str
            )
            if first == second:
                deterministic += 1

        check(answered == total, f"{answered}/{total} models answered over the corpus fixture")
        check(
            versioned == answered,
            f"{versioned}/{answered} carry a stable schema version, inside the payload "
            f"as well as on the envelope (§15.9)",
        )
        check(
            provenanced == answered,
            f"{provenanced}/{answered} name the document and the revision they read (§16.2)",
        )
        check(
            deterministic == answered,
            f"{deterministic}/{answered} are byte-identical canonical JSON when asked "
            f"twice (§20.5)",
        )
    finally:
        ctx.close()


def certify_purity():
    """A read is a read: nothing under the query facade may move.

    The interesting half is the membership table. `RegionTable.membership()`
    is get-or-create, so a read model that used it would populate the table it
    was asked about. The proof here is positive and then demonstrative: an
    orphan region still has no membership after every model has run, and then
    `membership()` is called to show the side effect is real -- so the models
    avoided it rather than there being nothing to avoid.
    """
    ctx = Ctx({"type": "cut", "base": {"length": 100.0, "width": 60.0, "height": 40.0},
               "tool": {"radius": 8.0, "height": 60.0, "position": [50.0, 30.0, -10.0]}})
    try:
        ctx.name_fully()
        orphan = SemanticRegion(
            sem_id=new_surface_region_id(), names=NameTriple.from_display("Untouched")
        )
        ctx.regions.add_region(orphan)
        queries = ctx.queries(selection=[f"{ctx.doc.Name}#Domain"])

        objects_before = [o.Name for o in ctx.doc.Objects]
        states_before = {o.Name: sorted(o.State or []) for o in ctx.doc.Objects}
        regions_before = sorted(str(s) for s in ctx.regions.regions)
        keys_before = ctx.membership_keys()
        members_before = {
            (str(a), str(b)): sorted(str(m) for m in v.members)
            for (a, b), v in ctx.regions.memberships.items()
        }
        graph_before = (len(ctx.graph), str(ctx.graph.head))
        journal_before = len(ctx.journal)

        for _ in range(2):
            for query_id in queries.query_ids():
                queries.ask(query_id, **_params_for(ctx, query_id))

        check(
            [o.Name for o in ctx.doc.Objects] == objects_before,
            "no query added or removed a document object",
        )
        check(
            {o.Name: sorted(o.State or []) for o in ctx.doc.Objects} == states_before,
            "no query touched or invalidated a feature",
        )
        check(
            sorted(str(s) for s in ctx.regions.regions) == regions_before,
            "no query created or retired a region",
        )
        check(
            ctx.membership_keys() == keys_before,
            f"no query minted a membership row ({len(keys_before)} before and after)",
        )
        check(
            {
                (str(a), str(b)): sorted(str(m) for m in v.members)
                for (a, b), v in ctx.regions.memberships.items()
            }
            == members_before,
            "no query changed a membership's members",
        )
        check(
            (len(ctx.graph), str(ctx.graph.head)) == graph_before,
            "no query advanced the revision graph",
        )
        check(len(ctx.journal) == journal_before, "no query appended to the journal")
        check(
            not ctx.regions.has_membership(orphan.sem_id, ctx.graph.head),
            "a region with no membership still has none after all ten models ran",
        )

        # The side effect is real: prove it, so that the absence above is a
        # property of the read models rather than of the fixture.
        ctx.regions.membership(orphan.sem_id, ctx.graph.head)
        check(
            len(ctx.membership_keys()) == len(keys_before) + 1
            and ctx.regions.has_membership(orphan.sem_id, ctx.graph.head),
            "RegionTable.membership() does create a row when called -- the query "
            "layer deliberately never calls it",
        )
    finally:
        ctx.close()


def _section(label, fn, *args) -> None:
    """Run one certify section, converting an abort into a visible failure.

    A KeyError from corpus schema drift used to escape `main()`. Because
    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing the traceback, every later section silently stopped running while
    the runner still graded the check PASS on its partial [PASS] count.

    A section that cannot run is a failure of that section, and must not take
    the others down with it -- the same rule 10.3 states for batch defeaturing.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def main() -> int:
    print("=" * 72)
    print("FoamCAD query corpus certification (§15.9 read models)")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    check(
        _MATRIX_CSV.exists(),
        f"the Capability Assurance Matrix is readable as a file ({_MATRIX_CSV.name})",
    )
    check(len(MODEL_VERSIONS) == 10, f"{len(MODEL_VERSIONS)}/10 read models are versioned")

    for index, (family, operation) in enumerate(FAMILIES, start=1):
        _section(f"[{index}] {operation} -- corpus/query/{family}",
                 certify_family, family, operation)

    _section(f"[{len(FAMILIES) + 1}] every model is versioned, provenanced, "
             f"and deterministic", certify_model_contract)
    _section(f"[{len(FAMILIES) + 2}] a pure read mutates nothing (§15.9)",
             certify_purity)

    print(f"\n[{len(FAMILIES) + 3}] recorded gaps (reported, not certified)")
    print(f"{INFO} QUERY.CURRENT_SELECTION is exercised through an injected provider.")
    print(f"{INFO} Its matrix row says headless=n/a: there is no headless selection")
    print(f"{INFO} service, so the resolution, the ordering and the refusals are")
    print(f"{INFO} certified here and the real Gui.Selection binding is not. It is")
    print(f"{INFO} covered by Test/gui_workflows_check.py, which needs a display.")
    print(f"{INFO} The matrix row is automation_safe (BUG-2825): with a provider bound")
    print(f"{INFO} every actor is answered; headless no provider is bound.")

    print("\n" + "=" * 72)
    print(f"exercised {_exercised[0]} corpus case(s) across {len(FAMILIES)} families")
    if _failures:
        print(f"QUERY CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("QUERY CORPUS CHECK: ALL CHECKS PASSED")
    print("=" * 72)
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
