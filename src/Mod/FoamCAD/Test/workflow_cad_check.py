# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run Master Plan §18's CAD user journeys end to end, as journeys.

§18 specifies five workflows as step sequences. Nothing in this tree referenced
§18 before this file: every operation is certified individually against the
corpus, which proves each step, and proves nothing about the arrows between
them. Those arrows are a separate claim and the one a user actually depends on.
Individually-correct operations fail to chain when one step's output is not the
next step's input, when a review state raised by step N blocks step N+2, or
when the parameter a step produces is not the parameter the next step accepts.

This check covers the two CAD journeys:

  §18.1 General CAD creation
      Create document -> Create sketch -> Constrain and dimension
      -> Extrude/revolve/sweep/loft -> Add or subtract features
      -> Directly edit where convenient -> Assign part/body names
      -> Save or export CAD

  §18.2 Imported CAD direct editing
      Import STEP -> Inspect units and bodies -> Select face
      -> Pull/move/replace/fill -> Remove holes and rounds
      -> Split/merge bodies -> Validate -> Save FoamCAD model

Each journey is ONE continuous session: one document, one Facade, one revision
graph, the steps run in §18's order, and each step is handed the real identifier
the previous step produced. Nothing is re-created to make a later step work.

§18.1 is also the concrete test of §3.4 -- "a user who only wants to model a
part must never be forced through the CFD workflow" -- so its validation step
asks for a CAD validation, not a CFD one, and the journey names a body and a
face without ever declaring a fluid volume.

What this asserts that the corpus checks do not:

  * The JOURNEY, not the operation. corpus/cad/feature already proves CAD.PAD
    pads. What is unproven is that the sketch the user constrained is the sketch
    the pad consumed, that a direct edit survives the step after it, and that a
    name assigned mid-journey still points at the right geometry at the end.
  * Identity carried through. Each journey names one face as early as the model
    allows and audits it after every later step. §18 does not say when to name;
    naming at the last step would prove nothing about §12.13 propagation, so the
    name goes on early and is followed. That property is what the whole product
    rests on.
  * Closed-form geometry at the end of each journey, derived from the
    construction arithmetic stated in the code, never read back from the
    implementation.
  * A real reopen. §18.1 ends at "Save or export CAD" and §18.2 at "Save FoamCAD
    model". A journey that ends by writing a file nobody reads back has not been
    tested to its last step, so both journeys reopen what they wrote and assert
    the geometry AND the names survived.

Neither journey can be completed as §18 writes it. Four steps have no committed
operation that performs them, and each is PINNED: an assertion states the gap is
still open, so the check stays green while the product stands still and goes RED
the day somebody closes one -- with a message saying the capability arrived and
the pin should be promoted, not that something broke. The four are listed in
`_GAPS`, printed in full at the end of every run, and `main` asserts that every
listed gap is backed by a pin that actually ran. Narrated gaps rot; pinned ones
cannot.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/workflow_cad_check.py
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import (  # noqa: E402
    OperationJournal,
    RevisionGraph,
    load_from_document,
    save_to_document,
)
from foamcad.semantic import RegionTable  # noqa: E402

INFO = "     ->"

_failures: list[str] = []
_counter = [0]


def check(condition, description) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def note(text: str) -> None:
    print(f"{INFO} {text}")


# ------------------------------------------------------------ pinned gaps
#
# Four §18 steps have no committed operation that performs them as written.
# They are not defects this check can fix and not decisions it can take -- each
# needs a scope call: a matrix row for save/export, a review step in §18, a
# CAD.SKETCH.CONSTRAIN that takes an existing sketch, a way to address a split's
# regions. But a check that simply fails on them forever destroys its own
# signal: after a week nobody reads which check is red or why, and a real
# regression lands in the noise.
#
# So each gap is PINNED rather than narrated. The check asserts the gap is STILL
# THERE. While it is, the assertion passes and prints the gap in full. When
# somebody implements the capability, the assertion FAILS and says so in those
# words -- "the capability arrived, promote this" -- rather than reading like a
# breakage. An [INFO] line that merely describes a gap rots silently the moment
# the product moves; an assertion that the gap persists cannot.
#
# The wording of each gap is deliberately unchanged from when it was found. It
# is the most valuable output of this file and must not soften with retelling.

_GAPS: dict[str, str] = {
    "GAP-2": (
        "§18.1 steps 5-6 and §18.2 steps 4-5 commit as REQUIRES_REVIEW, and "
        "neither §18.1 nor §18.2 contains a review step to clear it. §12.15's "
        "conservatism is defensible per operation -- an incorrect automatic "
        "remap is worse than asking -- but the sequence as printed inherits "
        "unresolved state all the way into publication with no listed remedy. "
        "SEM.REVIEW.RESOLVE exists; §18 never names it."
    ),
}

#: Which gaps the journeys actually reached this run. A gap that stays in _GAPS
#: while no assertion exercises it is back to being narration, so `main` checks
#: this covers _GAPS exactly.
_gaps_exercised: set[str] = set()


def pinned_gap(still_open: bool, gap_id: str, what: str, evidence: str) -> bool:
    """Assert that a known §18 gap is STILL open.

    Passing means the product still cannot perform the step -- which is a fact
    this check exists to hold, not an endorsement of it. Failing means somebody
    closed the gap, and the message says exactly that so the reader does not go
    hunting for a regression that did not happen.
    """
    _gaps_exercised.add(gap_id)
    if still_open:
        return check(True, f"{gap_id} still open -- {what} ({evidence})")
    return check(
        False,
        f"{gap_id} IS NO LONGER OPEN -- {what}. Nothing regressed: the "
        f"capability arrived ({evidence}). Promote this pinned gap into a real "
        f"assertion of the §18 step, and delete {gap_id} from _GAPS.",
    )


# --------------------------------------------------------------- session


class Session:
    """One journey: one document, one Facade, one revision graph.

    Deliberately not a fresh Facade per step. §18's claim is about a sequence
    run in a single sitting, and a check that rebuilt the world between steps
    would be certifying the operations again rather than the arrows between
    them.
    """

    def __init__(self, name: str):
        self.doc = FoamApp.newDocument(name)
        self.doc_name = self.doc.Name
        self.graph = RevisionGraph(root_actor="user")
        self.regions = RegionTable()
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=self.doc,
        )
        register_cad(self.facade)
        register_prep(self.facade)
        register_direct(self.facade)
        register_naming(self.facade)
        register_publish(self.facade)

    def run(self, command_id, **params):
        _counter[0] += 1
        return self.facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"workflow-{_counter[0]}",
                params=params,
            )
        )

    def measure(self, ident):
        result = self.run("CAD.MEASURE", target=ident)
        if not result.succeeded or not result.artifacts:
            return None
        return result.artifacts[0].payload

    def close(self):
        try:
            FoamApp.closeDocument(self.doc_name)
        except Exception:  # noqa: BLE001 - teardown must never mask a finding
            pass


def _q(value):
    return Quantity(value, "mm")


def advanced(result) -> bool:
    """Did the command produce a revision the journey can build on?

    A command that ends REQUIRES_REVIEW has still done the geometry work and
    still created objects, so the journey continues from it -- but it is NOT a
    success, and every caller says which of the two it got. Treating review as
    success is precisely how a compositional break hides.
    """
    return result.status in (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW)


