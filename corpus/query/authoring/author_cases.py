# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the query-facade corpus (Master Plan §15.9; artifact 5 §4, §20.5).

Certifies the ten §15.9 read models. A read model is not certified by
returning data -- it is certified by returning *the* data, in a stated shape,
with a stated version, about a stated revision, in a stated order, without
touching anything. So every expectation here is derived from the fixture the
check builds, never read back from the model under test:

  * **Measured geometry** gets closed-form goldens. A 100x60x40 box has volume
    240000 mm3 and surface area 24800 mm2 by arithmetic; drilling a r=8 hole
    through its 40 mm height removes 2560*pi mm3 and trades two 64*pi circles
    for a 640*pi cylinder wall. The read model is judged against those numbers,
    not against itself.
  * **Structure** gets construction-derived counts, names, and ordering. Three
    regions are created, so three are reported; a cut consumes two operands, so
    one of three objects is top-level; regions sort by (kind, display name), so
    Inlet precedes Walls precedes Air.
  * **Refusals** are certified as behaviour, not worked around. An unknown
    object is NOT_FOUND, an absent selection service is NO_PROVIDER, an agent
    asking what a human has selected is NOT_PERMITTED (§15.5). A read model
    that answered any of those emptily would be lying quietly.

Writes into the paths the matrix will declare:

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

Pure Python: this script computes goldens and writes case files. It imports no
FoamCAD and executes no query. The scenarios named here are executed by
Test/query_corpus_check.py against real geometry, a real revision graph, a real
region table, and the real capability matrix. Deterministic: every dimension is
an exact integer of a millimetre, every golden is a closed form, the case order
is fixed, and re-running reproduces the corpus byte-for-byte.

Run:  python corpus/query/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

#: Matches `read_models._PRECISION`. Not a tolerance -- a payload rounded to
#: nine places is compared against a golden rounded to nine places, and the
#: relative tolerance below absorbs the last bits of the kernel's arithmetic.
PRECISION = 9

#: One decade of headroom over IEEE double round-off on values of this size.
#: The goldens are closed forms, so the only error being tolerated is OCCT's.
DERIVED_TOL_REL = 1.0e-9


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _r(value: float) -> float:
    return round(float(value), PRECISION)


# -- the two fixtures, and every number derivable from them ------------------
#
# BLOCK: a 100 x 60 x 40 mm box at the origin.
#
#   volume = 100*60*40                                     = 240000
#   area   = 2*(100*60 + 100*40 + 60*40)                   =  24800
#   faces  = 6, edges = 12, vertices = 8
#   the three distinct face areas are 60*40, 100*40, 100*60
#
# DOMAIN: BLOCK minus a r=8, h=60 cylinder centred at (50, 30) and running from
# z=-10 to z=50 -- fully inside in x and y (8 < 30), and through in z.
#
#   volume = 240000 - pi*8^2*40                            = 240000 - 2560*pi
#   the hole pierces the z=0 and z=40 faces, each losing a pi*8^2 disc, and
#   adds a 2*pi*8*40 cylinder wall:
#   area   = 24800 - 2*(64*pi) + 640*pi                    =  24800 + 512*pi
#   faces  = 6 planar + 1 cylindrical                      = 7

L, W, H = 100.0, 60.0, 40.0
R, HOLE_H = 8.0, 40.0

BOX_VOLUME = _r(L * W * H)
BOX_AREA = _r(2.0 * (L * W + L * H + W * H))
BOX_FACE_AREAS = sorted(_r(a) for a in (W * H, W * H, L * H, L * H, L * W, L * W))

HOLE_VOLUME = _r(math.pi * R * R * HOLE_H)
DISC_AREA = _r(math.pi * R * R)
WALL_AREA = _r(2.0 * math.pi * R * HOLE_H)
DOMAIN_VOLUME = _r(L * W * H - math.pi * R * R * HOLE_H)
DOMAIN_AREA = _r(2.0 * (L * W + L * H + W * H) - 2.0 * math.pi * R * R + 2.0 * math.pi * R * HOLE_H)
PIERCED_FACE_AREA = _r(L * W - math.pi * R * R)
DOMAIN_PLANE_AREAS = sorted(
    _r(a) for a in (W * H, W * H, L * H, L * H, PIERCED_FACE_AREA, PIERCED_FACE_AREA)
)

#: The §3.11 propagation chain, transcribed from the Master Plan rather than
#: imported from `observer.dependency.CHAIN`. A corpus that read the chain from
#: the code it certifies could not detect the chain being reordered.
CHAIN = [
    "authoring_document",
    "evaluated_geometry",
    "semantic_memberships",
    "validation_evidence",
    "geometry_publication",
    "mesh_revision",
    "solver_case_revision",
    "result_revision",
    "report_revision",
]

