# SPDX-License-Identifier: LGPL-2.1-or-later
"""Master Plan §18.5 driven end to end: the parametric-study journey.

§18.5 states the journey as a step sequence, not as a list of operations:

    FoamStudy selects design point
        -> FoamCAD sets geometry parameters
        -> Recompute geometry
        -> Rebuild/validate fluid domain
        -> Remap surfaces and volumes
        -> Reject ambiguous or invalid point
        -> Publish valid geometry revision
        -> the mesher generates mesh
        -> the solver runs simulation
        -> a report generator reports results

Every one of those FoamCAD steps is certified individually somewhere in the
corpus. What no corpus row can show is that they *compose*: that a name given
at design point 1 still means the same physical surface at design point 6,
after the geometry has been rebuilt under it at every point in between --
including once into a shape the product refused; that each surviving point
leaves a revision whose parent is the point before it; and that a design point
the product must refuse does not take the sweep down with it.

So this is one document, one Facade, one revision graph and one continuous
sweep, and it asserts the joins rather than the operations.

**Where the journey ends.** The mesher, solver and report generator are
separate tools. They are not in this repository and this check cannot run them; the
last step it performs is "Publish valid geometry revision". The boundary is
stated out loud in sections [1] and [7] rather than being reached by the output
simply stopping -- a check that trails off after the last thing it could do reads
exactly like a journey that finished. This check reads the
published package back with plain json, which proves the package is *readable*;
it does not mesh anything, and `foamcad.study.StudyResult` files a study with no
recorded downstream consumer as double-backed, never as real evidence.

**The plan is the product's own.** `foamcad/study/plan.py` already maps §18.5
line by line onto command IDs, and `design_point_plan()` emits the step list.
This check calls that function and executes what it returns, so the sequence
under test is FoamCAD's statement about §18.5 rather than this file's reading
of it. Until now nothing executed it against OCCT geometry: `test_study_contract.py`
exercises the planner as pure data.

**Goldens are closed form.** The duct is a `Part::Cylinder` of radius R and
length H, so every quantity this check asserts is arithmetic on the design
point itself -- inlet and outlet caps pi*R^2, wall 2*pi*R*H, fluid volume
pi*R^2*H -- and never a value read back from the operation that produced it.

The equal-area caps are deliberate. Inlet and outlet are congruent at every
design point, so an area check alone cannot tell them apart and a remap that
swapped them would pass one. Each named region is therefore resolved to its
actual OCCT face and checked for *position* as well as size: the inlet's
centroid must still sit at z=0 and the outlet's at z=H. That is §12.13's claim
-- the name still identifies the same physical surface -- reduced to a number.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/workflow_study_check.py
"""

from __future__ import annotations

import json
import math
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
    Quantity,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.study import (  # noqa: E402
    DesignSpace,
    PointResult,
    PointStatus,
    StudyResult,
    design_point_plan,
    provenance_chain,
    schedule,
)

# Not re-exported from the package: `PLAN_OPERATIONS` is the plan module's own
# declaration of which commands §18.5 costs, and §15.6 wants it checked against
# capability discovery before a study starts rather than at design point 41.
from foamcad.study.plan import PLAN_OPERATIONS  # noqa: E402

INFO = "     ->"
_failures: list[str] = []
_counter = [0]

#: Relative tolerance for an analytic surface's area and a solid's volume.
#: OCCT integrates a cylinder's lateral face rather than evaluating 2*pi*R*H,
#: so the agreement is numerical, not symbolic; 1e-9 is the band the corpus
#: checks use for the same class of comparison.
TOL_REL = 1e-9
#: Absolute tolerance in mm for a face centroid. A centroid is a coordinate,
#: not a ratio, so a relative band would be meaningless at z=0 -- which is
#: precisely where the inlet sits.
TOL_MM = 1e-9

STUDY_ID = "s185"


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def _close(observed: float, golden: float, tol: float = TOL_REL) -> bool:
    if golden == 0.0:
        return abs(observed) <= TOL_MM
    return abs(observed - golden) / abs(golden) <= tol