def _review_reasons(result) -> str:
    """Why the command stalled, from its own impacts.

    "REQUIRES_REVIEW" alone tells a reader nothing about which region stalled,
    which is the only part of the status worth reading.
    """
    reasons = sorted(
        {
            f"{impact.effect}: {impact.note}"
            for impact in result.semantic_impacts
            if impact.effect != "modified"
        }
    )
    return "; ".join(reasons)[:200] or (result.message or "")[:200]


def check_step_committed(result, label) -> bool:
    """A §18 step that must reach COMMITTED, because nothing stops it.

    Used for the steps that carry no reconciliation risk. Where a step DOES
    stall on §12.15, `check_step_stalls_on_review` pins it instead -- the two
    are different claims and a single helper would blur them.
    """
    if result.status is LifecycleState.REQUIRES_REVIEW:
        return check(
            False,
            f"{label} entered REQUIRES_REVIEW, and §18 lists no review step to "
            f"clear it ({_review_reasons(result)})",
        )
    return check(result.succeeded, f"{label} committed ({result.status.value})")


def check_step_stalls_on_review(result, label) -> bool:
    """GAP-2, pinned at one §18 step: this step still stalls the journey.

    The operation did its geometry work and the journey builds on it, so this
    is not an operation failure -- it is a SEQUENCE failure, and pinning it here
    keeps that distinction where a reader will meet it. If this step ever
    commits, either §12.15 grew confident enough to map without asking or §18
    gained the review step it lacks; both are the capability arriving, and both
    should be promoted into a plain `check_step_committed`.
    """
    return pinned_gap(
        result.status is LifecycleState.REQUIRES_REVIEW,
        "GAP-2",
        f"{label} still commits as REQUIRES_REVIEW with no §18 step to clear it",
        _review_reasons(result) or result.status.value,
    )


def created_id(result):
    return result.created[0].identifier if result.created else None


def artifact(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return None


def finding_summary(findings) -> str:
    """`PARTITION.UNASSIGNED_FACE x38`, not thirty-eight copies of the string.

    A report that repeats one id per offending face is unreadable in a check
    line and hides how many DISTINCT gates fired, which is the number that says
    what is actually wrong.
    """
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding["id"]] = counts.get(finding["id"], 0) + 1
    return ", ".join(f"{k} x{v}" for k, v in sorted(counts.items())) or "none"


# ------------------------------------------------------------- geometry


def face_index_with_normal(doc, ident, normal, *, at=None, axis=None):
    """1-based index of the planar face pointing along `normal`.

    Selected geometrically rather than by a remembered index, because the whole
    point of these journeys is that indices are renumbered by the steps in
    between. `at`/`axis` disambiguate the two faces of a prism that share a
    normal direction only when the shape has both.
    """
    shape = doc.getObject(ident).Shape
    best = None
    for i, face in enumerate(shape.Faces, start=1):
        if type(getattr(face, "Surface", None)).__name__ != "Plane":
            continue
        try:
            n = face.normalAt(0, 0)
        except Exception:  # noqa: BLE001 - unparameterised face is not a candidate
            continue
        if max(abs(n.x - normal[0]), abs(n.y - normal[1]), abs(n.z - normal[2])) > 1e-6:
            continue
        if at is not None and axis is not None:
            centre = face.CenterOfMass
            if abs(getattr(centre, axis) - at) > 1e-6:
                continue
        if best is None or face.Area > shape.Faces[best - 1].Area:
            best = i
    return best


def vertical_edge_indices(doc, ident):
    """1-based indices of edges parallel to Z (both vertices share x and y)."""
    shape = doc.getObject(ident).Shape
    out = []
    for i, edge in enumerate(shape.Edges, start=1):
        vs = edge.Vertexes
        if len(vs) != 2:
            continue
        a, b = vs
        if abs(a.X - b.X) < 1e-7 and abs(a.Y - b.Y) < 1e-7 and abs(a.Z - b.Z) > 1e-7:
            out.append(i)
    return out


def close_to(got, want, tol_rel, label):
    rel = abs(got - want) / abs(want) if want else abs(got)
    return check(rel <= tol_rel, f"{label}: {got:.6f} vs closed-form {want:.6f} (rel {rel:.2e})")


# ----------------------------------------------------------- identity


def resolve_region_face(session, sem_id):
    """The (object, face) a named region points at in the CURRENT revision.

    This is the question the whole product rests on: after the steps in between
    have renumbered faces and replaced the owning object, does the name still
    reach the geometry the user attached it to? Returns None when the region has
    no member in the head revision -- which is a lost name, not an empty answer.
    """
    membership = session.regions.memberships.get((sem_id, session.graph.head))
    if membership is None or not membership.members:
        return None
    ref = membership.members[0]
    obj = session.doc.getObject(ref.object_name)
    if obj is None or not ref.subelement.startswith("Face"):
        return None
    index = int(ref.subelement[4:])
    faces = obj.Shape.Faces
    if not 1 <= index <= len(faces):
        return None
    return obj, faces[index - 1], ref


def audit_identity(session, sem_id, label, want_area, tol_rel, *, on=None):
    """Report where a named region currently points, and whether it is right.

    Two separate questions, asserted separately because they fail separately.
    The area says whether the name reaches the geometry it was attached to; `on`
    says whether it reaches it on the body the journey is now working with. A
    region can satisfy the first while failing the second -- pointing with
    perfect confidence at a face of a body two steps back, which is a name that
    looks healthy and describes something the user has stopped editing.
    """
    region = session.regions.regions.get(sem_id)
    if region is None:
        return check(False, f"{label}: the region no longer exists in the table")
    resolved = resolve_region_face(session, sem_id)
    if resolved is None:
        membership = session.regions.memberships.get((sem_id, session.graph.head))
        status = membership.status.value if membership is not None else "no membership"
        return check(
            False,
            f"{label}: {region.display_name!r} no longer resolves to a face "
            f"(membership status: {status})",
        )
    obj, face, ref = resolved
    rel = abs(face.Area - want_area) / want_area
    ok = check(
        rel <= tol_rel,
        f"{label}: {region.display_name!r} -> {ref.object_name}.{ref.subelement}, "
        f"area {face.Area:.6f} vs closed-form {want_area:.6f} (rel {rel:.2e})",
    )
    if on is not None:
        ok = check(
            ref.object_name == on,
            f"{label}: it points at the journey's current body and not a "
            f"superseded one (expected {on!r}, points at {ref.object_name!r})",
        ) and ok
    return ok


# --------------------------------------------------- the save/export step


def export_through_facade(session: Session, step_label: str, path: Path,
                          obj_name: str, volume: float, tol: float) -> bool:
    """§18's persistence step, through the Facade (GAP-3, now closed).

    GAP-3 was pinned here while no `project_document` row wrote anything; the
    DOC.EXPORT.* family closed it. The step is now RUN, not narrated: the body
    is exported as STEP through the Facade, the file and its receipt must
    exist, and the file must read back at the closed-form volume.
    """
    registry = CapabilityRegistry.from_csv()
    exports = sorted(
        c.operation_id for c in registry
        if c.capability_family == "project_document" and ".EXPORT." in c.operation_id
    )
    if not check("DOC.EXPORT.STEP" in exports,
                 f"{step_label}: a project_document row writes CAD ({exports})"):
        return False
    result = session.run("DOC.EXPORT.STEP", path=str(path), objects=[obj_name])
    if not check(result.succeeded, f"{step_label}: DOC.EXPORT.STEP ({result.status.value})"):
        note(result.message)
        return False
    receipt = artifact(result, "export")
    ok = check(path.exists() and receipt is not None,
               f"{step_label}: the file and its receipt were written")
    if ok:
        return close_to(abs(Part.read(str(path)).Volume), volume, tol,
                        f"{step_label}: exported STEP read-back volume") and ok
    return ok