#: The §12.16 gates a *query* runs, and the two it deliberately does not.
#: `require_fluid_volume` is off because a query is not a publication attempt,
#: and the unassigned-face gate needs geometry the read side does not walk.
#: Naming both halves is the point: "no findings" must not read as "everything
#: was checked".
GATES = [
    "NAME.DUPLICATE_EXPORT",
    "NAME.INVALID_EXPORT",
    "NAME.EMPTY_REGION",
    "PARTITION.OVERLAP",
    "SEMANTIC.UNRESOLVED_REVIEW",
]
GATES_NOT_RUN = ["VOLUME.NO_FLUID_VOLUME", "PARTITION.UNASSIGNED_FACE"]

BOX_FIXTURE = {"type": "box", "length": L, "width": W, "height": H}
CUT_FIXTURE = {
    "type": "cut",
    "base": dict(BOX_FIXTURE),
    "tool": {"type": "cylinder", "radius": R, "height": 60.0, "position": [50.0, 30.0, -10.0]},
}

#: Fixture name -> what the check must build, and what it is for.
FIXTURES = {
    "bare_box": BOX_FIXTURE,
    "named_box": BOX_FIXTURE,
    "cut_domain": CUT_FIXTURE,
    "named_domain": CUT_FIXTURE,
}

#: Which read model each query answers, and that model's schema version. Pinned
#: here so a version bump is a deliberate corpus edit rather than something a
#: payload can carry past the corpus unnoticed (§15.9: models are versioned).
MODELS = {
    "QUERY.DOCUMENT_INVENTORY": ("document_inventory", 1),
    "QUERY.GEOMETRY_PROPERTIES": ("geometry_properties", 1),
    "QUERY.CURRENT_SELECTION": ("current_selection", 1),
    "QUERY.SEMANTIC_REGIONS": ("semantic_regions", 1),
    "QUERY.DEPENDENCIES": ("dependencies_and_stale_state", 1),
    "QUERY.VALIDATION": ("validation", 1),
    "QUERY.CAPABILITIES": ("capability_discovery", 1),
    "QUERY.REVISION_COMPARISON": ("revision_comparison", 1),
    "QUERY.PUBLICATION_STATUS": ("publication_status", 1),
    "QUERY.JOB_STATUS": ("job_status", 1),
}