def _art(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


# ====================================================================== state
#
# One document, one Facade, one revision graph for the whole journey. Held at
# module scope because §18.5 is a *sequence*: a section that rebuilt the
# fixture would be testing operations again, which the corpus already does.


class Journey:
    """Everything the sweep carries from one design point to the next."""

    def __init__(self) -> None:
        self.doc = FoamApp.newDocument("workflow_study")
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=self.doc,
        )
        register_naming(self.facade)
        register_param(self.facade)
        register_publish(self.facade)
        self._register_cad()

        self.duct = ""            # document object name of the fluid domain
        self.space: DesignSpace | None = None
        self.schedule = None
        self.study = StudyResult(study_id=STUDY_ID)
        self.output_root = ""
        #: Publications in the order they were produced, so the lineage section
        #: can assert ordering rather than mere distinctness.
        self.published: list[tuple[str, str, str]] = []  # (point, revision, dir)

    def _register_cad(self) -> None:
        # Imported inside the constructor rather than at module scope: the CAD
        # family pulls Part, and a check that cannot import it should say so as
        # a failed section, not as an import-time traceback that foamcadcmd
        # turns into a silent exit 0.
        from foamcad.cad import register_all as register_cad  # noqa: PLC0415

        register_cad(self.facade)

    def run(self, command_id: str, *, actor=Actor.STUDY, source=Source.FOAMSTUDY,
            **params):
        """One command through the Facade. Nothing in this check bypasses it.

        `expected_revision` is re-read from the graph every time: the head has
        moved if the previous command committed, and a stale value is a
        RevisionConflict rather than a journey.
        """
        _counter[0] += 1
        return self.facade.execute(
            Command(
                command_id=command_id,
                actor=actor,
                source=source,
                expected_revision=self.graph.head,
                idempotency_key=f"{STUDY_ID}-{_counter[0]}",
                params=params,
            )
        )

    # -- reading the model back, by stable ID and by geometry ------------

    def region(self, display_name: str):
        """The region carrying this display name.

        `RegionTable` has no name lookup on purpose -- §12.18 addresses regions
        by stable ID -- so a check that wants to say "the Inlet" scans, exactly
        as query_corpus_check.py does. The *identity* asserted later is the
        sem_id this returns once, not the name.
        """
        return next(
            (r for r in self.regions.regions.values()
             if r.display_name == display_name),
            None,
        )

    def members(self, sem_id):
        return list(self.regions.membership(sem_id, self.facade.head).members)

    def face(self, ref):
        """The OCCT face a member reference points at, or None.

        Resolved the way `publish/handlers.py` resolves it -- object, shape,
        named subelement -- because that is the path a real package export
        takes. A member that only resolves in this check would prove nothing
        about what a mesher receives.
        """
        obj = self.doc.getObject(ref.object_name)
        shape = getattr(obj, "Shape", None)
        if shape is None or not ref.subelement:
            return None
        try:
            return shape.getElement(ref.subelement)
        except Exception:  # noqa: BLE001 - an unresolvable member is the finding
            return None


# ==================================================== [1] the journey's steps


def section_operations(journey: Journey) -> None:
    """Every §18.5 FoamCAD step is a committed command, or is named as absent.

    §18.5 names steps, not operations, and the mapping between the two is
    `study/plan.py`'s claim. Checking `PLAN_OPERATIONS` against the capability
    matrix before the sweep is §15.6's point: a study that discovers at design
    point 41 that its last step was never implemented has already burned 40
    recomputes.
    """
    registry = CapabilityRegistry.from_csv()
    known = {row.operation_id for row in registry}
    for operation in PLAN_OPERATIONS:
        check(operation in known,
              f"§18.5 plan step {operation} is a matrix operation")

    v1 = {
        row.operation_id for row in registry
        if row.release_class.value == "V1"
    }
    check(set(PLAN_OPERATIONS) <= v1,
          f"and all {len(PLAN_OPERATIONS)} are V1, so the journey is not "
          f"resting on a post-V1 promise")

    # All ten of §18.5's steps, and where each one lands -- including the
    # three that are not FoamCAD's. Printing only the seven this check can
    # perform would let the table itself imply the journey was complete.
    print(f"{INFO} §18.5 step -> command, as study/plan.py maps it:")
    for step, where in (
        ("FoamStudy selects design point", "no FoamCAD command (FoamStudy's)"),
        ("FoamCAD sets geometry parameters", "PARAM.REGENERATE"),
        ("Recompute geometry", "PARAM.REGENERATE (same transaction)"),
        ("Rebuild/validate fluid domain", "caller domain steps + SEM.VALIDATE"),
        ("Remap surfaces and volumes", "PARAM.REGENERATE (same transaction)"),
        ("Reject ambiguous or invalid point", "the step that does not commit"),
        ("Publish valid geometry revision", "PUB.PUBLISH_PACKAGE"),
        ("the mesher generates mesh", "ANOTHER TOOL -- not performed"),
        ("the solver runs simulation", "ANOTHER TOOL -- not performed"),
        ("a report generator reports results", "ANOTHER TOOL -- not performed"),
    ):
        print(f"{INFO}   {step:<36} {where}")
    check(True,
          "the journey this check performs is steps 1-7; steps 8-10 belong to "
          "the mesher, solver and report generator and are named as not performed")

    # The human decision the sweep must not be able to make for itself.
    resolve = next(
        (r for r in registry if r.operation_id == "SEM.REVIEW.RESOLVE"), None,
    )
    check(resolve is not None and resolve.automation_safety.value == "human_decision",
          f"SEM.REVIEW.RESOLVE is human_decision, so §20.5's 'no unattended "
          f"design point continuing silently' has a mechanism, not a wish")


# ============================================== [2] the model the study moves


#: The duct as authored. Every golden in this check is arithmetic on a design
#: point's own R and H; these are only the values the fixture starts at.
BASE_R = 40.0
BASE_H = 200.0