# ============================================================== §18.1
#
# Closed-form arithmetic for the whole journey, stated here so every assertion
# below is derived from the construction rather than from what the kernel
# returned. CAD.SKETCH.CONSTRAIN centres its rectangle on the sketch origin, so
# the profile spans x in [-W/2, W/2], y in [-H/2, H/2].
#
#   profile          W = 40, H = 25            -> pad footprint 1000 mm2
#   pad              L = 10                    -> 40*25*10        = 10000 mm3
#   subtract step    10 (x) * 25 (y) * 4 (z)   ->      -1000      =  9000 mm3
#   pull top face    750 mm2 * 5 mm            ->      +3750      = 12750 mm3
#
# The cut tool deliberately overhangs the pad on every face except the two that
# form the step, so the only coincident geometry is the cut's own new faces.
# The bottom face (z = 0) is untouched by every step after the pad, which is why
# it, and not the top face, carries the journey's identity: if a name on
# unchanged geometry does not survive, that is a defect and not a description.

W_18_1 = 40.0
H_18_1 = 25.0
L_18_1 = 10.0
STEP_X_18_1 = 10.0   # how far the subtracted step reaches in x
STEP_Z_18_1 = 4.0    # how deep it cuts from the top face
PULL_18_1 = 5.0

PAD_V_18_1 = W_18_1 * H_18_1 * L_18_1
CUT_V_18_1 = PAD_V_18_1 - STEP_X_18_1 * H_18_1 * STEP_Z_18_1
TOP_AREA_18_1 = (W_18_1 - STEP_X_18_1) * H_18_1
FINAL_V_18_1 = CUT_V_18_1 + TOP_AREA_18_1 * PULL_18_1
BOTTOM_AREA_18_1 = W_18_1 * H_18_1

#: Prisms and planar booleans only, so OCCT is exact to rounding here.
TOL_18_1 = 1e-9