# (family, case, operation, fixture, scenario, expect, derivation, description)
CASES = [
    # -- 1. document inventory (§15.9.1) ---------------------------------
    ("inventory", "bare_box_is_one_top_level_solid", "QUERY.DOCUMENT_INVENTORY",
     "bare_box", "inventory_bare_box",
     {"names": ["Block"], "top_level": ["Block"], "objects": 1, "top_level_count": 1,
      "with_shape": 1, "solids": 1, "faces": 6, "named": 0, "touched": 0, "invalid": 0,
      "by_type": {"Part::Box": 1}, "shape_type": "Solid", "edge_count": 12,
      "vertex_count": 8, "volume_mm3": BOX_VOLUME, "area_mm2": BOX_AREA,
      "bbox_lengths": [L, W, H], "center_of_mass": [L / 2, W / 2, H / 2],
      "document_transient": True, "is_valid": True},
     "one Part::Box, so one object and one top-level object; a box has 6 faces, "
     "12 edges and 8 vertices; volume = l*w*h; area = 2*(lw+lh+wh); the centroid "
     "of a box at the origin is half its diagonal",
     "a document holding one box reports one top-level solid, measured "
     "analytically, with no semantic regions claimed"),
    ("inventory", "a_cut_hides_the_operands_it_consumed", "QUERY.DOCUMENT_INVENTORY",
     "cut_domain", "inventory_cut_domain",
     {"names": ["Block", "Domain", "Tool"], "top_level": ["Domain"], "objects": 3,
      "top_level_count": 1, "with_shape": 3, "solids": 3, "faces": 16,
      "by_type": {"Part::Box": 1, "Part::Cut": 1, "Part::Cylinder": 1},
      "domain_depends_on": ["Block", "Tool"], "domain_used_by": [],
      "block_used_by": ["Domain"], "block_depends_on": [],
      "block_is_top_level": False, "tool_is_top_level": False,
      "domain_face_count": 7, "domain_volume_mm3": DOMAIN_VOLUME,
      "domain_area_mm2": DOMAIN_AREA, "domain_bbox_lengths": [L, W, H]},
     "the Boolean consumes Block and Tool, so of three objects exactly one is "
     "top-level; rows sort by name, giving Block, Domain, Tool; face counts are "
     "6 (box) + 3 (cylinder) + 7 (cut) = 16; the cut's volume is the box less "
     "the swept hole and its area is the box less two discs plus the hole wall",
     "a Boolean's operands stay in the document with live shapes but are not "
     "top-level; a client that measured every object would double-count"),
    ("inventory", "named_geometry_carries_its_regions", "QUERY.DOCUMENT_INVENTORY",
     "named_domain", "inventory_named_domain",
     {"objects": 3, "top_level": ["Domain"], "named": 1, "domain_region_count": 3,
      "block_regions": [], "tool_regions": [], "domain_regions_sorted": True},
     "all seven faces and the solid are named on Domain and nothing is named on "
     "Block or Tool, so exactly one of three rows carries regions, and that row "
     "carries all three region IDs (two surface, one volume)",
     "the geometry-to-semantics join §12.18 exists to remove is performed by the "
     "read model, not by the client"),

    # -- 2. geometry properties (§15.9.2) --------------------------------
    ("geometry", "box_is_measured_against_closed_form", "QUERY.GEOMETRY_PROPERTIES",
     "bare_box", "geometry_box_object",
     {"face_count": 6, "surface_types": {"Plane": 6}, "volume_mm3": BOX_VOLUME,
      "area_mm2": BOX_AREA, "face_areas": BOX_FACE_AREAS, "solid_count": 1,
      "shell_count": 1, "edge_count": 12, "vertex_count": 8, "shape_type": "Solid",
      "center_of_mass": [L / 2, W / 2, H / 2], "bbox_lengths": [L, W, H],
      "every_face_area_matches_its_normal": True, "is_closed": True,
      "is_valid_shape": True, "subelement": "", "no_internal_faces": True,
      "placement_position": [0.0, 0.0, 0.0], "placement_angle_deg": 0.0},
     "a box has three pairs of faces with areas w*h, l*h and l*w; the six areas "
     "sum to the closed-form surface area, and each face's area is fixed by the "
     "axis its normal points along",
     "every measured quantity is checked against arithmetic on the fixture's own "
     "dimensions, never against the read model's previous answer"),
    ("geometry", "a_face_is_measured_by_the_axis_it_faces", "QUERY.GEOMETRY_PROPERTIES",
     "bare_box", "geometry_box_face",
     {"faces_returned": 1, "reference": "Face1", "surface_type": "Plane",
      "subelement": "Face1", "is_internal": False, "radius": None,
      "area_matches_normal_derived_area": True, "surface_types_cover_whole_object": True,
      "regions": []},
     "a subelement request narrows the answer to one face; that face's area is "
     "the product of the two box dimensions perpendicular to its own normal, "
     "which is derivable without knowing which face OCCT calls Face1",
     "asking for one face returns exactly that face, measured, while the "
     "object-level surface-type histogram still describes the whole object"),
    ("geometry", "a_through_hole_adds_one_internal_cylinder", "QUERY.GEOMETRY_PROPERTIES",
     "cut_domain", "geometry_cut_object",
     {"face_count": 7, "surface_types": {"Cylinder": 1, "Plane": 6},
      "volume_mm3": DOMAIN_VOLUME, "area_mm2": DOMAIN_AREA,
      "cylinder_radius": R, "cylinder_area_mm2": WALL_AREA,
      "cylinder_is_internal": True, "cylinder_centroid": [50.0, 30.0, H / 2],
      "plane_face_areas": DOMAIN_PLANE_AREAS, "pierced_face_count": 2,
      "pierced_face_area_mm2": PIERCED_FACE_AREA, "internal_face_count": 1,
      "solid_count": 1, "edge_count": 15, "vertex_count": 10,
      "bbox_lengths": [L, W, H]},
     "the hole removes pi*r^2*h of material, replaces a pi*r^2 disc on each of "
     "the two pierced faces with a 2*pi*r*h wall, and adds exactly one analytic "
     "cylindrical face whose radius is the tool's radius; the cut is a "
     "closed solid so it has one solid, and the hole's wall is internal",
     "a boolean's new surface is measured and classified from the kernel: one "
     "internal cylinder of the tool's radius, two pierced planes, five unchanged"),
    ("geometry", "an_unreadable_target_is_refused_not_answered", "QUERY.GEOMETRY_PROPERTIES",
     "bare_box", "geometry_refusals",
     {"unknown_object_reason": "not_found", "unknown_subelement_reason": "not_found",
      "empty_target_reason": "bad_request", "unknown_object_answered": False,
      "unknown_subelement_answered": False, "empty_target_answered": False,
      "remedy_names_the_alternatives": True},
     "the box holds six faces and one object called Block, so 'Nonexistent' and "
     "'Block.Face99' name nothing that exists and an empty target names nothing "
     "at all; each is a different fix, so each must be a different reason code",
     "an object that is not there, a face that is not there, and a request with "
     "no subject are three distinct refusals, never an empty success"),

    # -- 3. current selection (§15.9.3) ----------------------------------
    ("selection", "an_injected_selection_resolves_to_regions", "QUERY.CURRENT_SELECTION",
     "named_domain", "selection_resolved",
     {"entries": 3, "objects": 2, "faces": 2, "edges": 0, "vertices": 0,
      "unresolved": 1, "named": 2,
      "order": [["Domain", ""], ["Domain", "Face1"], ["Ghost", "Face1"]],
      "face_entry_region_count": 1, "object_entry_region_count": 3,
      "ghost_exists": False, "ghost_regions": []},
     "the provider is handed exactly three references -- the solid, one named "
     "face of it, and a face of an object that does not exist -- so two resolve "
     "and one does not; entries sort by (object, subelement, reference), which "
     "orders Domain, Domain.Face1, Ghost.Face1 regardless of provider order",
     "each selected entity is resolved to its object, its kind, and the regions "
     "that claim it -- the join a GUI panel and an agent would otherwise each "
     "write differently"),
    ("selection", "an_unknown_reference_is_not_invented", "QUERY.CURRENT_SELECTION",
     "named_domain", "selection_unresolved",
     {"entries": 1, "unresolved": 1, "exists": False, "regions": [],
      "kind": "face", "object": "Ghost", "named": 0},
     "the only reference given names an object the document does not contain, so "
     "the one entry must be reported as unresolved with no regions",
     "a selection entry naming an absent object is reported as unresolved rather "
     "than silently dropped or silently resolved"),
    ("selection", "an_attached_agent_may_read_the_selection", "QUERY.CURRENT_SELECTION",
     "named_domain", "selection_actors",
     {"user_answered": True, "cli_answered": True, "study_answered": True,
      "agent_answered": True, "worker_answered": True, "every_actor_is_answered": True},
     "the matrix row for QUERY.CURRENT_SELECTION is automation_safe with "
     "headless=n/a, and the matrix is the authority on who may ask "
     "(dispatch.is_permitted), so with a selection provider bound all five "
     "actors are answered (BUG-2825: an agent attached to a live session must "
     "be able to ask what the person selected). What keeps a headless study or "
     "worker from acting on a highlight is that only a live GUI session binds "
     "the provider -- see an_absent_selection_service_refuses",
     "where a live session binds the selection, an attached agent reads it like "
     "the person does; headless there is no selection to read"),
    ("selection", "an_absent_selection_service_refuses", "QUERY.CURRENT_SELECTION",
     "named_domain", "selection_no_provider",
     {"answered": False, "reason": "no_provider", "remedy_nonempty": True,
      "entries_absent": True},
     "no selection provider is bound, and a headless runtime genuinely has no "
     "selection; answering with zero entries would assert 'nothing is selected', "
     "which is a different and false claim",
     "without a GUI selection service the model refuses NO_PROVIDER rather than "
     "answering with an empty selection"),

    # -- 4. semantic regions (§15.9.4, §12.18) ---------------------------
    ("semantics", "three_regions_partition_the_cut", "QUERY.SEMANTIC_REGIONS",
     "named_domain", "semantics_named_domain",
     {"regions": 3, "published": 3, "critical": 1, "locked": 0, "empty": 0,
      "members": 8, "table_total": 3,
      "by_kind": {"surfreg": 2, "volreg": 1},
      "by_role": {"fluid_volume": 1, "inlet": 1, "wall": 1},
      "by_membership_status": {"current": 3},
      "by_review_state": {"unreviewed": 3},
      "export_names": ["air", "inlet", "walls"], "pending_review": [],
      "order": [["surfreg", "Inlet"], ["surfreg", "Walls"], ["volreg", "Air"]],
      "inlet_member_count": 1, "inlet_critical": True,
      "inlet_total_area_mm2": _r(W * H), "walls_member_count": 6,
      "air_member_count": 1, "members_are_sorted": True},
     "three commands create three regions over a 7-face solid: Inlet takes one "
     "face, Walls the other six, Air the solid -- so 7 + 1 = 8 members; an inlet "
     "is a critical role (§12.15); rows sort by (kind, display name), giving "
     "Inlet, Walls, Air; the inlet's one face is the x-normal face of area w*h",
     "the §12.18 split is reported with both halves separate: the stable region "
     "and the membership that implements it in this revision"),
    ("semantics", "an_earlier_revision_reads_as_it_was", "QUERY.SEMANTIC_REGIONS",
     "named_domain", "semantics_root_revision",
     {"regions": 0, "members": 0, "table_total": 3, "is_head": False,
      "revision_is_the_root": True, "head_is_reported_too": True,
      "parent_revision": None, "by_kind": {}},
     "the root revision predates all three naming commands, so no region has a "
     "membership in it; the table still holds three regions, which is what "
     "distinguishes 'not yet named here' from 'no regions exist'",
     "a historical revision is answered as it was, and the provenance says so "
     "rather than quietly answering about the head"),
    ("semantics", "a_read_never_mints_a_membership", "QUERY.SEMANTIC_REGIONS",
     "named_domain", "semantics_orphan_region",
     {"regions": 3, "table_total": 4, "membership_keys_unchanged": True,
      "orphan_absent_from_rows": True, "orphan_membership_absent": True,
      "every_model_answered": True},
     "a fourth region is placed in the table with no membership at any revision; "
     "`RegionTable.membership()` would create one as a side effect of being "
     "asked, so if any read model used it the (orphan, head) key would appear -- "
     "the region-count/table-total gap and the unchanged key set prove it did not",
     "the documented purity rule is proven positively: a region with no "
     "membership still has none after all ten models have run"),

    # -- 5. dependencies and stale state (§15.9.5, §3.11) ----------------
    ("dependencies", "the_chain_is_the_plan_order", "QUERY.DEPENDENCIES",
     "named_domain", "dependencies_named_domain",
     {"chain": CHAIN, "authoring_document": "CURRENT", "evaluated_geometry": "CURRENT",
      "semantic_memberships": "CURRENT", "validation_evidence": "CURRENT",
      "geometry_publication": "STALE", "mesh_revision": "STALE",
      "solver_case_revision": "STALE", "result_revision": "STALE",
      "report_revision": "STALE", "stale_count": 5, "publishable": True,
      "touched_objects": [], "invalid_objects": [], "unhealthy_regions": [],
      "blocking_findings": [], "external_mutations": False,
      "ungoverned_mutations": False, "revision_status": "committed",
      "ancestry_depth": 3, "revision_count": 4, "open_drafts": []},
     "the chain is transcribed from §3.11, not imported from the code under "
     "test; on a recomputed, fully named, gate-clear document the first four "
     "artifacts are current and everything from publication onward is stale by "
     "§3.14's conservative rule; three commands on a root revision give an "
     "ancestry of depth 3 over four revisions",
     "the §3.11 chain is reported in the Master Plan's order, with the four "
     "upstream artifacts current on evidence and the five downstream ones "
     "conservatively stale"),
    ("dependencies", "a_touched_feature_makes_geometry_stale", "QUERY.DEPENDENCIES",
     "named_box", "dependencies_touched",
     {"touched_objects": ["Block"], "authoring_document": "STALE",
      "evaluated_geometry": "STALE", "semantic_memberships": "CURRENT",
      "publishable": False, "stale_includes_downstream": True,
      "inventory_touched_count": 1},
     "exactly one object is touched, so the authoring document and the evaluated "
     "geometry are stale; nothing was said about the memberships, so they stay "
     "current -- invalidation flows forward along the chain, not sideways",
     "§3.11's rule that a stale artifact must never be silently treated as "
     "current, checked against a feature the check itself touched"),
    ("dependencies", "a_blocking_gate_makes_evidence_stale", "QUERY.DEPENDENCIES",
     "named_box", "dependencies_duplicate_export",
     {"blocking_findings": ["NAME.DUPLICATE_EXPORT"], "validation_evidence": "STALE",
      "semantic_memberships": "CURRENT", "evaluated_geometry": "CURRENT",
      "authoring_document": "CURRENT", "publishable": False,
      "touched_objects": []},
     "two published regions are driven onto one export name -- the way a reload "
     "reaches it, since the Facade refuses to create it -- so one gate blocks; "
     "the geometry never moved, so only the validation evidence goes stale",
     "a gate failure invalidates the validation evidence and nothing upstream of "
     "it, and the failing finding ID is returned as the evidence"),
    ("dependencies", "an_empty_membership_makes_memberships_stale", "QUERY.DEPENDENCIES",
     "named_box", "dependencies_empty_membership",
     {"unhealthy_region_count": 1, "semantic_memberships": "STALE",
      "validation_evidence": "STALE", "evaluated_geometry": "CURRENT",
      "authoring_document": "CURRENT", "publishable": False},
     "the inlet's membership is emptied, so exactly one of two regions is "
     "unhealthy; an empty membership is a semantic failure, not a geometric one, "
     "so evaluated geometry stays current while memberships and the evidence "
     "that rests on them do not",
     "a published region that owns no geometry is reported as an unhealthy "
     "membership rather than as a valid empty one"),

    # -- 6. validation (§15.9.6, §12.16) ---------------------------------
    ("validation", "a_complete_partition_has_no_blockers", "QUERY.VALIDATION",
     "named_domain", "validation_named_domain",
     {"findings": 1, "blocking": 0, "warnings": 1, "auto_repairable": 0,
      "publishable": True, "blocking_ids": [], "summary": {"warning": 1},
      "finding_ids": ["SEMANTIC.CRITICAL_UNREVIEWED"], "gates": GATES,
      "gates_not_run": GATES_NOT_RUN},
     "every face and the solid are named exactly once, so no gate fires; the one "
     "finding is the one the construction guarantees -- the inlet is a critical "
     "role and nobody has reviewed it -- and a warning is not a blocker",
     "a clean model produces exactly the one warning its construction implies, "
     "and the query names the two gates it did not run"),
    ("validation", "an_unnamed_model_still_names_the_gates_it_skipped", "QUERY.VALIDATION",
     "bare_box", "validation_bare_box",
     {"findings": 0, "blocking": 0, "warnings": 0, "publishable": True,
      "blocking_ids": [], "gates": GATES, "gates_not_run": GATES_NOT_RUN,
      "unassigned_gate_not_run": True, "fluid_volume_gate_not_run": True},
     "nothing is named, so the five gates that run over published regions have "
     "nothing to examine and report nothing; the gate that would have found six "
     "unassigned faces is one of the two that did not run, and saying so is what "
     "keeps 'no findings' from reading as 'fully checked'",
     "zero findings on an entirely unnamed box is honest only because the "
     "unassigned-face and fluid-volume gates are named as not run"),
    ("validation", "a_duplicate_export_name_blocks", "QUERY.VALIDATION",
     "named_box", "validation_duplicate_export",
     {"findings": 2, "blocking": 1, "warnings": 1, "auto_repairable": 1,
      "publishable": False, "blocking_ids": ["NAME.DUPLICATE_EXPORT"],
      "summary": {"blocking_error": 1, "warning": 1},
      "first_finding_severity": "blocking_error",
      "duplicated_export_name": "inlet", "findings_sorted_by_severity": True},
     "two published regions carry one export name, which is one duplicate gate "
     "failure; the critical-unreviewed warning from the construction is still "
     "there, so two findings, and blocking sorts before warning",
     "§20.5's 100%-detection target for duplicate export names, read through the "
     "query rather than through the publication gate"),
    ("validation", "an_over_assigned_face_blocks", "QUERY.VALIDATION",
     "named_box", "validation_overlap",
     {"findings": 2, "blocking": 1, "publishable": False,
      "blocking_ids": ["PARTITION.OVERLAP"], "overlap_entity_is_a_face": True,
      "region_count": 4},
     "a fourth published region claims a face the wall patch already holds, so "
     "exactly one face is claimed twice; nothing is unassigned, because the face "
     "is over-assigned rather than orphaned",
     "one face claimed by two published patches is the single blocker, and the "
     "finding names the face"),
    ("validation", "an_empty_published_region_blocks", "QUERY.VALIDATION",
     "named_box", "validation_empty_region",
     {"findings": 2, "blocking": 1, "publishable": False,
      "blocking_ids": ["NAME.EMPTY_REGION"], "empty_region_count": 1,
      "region_count": 2},
     "the inlet's membership is emptied while the region stays published, so "
     "exactly one published region owns nothing",
     "§20.5's 100%-detection target for empty published regions, read through "
     "the query"),

    # -- 7. capability discovery (§15.9.7, §15.6, §3.10) -----------------
    ("capabilities", "every_matrix_row_is_discoverable", "QUERY.CAPABILITIES",
     "named_box", "capabilities_all",
     {"matrix_total_equals_csv_rows": True, "operations_equal_matrix_total": True,
      "rows_sorted_by_operation_id": True, "release_classes_match_csv": True,
      "families_match_csv": True, "profile": "standard", "mode": "standard",
      "filter_release_class": None, "certified_never_exceeds_operations": True},
     "the Capability Assurance Matrix CSV is parsed independently of the read "
     "model and its row count, release-class histogram and family list are "
     "compared against the payload; a model that dropped or invented a row "
     "would disagree with the file",
     "the whole matrix is discoverable through the query, checked against the "
     "CSV rather than against the query's own previous answer"),
    ("capabilities", "inherited_availability_is_never_certified", "QUERY.CAPABILITIES",
     "named_box", "capabilities_inherited",
     {"rows_present": True, "certified": 0, "every_row_is_inherited": True,
      "filter_release_class": "inherited", "fewer_than_unfiltered": True},
     "§3.10: inherited availability must not be presented as FoamCAD "
     "certification, so every row in the inherited class must report "
     "certified=false -- a single certified inherited row would break the rule",
     "filtering to the inherited release class returns rows, and not one of "
     "them claims certification"),
    ("capabilities", "the_runtime_names_what_it_actually_bound", "QUERY.CAPABILITIES",
     "named_box", "capabilities_bound",
     {"bound_equals_registered": True, "unbound_v1_excludes_bound": True,
      "unbound_v1_nonempty": True, "bound_nonempty": True,
      "every_bound_row_is_in_the_matrix": True},
     "the check registers exactly the naming and publish command modules and "
     "keeps the operation IDs those registrations returned; the payload's "
     "bound_operations must be that set exactly, and the unbound-V1 list must "
     "be disjoint from it",
     "§3.10's distinction between what the matrix says exists and what this "
     "runtime can actually run, checked against the registrations themselves"),
    ("capabilities", "an_unknown_release_class_is_refused", "QUERY.CAPABILITIES",
     "named_box", "capabilities_bad_filter",
     {"answered": False, "reason": "bad_request", "remedy_lists_valid_classes": True},
     "'not_a_release_class' is not one of the matrix's classes; answering it "
     "with an empty list would say 'no operations are in that class', which is "
     "a claim about a class that does not exist",
     "a filter naming a class that does not exist is refused BAD_REQUEST with "
     "the valid classes as the remedy"),

    # -- 8. revision comparison (§15.9.8, §16.5) -------------------------
    ("revisions", "three_new_regions_appear_in_the_delta", "QUERY.REVISION_COMPARISON",
     "named_domain", "revisions_root_to_head",
     {"identical_revision": False, "changed": True, "regions_added": 3,
      "regions_removed": 0, "membership_changed": 0, "regions_unchanged": 0,
      "left_is_ancestor_of_right": True, "right_is_ancestor_of_left": False,
      "common_ancestor_is_left": True, "left_distance_to_ancestor": 0,
      "right_distance_to_ancestor": 3, "validation_changed": True,
      "validation_before": "STALE", "validation_after": "PUBLISHABLE",
      "added_ids_are_sorted": True},
     "three naming commands on the root revision add three regions and remove "
     "none; the left revision is the right's ancestor three steps back, so it is "
     "its own common ancestor at distance 0 and the head is at distance 3",
     "what three real commands changed between two revisions, over a graph the "
     "commands themselves built"),
    ("revisions", "a_revision_compared_with_itself_has_no_delta",
     "QUERY.REVISION_COMPARISON", "named_domain", "revisions_self",
     {"identical_revision": True, "changed": False, "regions_added": 0,
      "regions_removed": 0, "membership_changed": 0,
      "left_is_ancestor_of_right": True, "right_is_ancestor_of_left": True,
      "left_distance_to_ancestor": 0, "right_distance_to_ancestor": 0,
      "parameters_empty": True, "operations_empty": True},
     "a revision is trivially its own ancestor at distance zero, and nothing "
     "differs between a thing and itself",
     "the degenerate comparison is answered rather than special-cased, and it "
     "reports no change of any kind"),
    ("revisions", "a_display_rename_moves_no_region", "QUERY.REVISION_COMPARISON",
     "named_box", "revisions_display_rename",
     {"regions_added": 0, "regions_removed": 0, "membership_changed": 0,
      "regions_unchanged": 1, "changed": False,
      "right_distance_to_ancestor": 1, "common_ancestor_is_left": True,
      "sem_id_survives": True, "display_name_after": "Inlet A"},
     "§12.2: a display rename does not change the semantic ID, so the one region "
     "is present on both sides and appears in neither the added nor the removed "
     "list; the rename advanced the graph by exactly one revision",
     "renaming what a region is called is not adding or removing a region, and "
     "the comparison must not say it is"),
    ("revisions", "a_comparison_without_two_revisions_is_refused",
     "QUERY.REVISION_COMPARISON", "named_box", "revisions_bad_request",
     {"missing_right_answered": False, "missing_right_reason": "bad_request",
      "wrong_kind_answered": False, "wrong_kind_reason": "bad_request",
      "absent_revision_answered": False, "absent_revision_reason": "not_found"},
     "a comparison needs two revision IDs; one is missing, a surface-region ID "
     "is not a revision at all, and a well-formed revision ID from no graph is "
     "in no graph -- three different fixes, so a missing parameter and a "
     "mistyped one are BAD_REQUEST while an unknown one is NOT_FOUND",
     "the three ways a comparison can be unaskable are refused distinctly"),

    # -- 10. publication status (§15.9.10, §3.7, §16.5) ------------------
    ("publication", "an_unpublished_head_reports_readiness_only",
     "QUERY.PUBLICATION_STATUS", "named_domain", "publication_unpublished",
     {"publications": 0, "latest_publication": None, "gates_clear": True,
      "publishable": True, "has_published_regions": True, "blocking": [],
      "blocking_count": 0, "revision_status": "committed",
      "published_regions": 3, "externally_modified": False,
      "developer_modified": False, "provider_bound": False, "revisions": 4},
     "nothing has been published, so the history is empty; the head is "
     "committed, gate-clear and holds three published regions, so the readiness "
     "half says it could be -- two questions a client conflates at its peril",
     "history and readiness are answered separately: no publications yet, and a "
     "head that would pass the gates"),
    ("publication", "a_bound_publication_is_reported_with_its_id",
     "QUERY.PUBLICATION_STATUS", "named_domain", "publication_bound",
     {"publications": 1, "latest_id_is_the_minted_id": True, "latest_is_head": True,
      "revision_status": "published", "validation_status": "PUBLISHED",
      "gates_clear": True, "has_published_regions": True,
      "publication_revision_is_head": True},
     "the check mints the publication ID itself and binds it to the head, so the "
     "reported ID must be that exact ID; §16.5 makes the binding atomic, so the "
     "revision's status and validation status move with it",
     "a publication bound to an immutable revision is reported with the ID it "
     "was bound to, not with one the read model chose"),
    ("publication", "a_blocked_head_is_not_reported_ready", "QUERY.PUBLICATION_STATUS",
     "named_box", "publication_blocked",
     {"gates_clear": False, "publishable": False,
      "blocking": ["NAME.DUPLICATE_EXPORT"], "blocking_count": 1,
      "has_published_regions": True, "publications": 0},
     "one gate blocks, so readiness must be false and must carry the finding it "
     "rests on; §3.11 forbids presenting a stale or blocked state as current, "
     "which a bare boolean could not distinguish from a clean one",
     "readiness carries the evidence it rests on rather than a bare boolean, so "
     "a blocked head cannot be rendered as a green panel"),

    # -- 11. job status (§15.9.11, §15.7, §21.1) -------------------------
    ("jobs", "the_journal_accounts_for_every_command", "QUERY.JOB_STATUS",
     "named_domain", "jobs_named_domain",
     {"journal_entries": 3, "by_command": {"SEM.SURFACE.CREATE": 2,
                                           "SEM.VOLUME.CREATE": 1},
      "by_status": {"COMMITTED": 3}, "by_actor": {"user": 3},
      "recent": 3, "jobs": 0, "provider_bound": False,
      "ungoverned_mutations": False, "external_mutations": False,
      "journal_matches_commands_run": True},
     "the check runs exactly three commands -- two surface creations and one "
     "volume creation -- all as the user and all committed, so the journal "
     "histogram is fixed by the construction and not by the journal",
     "§21.1's record of what actually ran is readable without holding a "
     "JobManager, and it matches the commands the check itself issued"),
    ("jobs", "an_idle_runtime_reports_nothing_rather_than_inventing",
     "QUERY.JOB_STATUS", "bare_box", "jobs_bare_box",
     {"journal_entries": 0, "by_command": {}, "by_status": {}, "by_actor": {},
      "recent": 0, "jobs": 0, "provider_bound": False,
      "ungoverned_mutations": False, "external_mutations": False},
     "no command has been executed and no job service is bound, so every count "
     "is zero; the model answers rather than refusing, because 'nothing has run' "
     "is a true and useful answer",
     "a runtime that has done nothing reports zero of everything, and still "
     "answers rather than refusing"),
    ("jobs", "a_bound_job_service_is_reported_in_a_stable_order",
     "QUERY.JOB_STATUS", "named_domain", "jobs_provider",
     {"provider_bound": True, "jobs": 2, "ok": 1, "rolled_back": 1, "cancelled": 0,
      "job_ids": ["job-a", "job-b"], "journal_entries": 3,
      "supplied_out_of_order": True, "first_job_ok": True,
      "second_job_rolled_back": True},
     "the provider is handed two jobs in the order job-b then job-a, one "
     "successful and one rolled back; §20.5's byte-identical target means the "
     "payload must sort them by job ID whatever order they arrived in",
     "an injected job service is reported alongside the journal, deterministically "
     "ordered rather than in provider order"),
]