def section_model(journey: Journey) -> None:
    """Build the fluid domain, name its boundary, publish the baseline.

    A `Part::Cylinder` is the fluid domain itself -- a straight round duct,
    the whole of which is fluid -- rather than an enclosure with something cut
    out of it. That is not a convenience: §12.13's ladder gives a *boolean*
    result no rung-1/2 lineage (param/lineage.py says so in as many words), so
    a Cut's critical faces can never auto-accept and every design point of any
    sweep over one would land in review. A primitive rebuild is the class FC8
    certified as sweepable, and it is the class this journey has to be run on
    for the journey to be about anything other than the review queue.
    """
    result = journey.run(
        "CAD.PRIMITIVE.CREATE",
        actor=Actor.USER, source=Source.GUI,
        kind="cylinder",
        radius=Quantity(BASE_R, "mm"),
        height=Quantity(BASE_H, "mm"),
        angle=Quantity(360.0, "deg"),
        name="Duct",
    )
    if not check(result.succeeded, f"the duct is built ({result.status.value})"):
        print(f"{INFO} {result.message}")
        return
    journey.duct = next((e.identifier for e in result.created), "Duct")

    solid = journey.doc.getObject(journey.duct)
    check(len(solid.Shape.Faces) == 3,
          f"a full cylinder is 3 faces ({len(solid.Shape.Faces)}): lateral, "
          f"and one cap at each end")
    check(_close(solid.Shape.Volume, math.pi * BASE_R**2 * BASE_H),
          f"and its volume is pi*R^2*H ({solid.Shape.Volume:.6f})")

    # Which face is which is settled by measuring, not by trusting an index:
    # the check's whole subject is whether a name still points at the surface
    # it was given, so the first assignment must itself be grounded.
    inlet = outlet = 0
    lateral: list[int] = []
    for index, face in enumerate(solid.Shape.Faces, start=1):
        z = face.CenterOfMass.z
        if z < 1.0:
            inlet = index
        elif z > BASE_H - 1.0:
            outlet = index
        else:
            lateral.append(index)
    if not check(inlet and outlet and lateral
                 and len({inlet, outlet, *lateral}) == len(solid.Shape.Faces),
                 f"the upstream cap, downstream cap and wall are identified by "
                 f"position, and they partition the boundary "
                 f"(Face{inlet}, Face{outlet}, {lateral})"):
        return

    for name, role, faces in (
        ("Inlet", "inlet", [f"{journey.duct}.Face{inlet}"]),
        ("Outlet", "outlet", [f"{journey.duct}.Face{outlet}"]),
        ("Duct wall", "wall", [f"{journey.duct}.Face{i}" for i in lateral]),
    ):
        result = journey.run("SEM.SURFACE.CREATE", actor=Actor.USER,
                             source=Source.GUI, name=name, role=role,
                             members=faces)
        check(result.succeeded, f"{name!r} named ({result.status.value})")

    result = journey.run("SEM.VOLUME.CREATE", actor=Actor.USER, source=Source.GUI,
                         name="Duct fluid", role="fluid_volume",
                         members=[journey.duct])
    check(result.succeeded, f"the fluid volume is named ({result.status.value})")

    check(journey.region("Inlet") is not None and journey.region("Inlet").is_critical,
          "the inlet is a critical region, so §12.15's stricter invariants "
          "apply to every remap that follows")

    # The baseline package. Without it the first design point would have no
    # parent publication to be a child of, and the lineage section would be
    # asserting a chain with one link.
    journey.output_root = tempfile.mkdtemp(prefix="foamcad_ws_")
    base_dir = str(Path(journey.output_root) / "baseline")
    result = journey.run("PUB.PUBLISH_PACKAGE", actor=Actor.USER,
                         source=Source.GUI, output_dir=base_dir)
    if check(result.succeeded,
             f"the baseline geometry revision publishes ({result.status.value})"):
        journey.published.append(("baseline", str(result.new_revision), base_dir))
    else:
        print(f"{INFO} {result.message}")


# ============================================ [3] FoamStudy selects the points


#: The sweep. Seven candidate points over one duct, in order, each annotated
#: with what the journey must do with it and whether a reviewer answers the
#: queue first. R and H in mm, A in degrees.
#:
#: The two refusals are different in kind on purpose. `screened` is refused by
#: arithmetic before any geometry is touched -- that is FoamStudy's half of
#: §18.5's "reject invalid point", and it costs no document, no kernel and no
#: revision. `blocked` passes every arithmetic test and is refused by the
#: *product*, after the kernel has already rebuilt it, because the remap that
#: followed became ambiguous. Only the second proves anything about §12.15,
#: and it is the one a sweep over only-valid points never reaches.
#:
#: Point 4 drives the sweep angle off 360. That turns a 3-face cylinder into a
#: 5-face sector, so the rebuild's face count changed and param/lineage.py
#: withholds rung-1/2 lineage by its own guard -- leaving the caps to be
#: matched by geometric signature, which §12.15 forbids as automatic evidence
#: for a critical region. The refusal is the ladder working, not a special
#: case: the matrix row for PARAM.REGENERATE already says "Topology-changing
#: params require review".
#:
#: Point 5 is an ordinary, valid point issued immediately afterwards with no
#: reviewer in between, and it must ALSO be refused -- §20.5's "no unattended
#: design point continuing silently after semantic invalidation". Point 6 is
#: the same study resuming once a person has answered the queue.
CANDIDATES = (
    # expectation   resolve first   values
    ("published", False, {"duct_radius": 50.0, "duct_length": 200.0, "duct_sweep_angle": 360.0}),
    ("published", False, {"duct_radius": 50.0, "duct_length": 260.0, "duct_sweep_angle": 360.0}),
    ("screened",  False, {"duct_radius": 500.0, "duct_length": 260.0, "duct_sweep_angle": 360.0}),
    ("published", False, {"duct_radius": 60.0, "duct_length": 300.0, "duct_sweep_angle": 360.0}),
    ("blocked",   False, {"duct_radius": 60.0, "duct_length": 300.0, "duct_sweep_angle": 270.0}),
    ("blocked",   False, {"duct_radius": 45.0, "duct_length": 220.0, "duct_sweep_angle": 360.0}),
    ("published", True,  {"duct_radius": 55.0, "duct_length": 240.0, "duct_sweep_angle": 360.0}),
)