def journey_general_cad(session: Session, workdir: Path) -> None:
    doc = session.doc

    # -- step 1: Create document ------------------------------------------
    result = session.run("DOC.CREATE")
    check(result.succeeded, f"[1] Create document: DOC.CREATE ({result.status.value})")
    payload = artifact(result, "document")
    check(
        payload is not None and payload["name"] == session.doc_name,
        f"[1] the command reports the session's own document ({payload})",
    )

    # -- step 2: Create sketch --------------------------------------------
    made = session.run("CAD.SKETCH.CREATE", plane="XY", name="Profile")
    if not check(made.succeeded, f"[2] Create sketch: CAD.SKETCH.CREATE ({made.status.value})"):
        note(made.message)
        return
    sketch_id = created_id(made)
    check(
        doc.getObject(sketch_id).GeometryCount == 0,
        f"[2] the new sketch is empty and awaiting geometry ({sketch_id})",
    )

    # -- step 3: Constrain and dimension ----------------------------------
    #
    # The arrow §18.1 draws is "Create sketch -> Constrain and dimension": the
    # sketch made by step 2 is the subject of step 3. That is the composition
    # this asserts, and it is the first place the journey can break.
    constrained = session.run(
        "CAD.SKETCH.CONSTRAIN", sketch=sketch_id, target=sketch_id,
        plane="XY", width=_q(W_18_1), height=_q(H_18_1), name="ProfileDim",
    )
    if not check(
        constrained.succeeded,
        f"[3] Constrain and dimension: CAD.SKETCH.CONSTRAIN ({constrained.status.value})",
    ):
        note(constrained.message)
        return
    # GAP-1, promoted. This was pinned as "cannot act on step 2's sketch"; the
    # handler now takes `sketch=`, so the pin fired and the journey step it was
    # standing in for is asserted directly.
    #
    # Constraining an existing sketch MODIFIES rather than creates, so the
    # result carries no created entity -- and that envelope change is the
    # evidence, not an inconvenience. The sketch the pad consumes is the sketch
    # step 2 made.
    profile_id = created_id(constrained) or sketch_id
    check(
        profile_id == sketch_id,
        f"[3] Constrain and dimension acted on step 2's sketch ({sketch_id}), "
        f"creating no second one",
    )
    check(
        any(ref.identifier == sketch_id for ref in constrained.modified),
        f"[3] and reports it as modified rather than created",
    )
    profile = doc.getObject(profile_id)
    check(
        profile.FullyConstrained,
        f"[3] the profile is fully constrained ({profile.GeometryCount} geometries)",
    )
    bb = profile.Shape.BoundBox
    check(
        abs(bb.XLength - W_18_1) < 1e-9 and abs(bb.YLength - H_18_1) < 1e-9,
        f"[3] the dimensions are the ones asked for "
        f"({bb.XLength:.6f} x {bb.YLength:.6f} vs {W_18_1} x {H_18_1})",
    )

    # -- step 4: Extrude --------------------------------------------------
    # BUG-3023: the 18.1 journey is the Part (direct-edit) chain; body left out would build a PartDesign Body.
    padded = session.run("CAD.PAD", profile=profile_id, length=_q(L_18_1), name="Body", body=False)
    if not check(padded.succeeded, f"[4] Extrude: CAD.PAD ({padded.status.value})"):
        note(padded.message)
        return
    pad_id = created_id(padded)
    # The composition claim, not the operation claim: the pad must have consumed
    # the profile the previous step produced, not some other sketch that happens
    # to be in the document.
    check(
        doc.getObject(pad_id).Base is not None
        and doc.getObject(pad_id).Base.Name == profile_id,
        f"[4] the pad consumed step 3's profile "
        f"({getattr(doc.getObject(pad_id).Base, 'Name', None)} == {profile_id})",
    )
    props = session.measure(pad_id)
    if props is not None:
        close_to(props["volume_mm3"], PAD_V_18_1, TOL_18_1, "[4] pad volume W*H*L")

    # -- identity: named as early as the model allows ---------------------
    #
    # §18.1 puts naming at step 7. Naming there proves nothing about §12.13
    # propagation, because nothing follows it but the save. So the journey
    # attaches its identity here, on the bottom face -- geometry that no later
    # step touches -- and audits it after every step that follows.
    bottom = face_index_with_normal(doc, pad_id, (0.0, 0.0, -1.0))
    if not check(bottom is not None, "[4] located the pad's -Z face to carry identity"):
        return
    named = session.run(
        "SEM.SURFACE.CREATE",
        name="Mounting Face",
        # §3.4: a modelling user must not be pushed into CFD vocabulary to name
        # a face, so this is an analysis group with authoring intent, not a wall
        # awaiting a boundary condition.
        role="analysis_group",
        intent="authoring_geometry",
        members=[f"{pad_id}.Face{bottom}"],
    )
    if not check(
        named.succeeded,
        f"[4+] identity: SEM.SURFACE.CREATE on the -Z face ({named.status.value})",
    ):
        note(named.message)
        return
    face_sem_id = session.regions.find_by_export_name(
        artifact(named, "semantic_region")["export_name"]
    ).sem_id
    audit_identity(session, face_sem_id, "[4+] identity", BOTTOM_AREA_18_1, TOL_18_1,
                   on=pad_id)

    # -- step 5: Add or subtract features ---------------------------------
    tool = session.run(
        "CAD.PRIMITIVE.CREATE", kind="box", name="StepTool",
        length=_q(STEP_X_18_1 + 5.0), width=_q(H_18_1 + 10.0), height=_q(STEP_Z_18_1 + 4.0),
        position=(_q(-W_18_1 / 2.0 - 5.0), _q(-H_18_1 / 2.0 - 5.0), _q(L_18_1 - STEP_Z_18_1)),
    )
    if not check(tool.succeeded, f"[5] subtract: tool box created ({tool.status.value})"):
        note(tool.message)
        return
    cut = session.run(
        "CAD.BOOLEAN.CUT", base=pad_id, tool=created_id(tool), name="Stepped"
    )
    if not check(
        advanced(cut),
        f"[5] Add or subtract features: CAD.BOOLEAN.CUT ({cut.status.value})",
    ):
        note(cut.message)
        return
    check_step_committed(cut, "[5] the subtract")
    cut_id = created_id(cut)
    props = session.measure(cut_id)
    if props is not None:
        close_to(props["volume_mm3"], CUT_V_18_1, TOL_18_1, "[5] volume W*H*L - a*H*d")
    audit_identity(session, face_sem_id, "[5] identity after the cut",
                   BOTTOM_AREA_18_1, TOL_18_1, on=cut_id)

    # -- step 6: Directly edit where convenient ---------------------------
    top = face_index_with_normal(doc, cut_id, (0.0, 0.0, 1.0), at=L_18_1, axis="z")
    if not check(top is not None, "[6] located the stepped body's +Z face"):
        return
    check(
        abs(doc.getObject(cut_id).Shape.Faces[top - 1].Area - TOP_AREA_18_1) < 1e-9,
        f"[6] the +Z face is the closed-form {TOP_AREA_18_1:.6f} mm2 remnant "
        f"({doc.getObject(cut_id).Shape.Faces[top - 1].Area:.6f})",
    )
    pulled = session.run(
        "DIRECT.PULL.PLANAR", base=cut_id, faces=[top],
        distance=_q(PULL_18_1), name="Raised",
    )
    if not check(
        advanced(pulled),
        f"[6] Directly edit: DIRECT.PULL.PLANAR ({pulled.status.value})",
    ):
        note(pulled.message)
        return
    check_step_committed(pulled, "[6] the direct edit")
    body_id = created_id(pulled)
    props = session.measure(body_id)
    if props is not None:
        close_to(props["volume_mm3"], FINAL_V_18_1, TOL_18_1,
                 "[6] volume after the pull")
    audit_identity(session, face_sem_id, "[6] identity after the direct edit",
                   BOTTOM_AREA_18_1, TOL_18_1, on=body_id)

    # -- step 7: Assign part/body names -----------------------------------
    body_named = session.run(
        "SEM.VOLUME.CREATE", name="Bracket Body", role="solid_volume",
        # §3.4 again: a solid the user is modelling is authoring geometry until
        # they choose to publish it, so naming it must not enrol the document in
        # a CFD publication.
        intent="authoring_geometry", members=[body_id],
    )
    if not check(
        advanced(body_named),
        f"[7] Assign part/body names: SEM.VOLUME.CREATE ({body_named.status.value})",
    ):
        note(body_named.message)
        return
    check_step_committed(body_named, "[7] naming the body")
    body_sem_id = session.regions.find_by_export_name(
        artifact(body_named, "semantic_region")["export_name"]
    ).sem_id
    audit_identity(session, face_sem_id, "[7] identity after naming the body",
                   BOTTOM_AREA_18_1, TOL_18_1, on=body_id)

    # §3.4's actual test: the CAD journey validates without ever declaring a
    # fluid volume. If this needs CFD entities, a modelling user has been forced
    # through the CFD workflow to finish a part.
    #
    # stage="authoring" is what a part-only journey asks for. It downgrades
    # §12.16's COMPLETENESS gates -- "every external face is named", "a fluid
    # volume exists" -- to warnings, while every correctness gate still blocks.
    # It is the same stage the Facade already runs after each command.
    #
    # This check originally recorded that no command exposed it, which was the
    # finding: `validate_publication` had taken the argument all along and
    # SEM.VALIDATE hardcoded publication, so a bracket could not be validated
    # without declaring CFD boundaries. The parameter now exists, so the
    # journey asks for it rather than asserting the limitation.
    validation = session.run(
        "SEM.VALIDATE", require_fluid_volume=False, stage="authoring"
    )
    report = artifact(validation, "validation_report")
    if check(report is not None, "[7] SEM.VALIDATE ran on the CAD journey"):
        blocking = [f for f in report["findings"] if f["severity"] == "blocking_error"]
        check(
            not blocking,
            f"[7] §3.4: the part validates with no CFD entities declared "
            f"({finding_summary(blocking)})",
        )

    # -- step 8: Save or export CAD ---------------------------------------
    export_through_facade(session, "[8] Save or export CAD",
                          workdir / "workflow_18_1.step", body_id,
                          FINAL_V_18_1, 2e-6)

    # The native save is still §16.3's persistence pair (a module call, not a
    # Facade command); it is kept so the round-trip below tests the names.
    saved = workdir / "workflow_18_1.FCStd"
    save_to_document(doc, session.regions)
    doc.saveAs(str(saved))
    check(saved.exists(), f"[8] the document was written ({saved.stat().st_size} bytes)")

    FoamApp.closeDocument(session.doc_name)
    reopened = FoamApp.openDocument(str(saved))
    try:
        restored = reopened.getObject(body_id)
        if not check(restored is not None, "[8] round-trip: the body survived reopen"):
            return
        close_to(abs(restored.Shape.Volume), FINAL_V_18_1, TOL_18_1,
                 "[8] round-trip: volume")

        table = load_from_document(reopened)
        check(
            body_sem_id in table.regions
            and table.regions[body_sem_id].display_name == "Bracket Body",
            f"[8] round-trip: the body name survived "
            f"({table.regions[body_sem_id].display_name if body_sem_id in table.regions else 'lost'})",
        )
        face_region = table.regions.get(face_sem_id)
        if check(face_region is not None, "[8] round-trip: the face name survived"):
            membership = table.memberships.get((face_sem_id, session.graph.head))
            if check(
                membership is not None and membership.members,
                f"[8] round-trip: {face_region.display_name!r} kept its members",
            ):
                ref = membership.members[0]
                obj = reopened.getObject(ref.object_name)
                if check(
                    obj is not None and ref.subelement.startswith("Face"),
                    f"[8] round-trip: its member {ref} resolves in the reopened document",
                ):
                    index = int(ref.subelement[4:])
                    faces = obj.Shape.Faces
                    if check(
                        1 <= index <= len(faces),
                        f"[8] round-trip: {ref.subelement} exists on {ref.object_name} "
                        f"({len(faces)} faces)",
                    ):
                        close_to(faces[index - 1].Area, BOTTOM_AREA_18_1, TOL_18_1,
                                 "[8] round-trip: the named face is still the same face")
    finally:
        FoamApp.closeDocument(reopened.Name)