def _yaml_block(mapping: dict, indent: str = "  ") -> str:
    return "".join(f"{indent}{key}: {json.dumps(value)}\n" for key, value in mapping.items())


def main() -> int:
    failures: list[str] = []
    families: dict[str, list[dict]] = {}

    print("=" * 72)
    print("Authoring corpus/query (§15.9 read models)")
    print("=" * 72)

    for family, name, operation, fixture, scenario, expect, derivation, description in CASES:
        model, model_version = MODELS[operation]
        case_id = f"query.{family}.{name}"
        case_dir = _ROOT / family / name

        _write(
            case_dir / "case.yaml",
            "# FoamCAD-authored (artifact 5 §4). Read-model truth is fixed by\n"
            "# construction, NOT read from the read model under test.\n"
            "#   Regenerate: python corpus/query/authoring/author_cases.py\n"
            f"case_id: {case_id}\n"
            f"operation: {operation}\n"
            f"model: {model}\n"
            f"model_version: {model_version}\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f"description: {json.dumps(description)}\n"
            f"derivation: {json.dumps(derivation)}\n"
            "input:\n"
            f"  fixture: {fixture}\n"
            f"  scenario: {scenario}\n"
            "expect:\n"
            + _yaml_block(expect)
            + "tolerance_basis:\n"
            f"  derived_tol_rel: {DERIVED_TOL_REL}\n"
            "  note: \"numeric goldens are closed-form; never read from the query\"\n"
            "determinism:\n  repeat: 2\n  identical: true\n",
        )

        _write(
            case_dir / "expected" / "truth.json",
            json.dumps(
                {
                    "case_id": case_id,
                    "operation": operation,
                    "model": model,
                    "model_version": model_version,
                    "fixture": FIXTURES[fixture],
                    "fixture_id": fixture,
                    "scenario": scenario,
                    "expect": expect,
                    "derivation": derivation,
                    "tolerance_basis": {
                        "derived_tol_rel": DERIVED_TOL_REL,
                        "note": "numeric goldens are closed-form; never read from the query",
                    },
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )

        families.setdefault(family, []).append(
            {
                "case": name,
                "operation": operation,
                "model": model,
                "model_version": model_version,
                "fixture": fixture,
                "scenario": scenario,
                "description": description,
            }
        )
        print(f"  {family}/{name:<48} {operation}")

    for family, rows in sorted(families.items()):
        _write(
            _ROOT / family / "INDEX.json",
            json.dumps(sorted(rows, key=lambda row: row["case"]), indent=2, sort_keys=True) + "\n",
        )

    for family, name, *_ in CASES:
        for artefact in (
            _ROOT / family / name / "case.yaml",
            _ROOT / family / name / "expected" / "truth.json",
        ):
            if not artefact.exists():
                failures.append(f"{family}/{name}: {artefact.name}")
    for family in families:
        if not (_ROOT / family / "INDEX.json").exists():
            failures.append(f"{family}: INDEX.json")

    scenarios = [scenario for _, _, _, _, scenario, *_ in CASES]
    if len(set(scenarios)) != len(scenarios):
        duplicates = sorted({s for s in scenarios if scenarios.count(s) > 1})
        failures.append(f"duplicate scenario name(s): {duplicates}")

    print("\n" + "=" * 72)
    if failures:
        print(f"FAILED: {failures}")
    else:
        print(f"AUTHORED {len(CASES)} query cases in {len(families)} families into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