def section_parameters(journey: Journey) -> None:
    """Register and bind the design variables, then publish the study contract.

    §14.2 wants each parameter to declare "whether it may change topology", and
    the sweep angle does: driving it off 360 turns a 3-face cylinder into a
    5-face sector. Declaring it is not paperwork -- `DesignSpace.topology_movers`
    reads it, and PARAM.REGISTER warns on it, so the design point this journey
    is refused on is one the contract predicted before the study started.
    """
    for display, value, low, high, unit, prop, topology in (
        ("Duct radius", BASE_R, 10.0, 80.0, "mm", "Radius", False),
        ("Duct length", BASE_H, 50.0, 400.0, "mm", "Height", False),
        ("Duct sweep angle", 360.0, 90.0, 360.0, "deg", "Angle", True),
    ):
        result = journey.run(
            "PARAM.REGISTER", actor=Actor.USER, source=Source.GUI,
            name=display,
            value=Quantity(value, unit),
            minimum=Quantity(low, unit),
            maximum=Quantity(high, unit),
            may_change_topology=topology,
            may_invalidate_names=topology,
        )
        if not check(result.succeeded, f"{display!r} registered"):
            print(f"{INFO} {result.message}")
            continue
        slug = _art(result, "parameter")["export_name"]
        if topology:
            check(any("topology" in w for w in result.warnings),
                  f"and {display!r} says out loud that it may change topology "
                  f"(§14.2), before any point moves it")
        bind = journey.run("PARAM.BIND.PROPERTY", actor=Actor.USER,
                           source=Source.GUI, parameter=slug,
                           object=journey.duct, property=prop)
        check(bind.succeeded, f"and is bound to {journey.duct}.{prop}")

    result = journey.run("PARAM.STUDY_CONTRACT", output_dir=journey.output_root)
    contract = _art(result, "study_contract")
    if not check(contract is not None,
                 f"the study contract is published ({result.status.value})"):
        return

    # §18.5 line 1. FoamStudy owns design-point selection (§2.3) and FoamCAD
    # owns the contract it selects from; a DesignSpace is built from the
    # published document, never from the live registry, so the question "is
    # this point admissible" can be asked before a document exists.
    journey.space = DesignSpace.from_contract(
        contract,
        variables=["duct_radius", "duct_length", "duct_sweep_angle"],
        critical_regions=["Inlet", "Outlet"],
    )
    check(len(journey.space) == 3,
          f"FoamStudy reads 3 design variables from it ({len(journey.space)})")
    check(journey.space.topology_movers == ("duct_sweep_angle",),
          f"and the contract already names the one that may change topology "
          f"{journey.space.topology_movers}")


def section_schedule(journey: Journey) -> None:
    """Screen and order the candidates (§18.5 "FoamStudy selects design point").

    Screening is arithmetic on the contract, so the out-of-range point costs
    no document, no kernel and no revision. That is the cheap half of §18.5's
    rejection step; the expensive half is the product's, and it happens later.
    """
    if journey.space is None:
        check(False, "no design space; the schedule cannot be built")
        return

    # Captured before screening runs, because the claim being made is that
    # screening the out-of-range point cost nothing: no revision, no recompute.
    # Comparing values read after the fact would compare each to itself.
    head_before = str(journey.facade.head)
    solid = journey.doc.getObject(journey.duct)
    radius_before = float(solid.Radius)
    journal_before = len(journey.facade.journal)

    plan = schedule(journey.space, [values for _, _, values in CANDIDATES],
                    study_id=STUDY_ID)
    journey.schedule = plan
    journey.study.space = journey.space
    journey.study.schedule = plan

    wanted = sum(1 for kind, _, _ in CANDIDATES if kind != "screened")
    check(len(plan) == wanted,
          f"{len(plan)} of {len(CANDIDATES)} candidates are admissible "
          f"({len(plan.refused)} screened out)")
    check(len(plan.refused) == 1 and bool(plan.refused[0].reasons),
          f"and the refused one carries its reason "
          f"({plan.refused[0].reasons[0] if plan.refused else 'none'})")

    check(str(journey.facade.head) == head_before
          and _close(float(solid.Radius), radius_before)
          and len(journey.facade.journal) == journal_before,
          f"screening the inadmissible point created no revision, moved no "
          f"geometry and wrote no journal entry (R still {radius_before} mm)")

    check([p.index for p in plan] == list(range(1, len(plan) + 1)),
          "the surviving points are numbered without gaps, so a reader is not "
          "left wondering what happened to the missing one")


# ================================================== [4] the sweep, point by point


def _goldens(values: dict) -> dict:
    """Every quantity this design point must produce, from its own parameters.

    Closed form, and derived here rather than read anywhere: a cylinder of
    radius R and height H standing on z=0 has caps of area pi*R^2 centred at
    z=0 and z=H, a lateral face of area 2*pi*R*H centred at z=H/2, and encloses
    pi*R^2*H. Nothing in this dict comes from the operation under test.
    """
    r = float(values["duct_radius"])
    h = float(values["duct_length"])
    cap = math.pi * r * r
    return {
        "Inlet": {"area": cap, "z": 0.0},
        "Outlet": {"area": cap, "z": h},
        "Duct wall": {"area": 2.0 * math.pi * r * h, "z": h / 2.0},
        "volume": cap * h,
    }