# ============================================================== §18.2
#
# The journey needs an imported STEP with the features §18.2 asks to be removed,
# and the corpus carries no STEP with both a hole and rounds. So one is
# manufactured here, through the Facade like every other shape in this tree, and
# exported. That export is FIXTURE MANUFACTURE, not a journey step: §18.2 begins
# at "Import STEP", and what happens before it is input.
#
#   base box         60 * 40 * 20                       = 48000 mm3
#   4 vertical fillets r = 3        -4 * (1 - pi/4) * 9 * 20
#   through hole     d = 10                  -pi * 25 * 20
#
# Every feature runs the full height, so the solid is a prism and its volume is
# cross-section * height throughout the journey:
#
#   A = 60*40 - 4*(1 - pi/4)*3^2 - pi*5^2
#
#   [1] import                       -> A * 20
#   [4] pull the +Z face by 5        -> A * 25
#   [5] remove the hole              -> (A + pi*25) * 25
#   [5] remove the rounds            -> 60 * 40 * 25 = 60000 mm3   (a plain box)
#   [6] split at x = 30              -> two 30*40*25 = 30000 mm3 regions

BOX_L, BOX_W, BOX_H = 60.0, 40.0, 20.0
ROUND_R = 3.0
HOLE_D = 10.0
PULL_18_2 = 5.0
SPLIT_X = 30.0

CORNER_LOSS = 4.0 * (1.0 - math.pi / 4.0) * ROUND_R**2
HOLE_LOSS = math.pi * (HOLE_D / 2.0) ** 2
AREA_18_2 = BOX_L * BOX_W - CORNER_LOSS - HOLE_LOSS

IMPORT_V_18_2 = AREA_18_2 * BOX_H
PULLED_H_18_2 = BOX_H + PULL_18_2
PULLED_V_18_2 = AREA_18_2 * PULLED_H_18_2
NOHOLE_V_18_2 = (AREA_18_2 + HOLE_LOSS) * PULLED_H_18_2
DEFEATURED_V_18_2 = BOX_L * BOX_W * PULLED_H_18_2
SPLIT_PIECE_V_18_2 = SPLIT_X * BOX_W * PULLED_H_18_2

#: Cylinders and blends, so the kernel's answer is analytic but not exact to the
#: last bit. A part in 1e7 is far tighter than any modelling decision and still
#: catches a wrong feature.
TOL_18_2 = 1e-7


def journey_sketch_on_face(session: Session, workdir: Path) -> None:
    """P12: sketch on a picked planar face, and stay attached to it.

    R5's P12 widened CAD.SKETCH.CREATE past XY/XZ/YZ. That is a governed
    Facade contract change, so it is certified here against a real kernel
    rather than inferred from the GUI's arguments -- the pure half of P12 lives
    in `Test/test_sketch_on_face.py` and cannot see any of this.

    The claim being certified is not "the call returns success". It is that the
    sketch lands ON the face's plane, in the face's orientation, and STAYS
    there when the face moves. The last of those is what separates a real
    attachment from a placement that was merely computed correctly once, and it
    is the only assertion here that would fail on a plausible wrong
    implementation.
    """
    doc = session.doc

    check(session.run("DOC.CREATE").succeeded, "[P12/1] a document to work in")

    made = session.run(
        "CAD.PRIMITIVE.CREATE", kind="box",
        length=_q(40.0), width=_q(30.0), height=_q(20.0), name="Block",
    )
    if not check(made.succeeded, f"[P12/1] a block to sketch on ({made.status.value})"):
        note(made.message)
        return
    block_id = created_id(made)

    # Geometric, not remembered: the top face's index is whatever OCCT says it
    # is, and hard-coding one would certify the index rather than the feature.
    top = face_index_with_normal(doc, block_id, (0, 0, 1))
    if not check(top is not None, "[P12/1] the block has an upward planar face"):
        return
    top_z = doc.getObject(block_id).Shape.Faces[top - 1].CenterOfMass.z

    # -- the original contract still holds ---------------------------------
    datum = session.run("CAD.SKETCH.CREATE", plane="XZ", name="StillWorks")
    check(
        datum.succeeded,
        f"[P12/2] plane= is untouched by the widening ({datum.status.value})",
    )

    # -- a sketch on the picked face ---------------------------------------
    on_face = session.run(
        "CAD.SKETCH.CREATE", support=block_id, support_face=top, name="OnTop",
    )
    if not check(
        on_face.succeeded,
        f"[P12/3] a sketch is created on Face{top} ({on_face.status.value})",
    ):
        note(on_face.message)
        return
    sketch = doc.getObject(created_id(on_face))

    check(
        sketch.MapMode == "FlatFace",
        f"[P12/3] the sketch is mapped flat to the face (MapMode={sketch.MapMode!r})",
    )
    support = list(sketch.AttachmentSupport or [])
    check(
        len(support) == 1 and support[0][0].Name == block_id,
        f"[P12/3] the sketch is attached to the block itself ({support})",
    )
    check(
        bool(support) and tuple(support[0][1]) == (f"Face{top}",),
        f"[P12/3] and to the face that was picked (Face{top})",
    )

    # It landed on the face's plane, not merely somewhere plausible.
    check(
        abs(sketch.Placement.Base.z - top_z) < 1e-7,
        f"[P12/4] the sketch sits in the face's plane "
        f"(z {sketch.Placement.Base.z:.9g} == {top_z:.9g})",
    )
    normal = sketch.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
    check(
        abs(normal.z - 1.0) < 1e-7,
        f"[P12/4] and square to it, not tipped ({[round(v, 9) for v in normal]})",
    )

    # -- the assertion the whole design is for -----------------------------
    #
    # A baked placement passes every check above and fails this one. Growing
    # the block moves its top face up; an attached sketch rides along, and a
    # detached one is left hanging inside the solid.
    doc.getObject(block_id).Height = 35.0
    doc.recompute()
    moved_z = doc.getObject(block_id).Shape.Faces[
        face_index_with_normal(doc, block_id, (0, 0, 1)) - 1
    ].CenterOfMass.z
    check(
        abs(moved_z - top_z) > 1.0,
        f"[P12/5] the face really moved ({top_z:.9g} -> {moved_z:.9g} mm)",
    )
    check(
        abs(sketch.Placement.Base.z - moved_z) < 1e-7,
        f"[P12/5] the sketch followed its face rather than staying behind "
        f"(sketch z {sketch.Placement.Base.z:.9g} == face z {moved_z:.9g})",
    )

    # -- what it refuses ---------------------------------------------------
    #
    # Each of these is a way the widening could have been sloppy, and each
    # refusal must leave the document exactly as it was. The stray-object
    # assertion is the one that catches "validated after addObject".
    cyl = session.run(
        "CAD.PRIMITIVE.CREATE", kind="cylinder",
        radius=_q(5.0), height=_q(10.0), name="Round",
    )
    before = len(doc.Objects)

    if check(cyl.succeeded, "[P12/6] a cylinder to try to sketch on"):
        cyl_id = created_id(cyl)
        faces = doc.getObject(cyl_id).Shape.Faces
        curved = next(
            (i for i, f in enumerate(faces, start=1)
             if type(f.Surface).__name__ != "Plane"),
            None,
        )
        if check(curved is not None, "[P12/6] the cylinder has a curved face"):
            bad = session.run(
                "CAD.SKETCH.CREATE", support=cyl_id, support_face=curved,
                name="Nope",
            )
            check(
                not bad.succeeded,
                f"[P12/6] a curved face is refused, not silently flattened "
                f"({bad.status.value})",
            )

    refusals = (
        ("a face index off the end",
         dict(support=block_id, support_face=9999)),
        ("an object that is not in the document",
         dict(support="NoSuchBody", support_face=1)),
        ("both a plane and a face at once",
         dict(support=block_id, support_face=top, plane="XY")),
        ("a position on an attached sketch",
         dict(support=block_id, support_face=top, position=(_q(1), _q(2), _q(3)))),
        ("a datum plane that does not exist",
         dict(plane="ZZ")),
    )
    for label, params in refusals:
        outcome = session.run("CAD.SKETCH.CREATE", name="Refused", **params)
        check(
            not outcome.succeeded,
            f"[P12/6] {label} is refused ({outcome.status.value})",
        )

    check(
        len(doc.Objects) == before,
        f"[P12/7] every refusal left the document alone -- no orphan sketches "
        f"({len(doc.Objects)} objects, expected {before})",
    )


def journey_sketch_offset(session: Session) -> None:
    """ADR-R5-002: offset= stands a datum sketch off its plane, on every plane.

    The parameter always claimed to shift "along the plane's normal" but was
    applied along global Z unrotated. On XY the two coincide, which is why the
    defect survived: the only caller in the tree offsets an XY sketch. On XZ
    and YZ the sketch slid WITHIN its own plane -- an offset that visibly did
    something, just not the thing it said.

    The certified meaning is local: the sketch is displaced along its own +Z,
    the direction a Pad extrudes by default. Each assertion derives the
    expected base from the sketch's OWN rotation rather than hard-coding
    global axes, so it certifies the invariant, not one sign convention.
    """
    doc = session.doc

    check(session.run("DOC.CREATE").succeeded, "[OFF/1] a document to work in")

    for plane in ("XY", "XZ", "YZ"):
        made = session.run(
            "CAD.SKETCH.CREATE", plane=plane, offset=_q(10.0), name=f"Off{plane}",
        )
        if not check(
            made.succeeded, f"[OFF/2] {plane}: an offset sketch ({made.status.value})"
        ):
            note(made.message)
            continue
        sketch = doc.getObject(created_id(made))
        base = sketch.Placement.Base
        normal = sketch.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))

        along = base.dot(normal)
        check(
            abs(along - 10.0) < 1e-9,
            f"[OFF/2] {plane}: displaced 10 mm along its own normal "
            f"(got {along:.9g})",
        )
        in_plane = (base - normal * along).Length
        check(
            in_plane < 1e-9,
            f"[OFF/2] {plane}: and not slid within its plane "
            f"(in-plane component {in_plane:.2e} mm)",
        )

    # position= is the general form and must be exactly what was asked for,
    # unrotated -- the fix must not leak into it.
    placed = session.run(
        "CAD.SKETCH.CREATE", plane="XZ", name="Placed",
        position=(_q(1.0), _q(2.0), _q(3.0)),
    )
    if check(placed.succeeded, "[OFF/3] position= still places globally"):
        base = doc.getObject(created_id(placed)).Placement.Base
        check(
            max(abs(base.x - 1.0), abs(base.y - 2.0), abs(base.z - 3.0)) < 1e-9,
            f"[OFF/3] at exactly (1, 2, 3) ([{base.x:.9g}, {base.y:.9g}, {base.z:.9g}])",
        )


def build_step_fixture(workdir: Path) -> "Path | None":
    """Manufacture §18.2's input: a filleted, bored block, exported to STEP.

    Built through the Facade for the same reason `_geometry_fixtures.py` is: a
    fixture assembled behind the governed path could encode an assumption the
    product does not actually satisfy. The fillets go on BEFORE the bore so the
    four vertical edges can be found geometrically -- after boring, the hole's
    seam edge is vertical too and the selection would be five.
    """
    fixture = Session("workflow_18_2_fixture")
    try:
        box = fixture.run(
            "CAD.PRIMITIVE.CREATE", kind="box", name="Block",
            length=_q(BOX_L), width=_q(BOX_W), height=_q(BOX_H),
        )
        if not check(box.succeeded, f"fixture: base block created ({box.status.value})"):
            return None
        edges = vertical_edge_indices(fixture.doc, created_id(box))
        if not check(len(edges) == 4, f"fixture: found {len(edges)} vertical edges (expected 4)"):
            return None
        rounded = fixture.run(
            "CAD.FILLET", base=created_id(box), edges=edges,
            radius=_q(ROUND_R), name="Rounded",
        )
        if not check(rounded.succeeded, f"fixture: rounds applied ({rounded.status.value})"):
            note(rounded.message)
            return None
        bored = fixture.run(
            "CAD.HOLE", base=created_id(rounded), name="Bored",
            diameter=_q(HOLE_D), axis="Z", through=True,
            position=(_q(BOX_L / 2.0), _q(BOX_W / 2.0), _q(0.0)),
        )
        if not check(bored.succeeded, f"fixture: bore drilled ({bored.status.value})"):
            note(bored.message)
            return None
        shape = fixture.doc.getObject(created_id(bored)).Shape
        close_to(shape.Volume, IMPORT_V_18_2, TOL_18_2,
                 "fixture: closed-form volume before export")
        path = workdir / "workflow_18_2_input.step"
        # The fixture is exported with Part directly. Input, not a step.
        Part.export([fixture.doc.getObject(created_id(bored))], str(path))
        return path if path.exists() else None
    finally:
        fixture.close()