def _assert_names_survived(journey: Journey, label: str, values: dict,
                           identities: dict) -> bool:
    """§12.13: does every name still point at the surface it was given?

    Two independent things, and the check needs both. The *identity* is the
    stable ID: the region answering to "Inlet" must be the same sem_id it was
    at design point 1, because a remap that quietly minted a new region would
    otherwise read as continuity. The *referent* is the geometry: the member
    face's area and centroid must match this point's closed form.

    Area alone is not enough and that is why the fixture has congruent caps.
    Inlet and outlet have identical area at every design point in this sweep,
    so a mapping that swapped them satisfies every area assertion ever written
    about them. Only the centroid separates them, and it is the assertion that
    makes this section mean what it claims.
    """
    goldens = _goldens(values)
    ok = True
    for name in ("Inlet", "Outlet", "Duct wall"):
        region = journey.region(name)
        if region is None:
            ok = check(False, f"{label}: {name!r} no longer exists")
            continue
        if str(region.sem_id) != identities[name]:
            ok = check(False, f"{label}: {name!r} is a different region than "
                              f"it was at the start ({region.sem_id})")
            continue

        members = journey.members(region.sem_id)
        faces = [journey.face(ref) for ref in members]
        if not check(faces and all(f is not None for f in faces),
                     f"{label}: {name!r} resolves to real geometry "
                     f"({len(members)} member(s))"):
            ok = False
            continue

        area = sum(f.Area for f in faces)
        # A multi-face region's centroid is its area-weighted mean, which is
        # what a single face's CenterOfMass already is; computing it this way
        # keeps the wall (which may carry more than one face) comparable to
        # the caps without a special case.
        centroid_z = sum(f.Area * f.CenterOfMass.z for f in faces) / area
        want = goldens[name]
        if not check(_close(area, want["area"]),
                     f"{label}: {name!r} area {area:.6f} == closed form "
                     f"{want['area']:.6f}"):
            ok = False
        if not check(abs(centroid_z - want["z"]) <= max(TOL_MM, abs(want["z"]) * TOL_REL),
                     f"{label}: and it is still the surface at z={want['z']:.1f} "
                     f"(centroid z={centroid_z:.9f}) -- not the congruent one "
                     f"at the other end"):
            ok = False
    return ok


def _drive_point(journey: Journey, point, label: str) -> PointResult:
    """Execute one design point's §18.5 plan, step by step, through the Facade.

    The step list comes from `design_point_plan`, so the sequence under test is
    the product's mapping of §18.5 and not this file's. Execution stops at the
    first step that does not commit, which is what `JobManager.run` does and
    what makes FC8 criterion 3 structural: a point whose names did not survive
    reconciliation cannot physically reach `PUB.PUBLISH_PACKAGE`, because the
    publish step is last and is never issued.
    """
    parent_before = str(journey.facade.head)
    steps = design_point_plan(
        point,
        space=journey.space,
        output_root=journey.output_root,
        # §18.5's "Rebuild/validate fluid domain" for this model. The domain is
        # the duct itself, rebuilt by the parameter inside PARAM.REGENERATE, so
        # what remains to be done is the *validate* half -- which is the
        # SEM.VALIDATE step the plan already appends. Passing no extra domain
        # steps is a statement about this model, not a gap: an enclosure or an
        # extracted cavity would need CFD commands here.
        domain_steps=(),
    )
    result = PointResult(point_id=point.point_id, index=point.index,
                         values=dict(point.values),
                         parent_revision_before=parent_before)

    executed: list[dict] = []
    warnings: list[str] = []
    status = PointStatus.ERROR
    reasons: list[str] = []
    codes: list[str] = []

    for step in steps:
        outcome = journey.run(step.command_id, **dict(step.params))
        executed.append({"command": step.command_id,
                         "status": outcome.status.value})
        warnings.extend(outcome.warnings)
        if outcome.status is LifecycleState.COMMITTED:
            if step.command_id == "PUB.PUBLISH_PACKAGE":
                status = PointStatus.PUBLISHED
                result.revision_id = str(outcome.new_revision)
                manifest = _art(outcome, "manifest") or {}
                # The manifest artifact's `path` is the manifest FILE; the
                # package is its directory, which is what a consumer is handed.
                written = next(
                    (a.path for a in outcome.artifacts if a.kind == "manifest"), "")
                result.publication_id = str(manifest.get("publication", ""))
                result.package_dir = str(Path(written).parent) if written else ""
            continue
        # The step that did not commit is the point's verdict; everything after
        # it is not attempted, which is the safety property.
        status = PointStatus.BLOCKED
        reasons.append(f"{step.command_id}: {outcome.message}")
        codes.append(step.command_id)
        break
    else:
        if status is PointStatus.ERROR:
            status = PointStatus.VALIDATED

    result.status = status
    result.steps = tuple(executed)
    result.warnings = tuple(warnings)
    result.reasons = tuple(reasons)
    result.codes = tuple(codes)
    result.parent_revision_after = str(journey.facade.head)
    result.critical_regions = {
        r.display_name: r.review_state.value
        for r in journey.regions.regions.values() if r.is_critical
    }
    journey.study.points.append(result)
    print(f"{INFO} {label}: {status.value}; steps "
          f"{[s['command'].split('.')[-1] + '=' + s['status'] for s in executed]}")
    return result