def journey_imported_direct_edit(session: Session, workdir: Path, step_path: Path) -> None:
    doc = session.doc

    # -- step 1: Import STEP ----------------------------------------------
    imported = session.run("DOC.IMPORT.STEP", path=str(step_path))
    if not check(imported.succeeded, f"[1] Import STEP ({imported.status.value})"):
        note(imported.message)
        return
    part_id = created_id(imported)
    props = session.measure(part_id)
    if props is not None:
        close_to(props["volume_mm3"], IMPORT_V_18_2, TOL_18_2, "[1] imported volume")

    # -- step 2: Inspect units and bodies ---------------------------------
    analysis = session.run("PREP.ANALYZE", target=part_id)
    diagnosis = artifact(analysis, "diagnosis")
    if check(
        analysis.succeeded and diagnosis is not None,
        f"[2] Inspect units and bodies: PREP.ANALYZE ({analysis.status.value})",
    ):
        check(
            diagnosis["solids"] == 1 and diagnosis["is_solid"] and diagnosis["is_valid"],
            f"[2] one valid solid body ({diagnosis['solids']} solid(s))",
        )
        # "Inspect units": §9.1's scale sanity is the product's unit check, and a
        # 60 mm block must not trip it in either direction.
        check(
            not diagnosis["scale_findings"],
            f"[2] units are sane at import ({diagnosis['scale_findings'] or 'no SCALE.* finding'})",
        )
    bb = doc.getObject(part_id).Shape.BoundBox
    check(
        abs(bb.XLength - BOX_L) < 1e-6
        and abs(bb.YLength - BOX_W) < 1e-6
        and abs(bb.ZLength - BOX_H) < 1e-6,
        f"[2] the imported extents are millimetres as authored "
        f"({bb.XLength:.4f} x {bb.YLength:.4f} x {bb.ZLength:.4f})",
    )

    # -- identity, before anything is edited ------------------------------
    #
    # §18.2 lists no naming step at all. But §3.6 makes names engineering data
    # and §12.13 promises they propagate through geometry changes, and a direct
    # editing journey run without a single name would prove neither. So the -Z
    # face -- untouched by every step that follows -- is named here and audited
    # afterwards.
    bottom = face_index_with_normal(doc, part_id, (0.0, 0.0, -1.0))
    if not check(bottom is not None, "[2+] located the imported part's -Z face"):
        return
    bottom_area = doc.getObject(part_id).Shape.Faces[bottom - 1].Area
    close_to(bottom_area, AREA_18_2, TOL_18_2, "[2+] the -Z face is the closed-form section")
    named = session.run(
        "SEM.SURFACE.CREATE", name="Seating Face", role="analysis_group",
        intent="authoring_geometry", members=[f"{part_id}.Face{bottom}"],
    )
    if not check(named.succeeded, f"[2+] identity: SEM.SURFACE.CREATE ({named.status.value})"):
        note(named.message)
        return
    face_sem_id = session.regions.find_by_export_name(
        artifact(named, "semantic_region")["export_name"]
    ).sem_id

    # -- step 3: Select face ----------------------------------------------
    top = face_index_with_normal(doc, part_id, (0.0, 0.0, 1.0), at=BOX_H, axis="z")
    if not check(top is not None, "[3] located the +Z face to select"):
        return
    selected = session.run("DIRECT.SELECT", target=part_id, seed=top, intent="single")
    selection = artifact(selected, "selection")
    if not check(
        selected.succeeded and selection is not None,
        f"[3] Select face: DIRECT.SELECT ({selected.status.value})",
    ):
        note(selected.message)
        return
    check(
        selection["count"] == 1 and selection["faces"] == [f"Face{top}"],
        f"[3] the selection is the one face asked for ({selection['faces']})",
    )
    close_to(selection["total_area_mm2"], AREA_18_2, TOL_18_2,
             "[3] the selected face's area")

    # -- step 4: Pull -----------------------------------------------------
    #
    # The composition claim: the pull consumes the SELECTION step 3 produced,
    # in the spelling step 3 emitted it in. A selection whose output cannot be
    # handed to the next tool is a selection the journey cannot use.
    faces_from_selection = [int(name[4:]) for name in selection["faces"]]
    pulled = session.run(
        "DIRECT.PULL.PLANAR", base=selection["target"], faces=faces_from_selection,
        distance=_q(PULL_18_2), name="Pulled",
    )
    if not check(
        advanced(pulled),
        f"[4] Pull/move/replace/fill: DIRECT.PULL.PLANAR on step 3's selection "
        f"({pulled.status.value})",
    ):
        note(pulled.message)
        return
    check_step_committed(pulled, "[4] the pull")
    pulled_id = created_id(pulled)
    props = session.measure(pulled_id)
    if props is not None:
        close_to(props["volume_mm3"], PULLED_V_18_2, TOL_18_2, "[4] volume A*(H+d)")
    audit_identity(session, face_sem_id, "[4] identity after the pull",
                   AREA_18_2, TOL_18_2, on=pulled_id)

    # -- step 5: Remove holes and rounds ----------------------------------
    unbored = session.run(
        "PREP.DEFEATURE.HOLE", target=pulled_id,
        max_diameter=_q(HOLE_D + 1.0), name="HoleRemoved",
    )
    if not check(
        advanced(unbored),
        f"[5] Remove holes: PREP.DEFEATURE.HOLE ({unbored.status.value})",
    ):
        note(unbored.message)
        return
    check_step_committed(unbored, "[5] removing the hole")
    unbored_id = created_id(unbored)
    props = session.measure(unbored_id)
    if props is not None:
        close_to(props["volume_mm3"], NOHOLE_V_18_2, TOL_18_2,
                 "[5] volume with the bore filled")

    unrounded = session.run(
        "PREP.DEFEATURE.FILLET", target=unbored_id,
        max_radius=_q(ROUND_R + 0.5), name="RoundsRemoved",
    )
    if not check(
        advanced(unrounded),
        f"[5] Remove rounds: PREP.DEFEATURE.FILLET ({unrounded.status.value})",
    ):
        note(unrounded.message)
        return
    check_step_stalls_on_review(unrounded, "[5] removing the rounds")
    clean_id = created_id(unrounded)
    props = session.measure(clean_id)
    if props is not None:
        close_to(props["volume_mm3"], DEFEATURED_V_18_2, TOL_18_2,
                 "[5] defeatured to a plain L*W*(H+d) block")
        check(
            props["faces"] == 6,
            f"[5] and it is a six-faced box again ({props['faces']} faces)",
        )
    # The defeatured -Z face is the full L*W rectangle: the rounds that clipped
    # its corners and the bore that pierced it are both gone. So both halves of
    # the audit are stated, and they answer different questions -- whether the
    # name followed the geometry, and whether it followed it onto the body the
    # journey is now editing.
    audit_identity(session, face_sem_id, "[5] identity after defeaturing",
                   BOX_L * BOX_W, TOL_18_2, on=clean_id)

    # -- step 6: Split/merge bodies ---------------------------------------
    knife = session.run(
        "CAD.PRIMITIVE.CREATE", kind="box", name="Knife",
        length=_q(BOX_L), width=_q(BOX_W + 20.0), height=_q(PULLED_H_18_2 + 20.0),
        position=(_q(SPLIT_X), _q(-10.0), _q(-10.0)),
    )
    if not check(knife.succeeded, f"[6] split: tool created ({knife.status.value})"):
        note(knife.message)
        return
    split = session.run(
        "DIRECT.SPLIT.BODY", base=clean_id, tool=created_id(knife), name="SplitBody"
    )
    if not check(
        advanced(split), f"[6] Split bodies: DIRECT.SPLIT.BODY ({split.status.value})"
    ):
        note(split.message)
        return
    split_payload = artifact(split, "split")
    if check(split_payload is not None, "[6] the split reports its regions"):
        check(
            split_payload["regions"] == 2,
            f"[6] the tool divided the body in two ({split_payload['regions']} regions)",
        )
        for i, volume in enumerate(sorted(split_payload["volumes_mm3"])):
            close_to(volume, SPLIT_PIECE_V_18_2, TOL_18_2, f"[6] region {i} volume")
        close_to(sum(split_payload["volumes_mm3"]), DEFEATURED_V_18_2, TOL_18_2,
                 "[6] the split conserved material")

    # "Split/MERGE bodies": merge is the inverse of split, so the journey's own
    # split output is the only honest input to it. DIRECT.COMBINE.MERGE takes
    # base= and tool=, two document objects; whether the split produced any is
    # the compositional question -- and only what the SPLIT created counts
    # towards it. Earlier steps left their own single-solid bodies in the
    # document (the import, the pull, the part-way defeature), and counting
    # those would report the step chainable using geometry that is not the
    # split's output at all.
    split_id = created_id(split)  # the whole body from here on: the merge's result when it ran
    split_bodies = [
        ref.identifier
        for ref in split.created
        if len(doc.getObject(ref.identifier).Shape.Solids) == 1
    ]
    # BUG-3946 closed GAP-4: the split makes one body per region, so its own
    # output is what DIRECT.COMBINE.MERGE takes.
    check(
        len(split_bodies) == 2,
        f"[6] the split's regions are two single-solid bodies the merge can take "
        f"({len(split.created)} object(s) created, {len(split_bodies)} single-solid)",
    )
    # Run only when the split actually yielded two bodies. Fusing the compound
    # with itself would commit and prove nothing, and a green line for a step
    # the journey could not perform is worse than no line at all.
    if len(split_bodies) >= 2:
        merged = session.run(
            "DIRECT.COMBINE.MERGE", base=split_bodies[0], tool=split_bodies[1],
            name="Merged",
        )
        if check(
            advanced(merged),
            f"[6] Merge bodies: DIRECT.COMBINE.MERGE on the split's own regions "
            f"({merged.status.value})",
        ):
            split_id = created_id(merged)
            props = session.measure(split_id)
            if props is not None:
                close_to(props["volume_mm3"], DEFEATURED_V_18_2, TOL_18_2,
                         "[6] the merge restored the whole body")
    else:
        note(
            "[6] merge not attempted: DIRECT.COMBINE.MERGE takes base= and "
            "tool=, and the split left no per-region object to pass to either. "
            "Fusing the compound with itself would report success for a step "
            "the journey cannot perform."
        )

    # -- step 7: Validate --------------------------------------------------
    #
    # "Validate" in a direct-editing journey has two readings and the product
    # has a command for each, so both run. Geometry first: after five edits the
    # solid must still be a valid closed solid, which is §9.1's question and the
    # one a modelling user means.
    final = session.run("PREP.ANALYZE", target=split_id)
    diagnosis = artifact(final, "diagnosis")
    if check(
        final.succeeded and diagnosis is not None,
        f"[7] Validate geometry: PREP.ANALYZE ({final.status.value})",
    ):
        blocking = [
            f for f in diagnosis["findings"] if f["severity"] == "blocking_error"
        ]
        check(
            diagnosis["is_valid"] and not blocking,
            f"[7] the edited geometry is valid after five edits "
            f"({finding_summary(blocking)})",
        )

    # Then semantics. §12.16's gates are the only thing in the product actually
    # named "validate", and this is the pure-CAD journey asking them.
    validation = session.run(
        "SEM.VALIDATE", require_fluid_volume=False, stage="authoring"
    )
    report = artifact(validation, "validation_report")
    if check(report is not None, f"[7] Validate: SEM.VALIDATE ({validation.status.value})"):
        check(
            report["faces_examined"] > 0,
            f"[7] the partition was actually examined "
            f"({report['faces_examined']} face(s)); a check that looked at "
            f"nothing is not a pass",
        )
        blocking = [f for f in report["findings"] if f["severity"] == "blocking_error"]
        check(
            not blocking,
            f"[7] the edited model validates without CFD entities "
            f"({finding_summary(blocking)})",
        )

    # -- step 8: Save FoamCAD model ---------------------------------------
    export_through_facade(session, "[8] Save FoamCAD model",
                          workdir / "workflow_18_2.step", split_id,
                          DEFEATURED_V_18_2, max(TOL_18_2, 2e-6))

    saved = workdir / "workflow_18_2.FCStd"
    save_to_document(doc, session.regions)
    doc.saveAs(str(saved))
    check(saved.exists(), f"[8] the model was written ({saved.stat().st_size} bytes)")

    FoamApp.closeDocument(session.doc_name)
    reopened = FoamApp.openDocument(str(saved))
    try:
        restored = reopened.getObject(split_id)
        if check(restored is not None, "[8] round-trip: the split body survived reopen"):
            close_to(abs(restored.Shape.Volume), DEFEATURED_V_18_2, TOL_18_2,
                     "[8] round-trip: volume")
        table = load_from_document(reopened)
        region = table.regions.get(face_sem_id)
        if check(
            region is not None and region.display_name == "Seating Face",
            "[8] round-trip: the face name survived",
        ):
            membership = table.memberships.get((face_sem_id, session.graph.head))
            if check(
                membership is not None and membership.members,
                f"[8] round-trip: {region.display_name!r} kept its members",
            ):
                ref = membership.members[0]
                obj = reopened.getObject(ref.object_name)
                if check(
                    obj is not None and ref.subelement.startswith("Face"),
                    f"[8] round-trip: its member {ref} resolves in the reopened document",
                ):
                    index = int(ref.subelement[4:])
                    faces = obj.Shape.Faces
                    if check(
                        1 <= index <= len(faces),
                        f"[8] round-trip: {ref.subelement} exists on {ref.object_name} "
                        f"({len(faces)} faces)",
                    ):
                        close_to(faces[index - 1].Area, BOX_L * BOX_W, TOL_18_2,
                                 "[8] round-trip: the named face is still the same face")
    finally:
        FoamApp.closeDocument(reopened.Name)