def section_sweep(journey: Journey) -> None:
    """The continuous sweep: seven candidates, one document, one graph."""
    if journey.space is None or not journey.duct:
        check(False, "the model or the design space is missing; no sweep")
        return

    identities = {}
    for name in ("Inlet", "Outlet", "Duct wall"):
        region = journey.region(name)
        if region is None:
            check(False, f"{name!r} was never named; the sweep cannot assert it")
            return
        identities[name] = str(region.sem_id)

    expected_by_index = [
        (kind, resolve) for kind, resolve, _ in CANDIDATES if kind != "screened"
    ]
    solid = journey.doc.getObject(journey.duct)

    for point, (expected, resolve_first) in zip(journey.schedule,
                                                expected_by_index):
        label = f"point {point.index}"
        print("")
        print(f"  -- {label}: {point.values}")

        # The human decision §20.5 requires, taken in the open rather than
        # inside the driver: the claim being made is precisely that the sweep
        # could not have got past this on its own, so the moment a person
        # intervened has to be visible in the transcript.
        if resolve_first:
            _resolve_review(journey)

        published_before = len(journey.published)
        result = _drive_point(journey, point, label)

        if expected == "published":
            if check(result.status is PointStatus.PUBLISHED,
                     f"{label} publishes a geometry revision "
                     f"({result.status.value})"):
                journey.published.append(
                    (point.point_id, result.revision_id, result.package_dir))
            else:
                for reason in result.reasons:
                    print(f"{INFO} {reason[:200]}")
                continue
            check(_close(solid.Shape.Volume, _goldens(point.values)["volume"]),
                  f"{label}: the rebuilt fluid volume is pi*R^2*H "
                  f"({solid.Shape.Volume:.6f})")
            _assert_names_survived(journey, label, point.values, identities)
            check(not [r for r in journey.regions.regions.values()
                       if r.review_state.value == "pending_review"],
                  f"{label}: nothing is waiting on a human")
        else:
            _assert_blocked(journey, label, result, identities, published_before)


def _assert_blocked(journey: Journey, label: str, result: PointResult,
                    identities: dict, published_before: int) -> None:
    """A refused point refused, and left the published journey where it was.

    Three separate claims, because passing one of them is easy:

      1. It did not publish, and nothing reached a package directory.
      2. The regions it doubted are *in* review, not silently accepted and not
         quietly renamed -- a half-applied remap is the failure §12.15 exists
         to prevent, and it looks like success from the outside.
      3. The last published revision is still the revision it was. §14.3 step
         10 is "commit or roll back", and a design point that poisoned the
         lineage it forked from would make every earlier package unciteable.
    """
    check(result.status is not PointStatus.PUBLISHED,
          f"{label} is refused ({result.status.value})")
    check(bool(result.reasons),
          f"{label}: and the refusal says which step refused and why")
    if result.reasons:
        print(f"{INFO} {result.reasons[0][:220]}")

    attempted = [s["command"] for s in result.steps]
    check("PUB.PUBLISH_PACKAGE" not in attempted,
          f"{label}: publication was never even attempted -- the plan stops at "
          f"the step that refused ({attempted[-1] if attempted else 'none'})")

    # 2. The doubt is recorded as doubt.
    critical = {name: state for name, state in result.critical_regions.items()}
    check(any(state == "pending_review" for state in critical.values()),
          f"{label}: the critical regions are in review, not accepted "
          f"({critical})")
    for name, sem_id in identities.items():
        region = journey.region(name)
        check(region is not None and str(region.sem_id) == sem_id,
              f"{label}: {name!r} still answers to its own name and stable ID "
              f"-- no half-applied rename")

    # 3. The published lineage is untouched.
    check(len(journey.published) == published_before,
          f"{label}: the sweep's publication count did not move "
          f"({published_before}) -- the refused point produced none of its own")
    if journey.published:
        point_id, revision, directory = journey.published[-1]
        stored = journey.graph.get(_parse_revision(journey, revision))
        check(stored is not None
              and stored.status.value in ("committed", "published"),
              f"{label}: the parent revision this point forked from "
              f"({point_id}) is still {stored.status.value if stored else 'gone'} "
              f"-- the refusal did not poison the lineage behind it")
        check(Path(directory, "manifest.json").exists(),
              f"{label}: and the package that revision published is still on "
              f"disk and still readable")

    package_root = Path(journey.output_root)
    written = [d.name for d in package_root.iterdir()
               if d.is_dir() and d.name == result.point_id]
    check(not written,
          f"{label}: no package directory exists for the refused point "
          f"({result.point_id})")


def _parse_revision(journey: Journey, revision: str):
    """The graph's key for a revision id we are holding as a string."""
    from foamcad.semantic.ids import SemanticId  # noqa: PLC0415

    return SemanticId.parse(revision)


def _resolve_review(journey: Journey) -> None:
    """The human decision, and the proof automation could not have taken it.

    §20.5: "No unattended design point continuing silently after semantic
    invalidation." This is what that costs, measured: the study's own actor is
    refused, and the queue only clears when a person answers it.
    """
    pending = [r for r in journey.regions.regions.values()
               if r.review_state.value == "pending_review"]
    if not check(bool(pending),
                 f"there is a review queue to resolve ({len(pending)})"):
        return

    refused = journey.run("SEM.REVIEW.RESOLVE", region=str(pending[0].sem_id),
                          decision="accept")
    check(refused.status is not LifecycleState.COMMITTED,
          f"the study cannot clear its own review queue "
          f"({refused.status.value})")
    check("human decision" in refused.message,
          f"and it is refused for the stated reason, not by accident")

    # Each resolve is judged on the region it resolved, not on the revision's
    # status. While any region is still queued the revision correctly reports
    # REQUIRES_REVIEW, so only the LAST of these commands can come back
    # COMMITTED -- asserting `succeeded` on every one of them would be
    # asserting that a half-answered queue is a clear one.
    for region in pending:
        done = journey.run("SEM.REVIEW.RESOLVE", actor=Actor.USER,
                           source=Source.GUI, region=str(region.sem_id),
                           decision="accept")
        check(done.status not in (LifecycleState.FAILED,
                                  LifecycleState.ROLLED_BACK),
              f"a person accepts the mapping for {region.display_name!r} "
              f"({done.status.value})")
        check(region.review_state.value == "reviewed_ok",
              f"and that region leaves the queue ({region.review_state.value})")

    still = [r for r in journey.regions.regions.values()
             if r.review_state.value == "pending_review"]
    check(not still,
          f"the queue is empty once every region has been answered "
          f"({len(still)} left)")


# ==================================================== [5] revisions and lineage