# ----------------------------------------------------------------- driver


def _section(label: str, fn, *args) -> None:
    """Run one journey, converting an abort into a visible failure.

    foamcadcmd runs a script as a non-__main__ module and exits 0 after printing
    a traceback, so an exception escaping here would leave the second journey
    silently unrun while the runner still graded the check on its partial [PASS]
    count. One journey failing must not hide the other.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def main() -> int:
    print("=" * 72)
    print("FoamCAD §18 end-to-end workflow check (CAD journeys)")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    workdir = Path(tempfile.mkdtemp(prefix="foamcad_workflow_"))

    session_a = Session("workflow_18_1")
    _section("[§18.1] General CAD creation", journey_general_cad, session_a, workdir)
    session_a.close()

    session_off = Session("workflow_sketch_offset")
    _section("[ADR-R5-002] Datum sketch offset acts along the plane normal",
             journey_sketch_offset, session_off)
    session_off.close()

    session_p12 = Session("workflow_p12")
    _section("[R5/P12] Sketch on a selected planar face",
             journey_sketch_on_face, session_p12, workdir)
    session_p12.close()

    print("")
    print("[fixture] §18.2's imported part (manufactured input, not a journey step)")
    step_path = build_step_fixture(workdir)

    if step_path is None:
        check(False, "[§18.2] Imported CAD direct editing: no STEP input could be built")
    else:
        session_b = Session("workflow_18_2")
        _section("[§18.2] Imported CAD direct editing", journey_imported_direct_edit,
                 session_b, workdir, step_path)
        session_b.close()

    print("")
    print("-" * 72)
    print("NEITHER §18.1 NOR §18.2 CAN BE COMPLETED AS WRITTEN.")
    print("Each gap below is pinned by a passing assertion above: the check")
    print("asserts the gap is STILL THERE, so closing one FAILS this check and")
    print("says the capability arrived rather than reading as a regression.")
    print("-" * 72)
    for gap_id in sorted(_GAPS):
        print(f"  {gap_id}: {_GAPS[gap_id]}")

    # A gap listed but never reached is narration again -- the journey may have
    # returned early, or an edit may have dropped the pin while leaving the
    # prose. Either way the text above is no longer backed by anything.
    _section(
        "[pins] every listed gap is pinned by an assertion that ran",
        lambda: (
            check(
                not (set(_GAPS) - _gaps_exercised),
                f"[pins] every gap in _GAPS was exercised this run "
                f"(unreached: {sorted(set(_GAPS) - _gaps_exercised) or 'none'})",
            ),
            check(
                not (_gaps_exercised - set(_GAPS)),
                f"[pins] every pin refers to a listed gap "
                f"(unlisted: {sorted(_gaps_exercised - set(_GAPS)) or 'none'})",
            ),
        ),
    )

    print("\n" + "=" * 72)
    if _failures:
        print(f"WORKFLOW CAD CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("WORKFLOW CAD CHECK: ALL CHECKS PASSED")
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