def section_lineage(journey: Journey) -> None:
    """Each surviving point left a distinct revision, and they are in order.

    "Publish valid geometry revision" is a claim about the graph, not about a
    return code. A publish that succeeded but reused its parent's revision
    would satisfy every `result.succeeded` assertion ever written and leave a
    study unable to say which geometry produced which result.
    """
    ids = [revision for _, revision, _ in journey.published]
    check(len(ids) >= 4,
          f"{len(ids)} geometry revisions were published across the sweep")
    check(len(set(ids)) == len(ids),
          f"and every one is distinct ({len(set(ids))} unique)")

    ordered = True
    for earlier, later in zip(ids, ids[1:]):
        if not journey.graph.is_ancestor(_parse_revision(journey, earlier),
                                         _parse_revision(journey, later)):
            ordered = False
            check(False, f"{earlier[:16]} is not an ancestor of {later[:16]}")
    if ordered:
        check(True, f"and each is a descendant of the one before it: the sweep "
                    f"is one lineage, not {len(ids)} unrelated publications")

    for _, revision, _ in journey.published:
        stored = journey.graph.get(_parse_revision(journey, revision))
        if stored.parent is None:
            check(False, f"published revision {revision[:16]} has no parent")
            continue
        check(journey.graph.get(stored.parent) is not None,
              f"published revision {revision[:16]} names a parent the graph "
              f"still holds")

    # The manifest is what a downstream product reads, so the revision the
    # graph believes and the revision the package claims have to be the same
    # value. A study that cited the graph while a mesher read the manifest
    # would disagree with itself the first time they were compared.
    published = [p for p in journey.study.points
                 if p.status is PointStatus.PUBLISHED]
    matched = 0
    for point in published:
        if not point.package_dir:
            continue
        manifest = json.loads(
            Path(point.package_dir, "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("revision_id") == point.revision_id:
            matched += 1
        else:
            check(False, f"{point.point_id}: manifest revision "
                         f"{manifest.get('revision_id')} != graph revision "
                         f"{point.revision_id}")
    check(matched == len(published) and matched > 0,
          f"every published manifest carries the revision the graph recorded "
          f"({matched}/{len(published)})")

    # A finding, stated as an assertion rather than as prose. §14.3 step 10 is
    # "commit or roll back", and a point refused at *reconciliation* does
    # neither: it commits into REQUIRES_REVIEW, so the head moves even though
    # nothing was published. The parent revision itself is untouched -- it is
    # immutable and still committed, which the sweep asserted at each refusal
    # -- but `PointResult.parent_untouched` reports False, and that is the
    # honest reading of what happened, not a defect in the property.
    blocked = [p for p in journey.study.points if p.status is PointStatus.BLOCKED]
    check(bool(blocked) and all(not p.parent_untouched for p in blocked),
          f"a point refused at reconciliation still advances the head: "
          f"{len(blocked)} blocked point(s) committed into review rather than "
          f"rolling back, so §14.3's 'commit or roll back' resolves to commit")
    check(all(p.parent_untouched is False for p in journey.study.points),
          f"which is true of every point here, published or not "
          f"({sum(1 for p in journey.study.points if p.parent_untouched)}"
          f"/{len(journey.study.points)} left the head where they found it)")
    print(f"{INFO} there is no committed command to rewind a design point that "
          f"committed into review; RevisionGraph.rewind exists but no matrix "
          f"row exposes it. Recovery is SEM.REVIEW.RESOLVE, which is a human "
          f"decision by design (§20.5).")


# ================================================ [6] what the sweep proved


def section_survival(journey: Journey) -> None:
    """The §12.13 claim, restated over the whole sweep rather than per point.

    Each design point asserted its own goldens as it ran. What this section
    adds is the thing only a sweep can say: the region that answers to "Inlet"
    at the end is the same stable ID it was at the beginning, having had the
    geometry underneath it rebuilt at every point in between, including once
    into a shape the product refused.
    """
    for name, role in (("Inlet", "inlet"), ("Outlet", "outlet"),
                       ("Duct wall", "wall")):
        region = journey.region(name)
        if not check(region is not None, f"{name!r} survived the sweep"):
            continue
        check(region.role.value == role,
              f"and is still a {role}: no design point reclassified it")
        check(region.review_state.value != "invalidated",
              f"and its mapping was never invalidated "
              f"({region.review_state.value})")

    published = [p for p in journey.study.points
                 if p.status is PointStatus.PUBLISHED]
    blocked = [p for p in journey.study.points
               if p.status is PointStatus.BLOCKED]
    check(len(published) >= 3 and len(blocked) >= 1,
          f"the sweep ran to the end with both outcomes in it: "
          f"{len(published)} published, {len(blocked)} blocked")

    # The property the whole section [4] ordering exists to demonstrate: a
    # refused point in the middle of a sweep did not end the sweep.
    statuses = [p.status.value for p in journey.study.points]
    check("blocked" in statuses and statuses[-1] == "published",
          f"and a point was published after a point was refused, so one bad "
          f"design point does not derail the study ({statuses})")


# ================================================== [7] the handoff boundary


def section_boundary(journey: Journey) -> None:
    """Where FoamCAD's journey ends, said out loud.

    §18.5 continues "the mesher generates mesh -> the solver runs simulation ->
    a report generator reports results". None of those three tools is in this
    repository and none of them runs here. This check performs exactly one
    more thing after publication -- it reads the package back with no FoamCAD
    import at all -- and that proves the package is *consumable*, which is a
    strictly weaker claim than "a mesh was generated".

    `StudyResult.record_consumer` is what keeps the two apart: it refuses any
    record that does not declare `is_test_double`, so the study result cannot
    serialise a double's answer as a product's.
    """
    published = [p for p in journey.study.points
                 if p.status is PointStatus.PUBLISHED]
    if not check(bool(published), "there is a published package to hand over"):
        return

    last = published[-1]
    manifest = json.loads(
        (Path(last.package_dir) / "manifest.json").read_text(encoding="utf-8"))
    semantics = manifest["semantics"]
    check(manifest["revision_id"] == last.revision_id,
          f"the package, read with plain json, names the revision the study "
          f"published ({manifest['revision_id'][:16]})")
    regions = semantics["surfaces"] + semantics["volumes"]
    check(len(regions) >= 4,
          f"every named region is in the package ({len(regions)})")

    payload = journey.study.to_dict()
    check(payload["downstream_evidence_class"] == "double-backed",
          f"with no downstream consumer recorded, the study result is not filed "
          f"as real evidence ({payload['downstream_evidence_class']})")
    check(payload["real_downstream_integration"] is False,
          "and states that this is NOT evidence of real downstream integration")
    check("mesher" in payload["evidence_note"]
          and "solver" in payload["evidence_note"]
          and "report generator" in payload["evidence_note"],
          "naming the three tools whose steps were not performed")

    chain = provenance_chain(last, journey.study)
    check(chain["revision_id"] == last.revision_id
          and bool(chain["publication_id"]),
          f"and a report could cite this point end to end: point "
          f"{chain['point_id']} -> revision {chain['revision_id'][:16]} -> "
          f"publication {chain['publication_id'][:16]}")

    print(f"{INFO} JOURNEY BOUNDARY: the three steps after 'Publish valid")
    print(f"{INFO} geometry revision' -- the mesher generates mesh, the solver runs")
    print(f"{INFO} simulation, a report generator reports results -- were NOT performed.")
    print(f"{INFO} Those tools are not part of this repository. What ran")
    print(f"{INFO} above stops at publication; the package was read back,")
    print(f"{INFO} it was not meshed.")


# ====================================================================== runner


def _section(label: str, fn, *args) -> None:
    """Run one section, converting an abort into a visible failure.

    foamcadcmd runs a script as a non-``__main__`` module and exits 0 after
    printing a traceback, so an escaping exception silently stops every later
    section while the runner still grades the check on its partial [PASS]
    count. A section that cannot run is a failure of that section and must not
    take the rest of the journey down with it.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def main() -> int:
    print("=" * 72)
    print("FoamCAD §18.5 parametric-study journey")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    journey = Journey()
    try:
        _section("[1] §18.5's steps exist as committed commands",
                 section_operations, journey)
        _section("[2] The model the study moves, named and published",
                 section_model, journey)
        _section("[3] FoamStudy reads the contract and declares its variables",
                 section_parameters, journey)
        _section("[3b] FoamStudy screens and orders the candidate points",
                 section_schedule, journey)
        _section("[4] The sweep: seven candidates, one document, one graph",
                 section_sweep, journey)
        _section("[5] Every surviving point left a distinct, ordered revision",
                 section_lineage, journey)
        _section("[6] Names survived the geometry moving under them (§12.13)",
                 section_survival, journey)
        _section("[7] The mesher / solver / report generator boundary",
                 section_boundary, journey)
    finally:
        FoamApp.closeDocument(journey.doc.Name)

    print("\n" + "=" * 72)
    if _failures:
        print(f"WORKFLOW STUDY CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        print("=" * 72)
        return 1
    print("WORKFLOW STUDY CHECK: ALL CHECKS PASSED")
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
