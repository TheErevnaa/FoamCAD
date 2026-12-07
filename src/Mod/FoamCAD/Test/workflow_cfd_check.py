# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run Master Plan §18.3 and §18.4 as continuous sessions, end to end.

Every operation these journeys use is already certified against a corpus. That
is not the same claim as this one. A corpus case proves `CFD.ENCLOSURE.BOX`
sizes an enclosure; it does not prove the enclosure you sized is the one the
subtraction consumed, that the fluid volume the subtraction produced is the one
you named, or that the partition you validated is the one that published. Steps
that are individually correct routinely fail to chain -- one step's output is
not the next step's input, a review state blocks a later step, or a gate fires
at the end of a sequence nobody ran in order. §18 is a *sequence*, and until
this file existed nothing in the tree referenced it.

So each journey here is one document, one Facade, one revision graph, and the
steps in the order §18 prints them, with each step's real output fed to the
next. Every step goes through `facade.execute(Command(...))`; where a §18 step
has no committed command that is reported as a finding rather than worked
around.

  §18.3 External CFD domain
      Import or create object -> Repair and defeature -> Create enclosure
      -> Subtract object from enclosure -> Select desired fluid volume
      -> Name fluid volume -> Name inlet/outlet/far-field/ground/object walls
      -> Validate naming partition -> Export package

  §18.4 Internal CFD domain
      Import duct/equipment assembly -> Detect openings and leaks
      -> Create caps -> Extract internal void -> Name fluid volume
      -> Convert cap faces to inlet/outlet names -> Group remaining walls
      -> Create rotating/porous regions if needed -> Validate -> Publish

The crux of each journey is different, and each is asserted directly:

  * §18.3 is the **naming partition**. Every external boundary face must land in
    exactly one named region, and the count in each region is checked against a
    closed form derived from the construction -- a box enclosure has six faces
    and cutting a box out of it adds that box's six, so 1 inlet + 1 outlet +
    3 far-field + 1 ground + 6 object walls = 12, and nothing else exists.
    `SEM.VALIDATE` must then agree, with no `PARTITION.UNASSIGNED_FACE`.
  * §18.4 is **cap identity through a topology change**. A cap is supplied at a
    stated centre with a stated radius; after the extraction rebuilt the solid,
    the face that carries the `inlet` name must be *that* cap -- proven by
    selecting it with a rule that names the supplied centre and the supplied
    radius's area, and getting exactly one face.

Both journeys end at Publish, and both packages are read back from disk with
plain json, importing nothing from FoamCAD. A journey
that ends by writing a manifest nobody reads has not been tested to its last
step.

A third section takes §18.4's conditional step -- "Create rotating/porous
regions if needed" -- in the position §18.4 puts it, after the boundary is
named. It cannot be performed there, and what the section certifies is that the
product refuses rather than publishing names attached to geometry the split
deleted. Every §18 step no committed operation performs as written is collected
in `_GAPS` and printed at the end of every run, passing or otherwise: a journey
that completes by routing around a missing step has still found one.

Goldens are closed-form, from construction arithmetic, and never read from the
implementation under test. They are stated in `_GOLDENS` below.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/workflow_cfd_check.py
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

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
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
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

INFO = "     ->"
_failures: list[str] = []
_counter = [0]

#: Relative tolerance for a kernel volume against its closed form. Booleans on
#: axis-aligned primitives are exact to rounding; 1e-9 is the arithmetic, not a
#: budget for the operations.
TOL_REL = 1e-9


def check(condition, description) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def note(text: str) -> None:
    """A fact about the run that is not itself an assertion."""
    print(f"{INFO} {text}")


# --------------------------------------------------------------- goldens
#
# Every number a journey is graded against, derived here from the construction
# and nowhere else. Stated as arithmetic rather than as decimals so the
# derivation is readable next to the value.

_GOLDENS = {
    # --- §18.3, external ------------------------------------------------
    # A 40x20x20 block at (60,40,40), drilled through by a r=3 bore along +z.
    "ext_block_mm3": 40.0 * 20.0 * 20.0,                       # 16 000
    "ext_bore_mm3": math.pi * 3.0**2 * 20.0,                   # pi r^2 h
    # Defeaturing plugs the bore, so the block returns to its undrilled volume.
    # That equality is the point of the step: the golden is the ORIGINAL box.
    "ext_defeatured_mm3": 40.0 * 20.0 * 20.0,
    # Margins upstream 60 / downstream 100 / side 40 / top 40 / bottom 40 on a
    # block spanning x[60,100] y[40,60] z[40,60] give exactly x[0,200] y[0,100]
    # z[0,100].
    "ext_enclosure_mm3": 200.0 * 100.0 * 100.0,                # 2 000 000
    # The fluid is the enclosure minus the block: 2 000 000 - 16 000.
    "ext_fluid_mm3": 200.0 * 100.0 * 100.0 - 40.0 * 20.0 * 20.0,   # 1 984 000
    # A box has six faces; cutting a box out of it adds that box's six as the
    # cavity wall. Nothing else is created, so the boundary is exactly twelve
    # faces and the five named regions must partition them 1/1/3/1/6.
    "ext_faces": 12,
    "ext_partition": {"inlet": 1, "outlet": 1, "farfield": 3, "ground": 1, "object_wall": 6},
    # --- §18.4, internal ------------------------------------------------
    # A 100x60x60 shell hollowed by an 80x40x40 cavity at (10,10,10) -- 10 mm
    # wall all round -- with two r=8 ports bored through the floor and the roof.
    "int_outer_mm3": 100.0 * 60.0 * 60.0,                      # 216 000
    "int_cavity_mm3": 80.0 * 40.0 * 40.0,                      # 128 000
    "int_port_mm3": math.pi * 8.0**2 * 10.0,                   # pi r^2 t, per port
    "int_wall_mm3": (100.0 * 60.0 * 60.0 - 80.0 * 40.0 * 40.0
                     - 2.0 * math.pi * 8.0**2 * 10.0),
    # Capped at both apertures, the enclosed void is the cavity plus both bores.
    "int_fluid_mm3": 80.0 * 40.0 * 40.0 + 2.0 * math.pi * 8.0**2 * 10.0,
    # Two cap disks + two bore cylinders + the cavity's own six faces. The
    # cavity's floor and roof each keep one face with a hole punched in it, so
    # they are still one face apiece.
    "int_faces": 10,
    "int_partition": {"inlet": 1, "outlet": 1, "wall": 8},
    # A cap disk is the aperture it seals: pi r^2 for the r that was supplied.
    "int_cap_area_mm2": math.pi * 8.0**2,
}


# ------------------------------------------------------------- journey rig


class Journey:
    """One document, one Facade, one revision graph, for the whole sequence.

    This is what makes the file a workflow check rather than another corpus
    check: a fresh facade per operation would hide exactly the failures §18 is
    at risk of. The head is read from the graph on every command, so a step
    that lands in REQUIRES_REVIEW (which still commits and advances the head)
    does not strand the next one.
    """

    def __init__(self, name: str) -> None:
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph,
            regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=self.doc,
        )
        for register in (
            register_cad,
            register_prep,
            register_direct,
            register_naming,
            register_cfd,
            register_publish,
        ):
            register(self.facade)

    def run(self, command_id: str, **params):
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

    def close(self) -> None:
        FoamApp.closeDocument(self.doc.Name)


def _q(value) -> Quantity:
    return Quantity(float(value), "mm")


def _artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def _landed(result) -> bool:
    """Did the step produce a committed revision?

    REQUIRES_REVIEW commits too (the work is real and a reviewer must look at
    it), and several CFD operations are marked review_required by the matrix on
    purpose. A journey that treated review as failure would report a gap where
    the product is behaving exactly as §12.15 requires; a journey that treated
    ROLLED_BACK as success would report a domain that does not exist.
    """
    return result.status in (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW)


def _refused(result) -> bool:
    return result.status in (LifecycleState.ROLLED_BACK, LifecycleState.FAILED)


def _measure(journey, target):
    """CAD.MEASURE, as the journey's only way of reading geometry back.

    Deliberately not `doc.getObject(...).Shape`: §18 is a claim about what the
    product can do through its own surface, and a check that reached around the
    Facade to measure would be certifying the kernel rather than the workflow.
    """
    result = journey.run("CAD.MEASURE", target=target)
    return _artifact(result, "measurement")


def _close_to(observed, golden, label, *, tol=TOL_REL) -> bool:
    if observed is None:
        return check(False, f"{label}: nothing was measured")
    rel = abs(observed - golden) / abs(golden)
    return check(
        rel <= tol,
        f"{label}: {observed:.6f} vs closed-form {golden:.6f} (rel {rel:.2e})",
    )


def _select(journey, target, predicate, label):
    """DIRECT.SELECT.RULE, as the journey's way of picking faces.

    §12.8's serialized predicates are the product's own selection language, so
    the partition below is expressed in it rather than by walking the shape.
    That matters for the §18.4 cap assertion in particular: a rule that names
    the supplied centre and the supplied radius's area, and returns exactly one
    face, IS the identity proof -- nothing about it is read from the extractor.
    """
    result = journey.run("DIRECT.SELECT.RULE", target=target, rule=predicate)
    payload = _artifact(result, "selection_rule")
    if payload is None:
        check(False, f"{label}: DIRECT.SELECT.RULE returned no selection")
        note(result.message)
        return []
    return list(payload["faces"])


#: §12.8 predicate literals for the six sides of a model bounding box. Written
#: once because both journeys partition an axis-aligned domain by side, and a
#: transcription slip between the two would look like a geometry difference.
def _side(name, tolerance=1e-6):
    return {"predicate": "bounding_box_side", "side": name, "tolerance": tolerance}


def _any_side(*names):
    return {"predicate": "or", "terms": [_side(n) for n in names]}


def _not(term):
    return {"predicate": "not", "term": term}


def _all(*terms):
    return {"predicate": "and", "terms": list(terms)}


def _region_of(result):
    """The semantic ID a geometry operation created for its volume.

    Read from the operation's own impacts, which is the whole point: the next
    step must act on the region THIS step produced, not on one found by name.
    """
    created = [i for i in result.semantic_impacts if i.effect == "created"]
    return str(created[0].sem_id) if created else None


def _validation(journey, **params):
    result = journey.run("SEM.VALIDATE", **params)
    return _artifact(result, "validation_report"), result


def _finding_ids(report):
    return [f["id"] for f in report["findings"]] if report else []


def _read_package(out_dir, label, expect_names, volume_golden):
    """Read the published package back from disk with plain json (§17.3).

    Nothing from FoamCAD is imported to read it, so anything resolved here a
    reader outside the product can resolve too. This is the journey's last step
    actually happening rather than a manifest written and never opened.
    """
    try:
        manifest = json.loads((Path(out_dir) / "manifest.json").read_text(encoding="utf-8"))
        semantics = manifest["semantics"]
    except Exception as exc:  # noqa: BLE001 - an unreadable package is a finding
        check(False, f"{label}: the published package could not be read: "
                     f"{type(exc).__name__}: {exc}")
        return
    validation = manifest.get("validation", {})
    check(validation.get("publishable") is True
          and validation.get("summary", {}).get("blocking_error", 0) == 0,
          f"{label}: the package carries a passed validation")
    check(bool(manifest.get("publication_id")) and bool(manifest.get("revision_id")),
          f"{label}: the package carries a publication ID and a revision ID (§17.3)")
    check(manifest.get("units", {}).get("length_unit") not in (None, ""),
          f"{label}: the package declares its length unit (§17.3)")

    names = sorted({s["export_name"] for s in semantics["surfaces"]}
                   | {v["export_name"] for v in semantics["volumes"]})
    for want in expect_names:
        check(want in names,
              f"{label}: the package names {want!r} (saw {names})")

    volumes = [v["volume"] for v in semantics["volumes"]]
    if check(len(volumes) == 1,
             f"{label}: exactly one volume region is published "
             f"({len(volumes)} found)"):
        _close_to(volumes[0], volume_golden,
                  f"{label}: the published fluid volume", tol=1e-6)


# ==================================================================== §18.3


def journey_external() -> None:
    """§18.3, as one session. Nine steps, in the order the Master Plan lists."""
    journey = Journey("workflow_external")
    try:
        _journey_external(journey)
    finally:
        journey.close()


def _journey_external(j: Journey) -> None:
    g = _GOLDENS

    # --- step 1: Import or create object --------------------------------
    # Created rather than imported, and created WITH a defect, so that step 2
    # has something to do. A journey whose repair step repairs nothing has not
    # exercised the join between step 1 and step 2.
    block = j.run("CAD.PRIMITIVE.CREATE", name="Block", kind="box",
                  length=_q(40), width=_q(20), height=_q(20),
                  position=(_q(60), _q(40), _q(40)))
    if not check(block.succeeded, "§18.3 step 1: the object was created"):
        note(block.message)
        return
    bore = j.run("CAD.PRIMITIVE.CREATE", name="Bore", kind="cylinder",
                 radius=_q(3), height=_q(20),
                 position=(_q(80), _q(50), _q(40)))
    if not check(bore.succeeded, "§18.3 step 1: the bore tool was created"):
        return
    drilled = j.run("CAD.BOOLEAN.CUT", base="Block", tool="Bore", name="Widget")
    if not check(drilled.succeeded, "§18.3 step 1: the drilled object was built"):
        note(drilled.message)
        return
    widget = drilled.created[0].identifier
    m = _measure(j, widget)
    _close_to(m["volume_mm3"], g["ext_block_mm3"] - g["ext_bore_mm3"],
              "§18.3 step 1: the object as drilled")

    # --- step 2: Repair and defeature -----------------------------------
    diagnosed = j.run("PREP.ANALYZE", target=widget)
    diagnosis = _artifact(diagnosed, "diagnosis")
    check(diagnosis is not None,
          "§18.3 step 2: PREP.ANALYZE diagnosed the object (§9.1)")

    defeatured = j.run("PREP.DEFEATURE.HOLE", target=widget, max_diameter=_q(8))
    if not check(_landed(defeatured), "§18.3 step 2: PREP.DEFEATURE.HOLE executed"):
        note(defeatured.message)
        return
    clean = defeatured.created[0].identifier
    m = _measure(j, clean)
    # The closed form here is the ORIGINAL box: plugging a through-bore restores
    # exactly the material it removed, and any other answer means the plug was
    # not flush.
    _close_to(m["volume_mm3"], g["ext_defeatured_mm3"],
              "§18.3 step 2: the defeatured object is the undrilled block again")
    check(m["faces"] == 6,
          f"§18.3 step 2: the defeatured block has 6 faces (got {m['faces']})")
    record = _artifact(defeatured, "operation_record")
    check(record is not None and record["deleted"],
          "§18.3 step 2: the repair records which face it removed (§9.3)")

    # A defeature writes a NEW object and leaves the pre-repair body in the
    # document as a top-level object -- FoamCAD's InList never links them, so
    # `top_level_objects` counts both. Its seven faces would then be required
    # external boundary and would block publication at step 8 with findings
    # about geometry the user replaced. §18.3 names no step for this; the
    # product's answer is §16.4's opt-in exclusion, and it has to be issued
    # deliberately. Reported in full at the end of the run.
    excluded = j.run("SEM.VOLUME.CREATE", name="Widget as imported",
                     role="exclusion_volume", intent="intermediate_tool",
                     members=[widget])
    check(_landed(excluded),
          "§18.3 step 2 (unnamed by §18.3): the pre-repair body is excluded "
          "from publication (§16.4)")

    # --- step 3: Create enclosure ---------------------------------------
    enclosure = j.run("CFD.ENCLOSURE.BOX", around=[clean], name="Farfield",
                      flow_axis="+x", up_axis="+z",
                      margins={"upstream": _q(60), "downstream": _q(100),
                               "side": _q(40), "top": _q(40), "bottom": _q(40)})
    if not check(_landed(enclosure), "§18.3 step 3: CFD.ENCLOSURE.BOX executed"):
        note(enclosure.message)
        return
    enc = enclosure.created[0].identifier
    payload = _artifact(enclosure, "enclosure")
    if check(payload is not None, "§18.3 step 3: an enclosure report was emitted"):
        # The join between step 2 and step 3: the enclosure must be sized
        # around the DEFEATURED body. Sized around the drilled one it would be
        # the same box (the bore is interior), so the test is the recorded
        # model bounds, which is what the operation actually read.
        bounds = payload["model_bounds"]
        check(
            bounds["min"] == [60.0, 40.0, 40.0] and bounds["max"] == [100.0, 60.0, 60.0],
            f"§18.3 step 3: the enclosure was sized around the defeatured body "
            f"({bounds['min']} - {bounds['max']})",
        )
    m = _measure(j, enc)
    _close_to(m["volume_mm3"], g["ext_enclosure_mm3"], "§18.3 step 3: the enclosure")

    # --- step 4: Subtract object from enclosure -------------------------
    subtracted = j.run("CFD.SUBTRACT_OBSTACLE", enclosure=enc, obstacle=clean,
                       name="FluidDomain", region_name="External air")
    if not check(_landed(subtracted),
                 "§18.3 step 4: CFD.SUBTRACT_OBSTACLE executed"):
        note(subtracted.message)
        return
    fluid = subtracted.created[0].identifier
    provenance = _artifact(subtracted, "face_provenance")
    if check(provenance is not None, "§18.3 step 4: face provenance was recorded"):
        # The journey's central continuity claim at this step: the subtraction
        # consumed the enclosure step 3 built and the body step 2 produced, not
        # some other object with the same shape.
        check(provenance["enclosure"] == enc and provenance["obstacle"] == clean,
              f"§18.3 step 4: the subtraction consumed the step-3 enclosure and "
              f"the step-2 body ({provenance['enclosure']} - {provenance['obstacle']})")
        check(len(provenance["faces"]["farfield"]) == 6
              and len(provenance["faces"]["wall"]) == 6
              and not provenance["faces"]["ambiguous"],
              f"§18.3 step 4: 6 far-field + 6 wall faces, none ambiguous "
              f"(got {len(provenance['faces']['farfield'])}/"
              f"{len(provenance['faces']['wall'])}/"
              f"{len(provenance['faces']['ambiguous'])})")

    # --- step 5: Select desired fluid volume ----------------------------
    # §11.3 says "select the desired connected volume", and no committed
    # operation does that: the matrix has no CFD.SELECT_VOLUME and
    # DIRECT.SPLIT.BODY splits rather than chooses. What the product offers is
    # the measurement that says the choice is unambiguous, so that is the step,
    # and the gap is reported.
    m = _measure(j, fluid)
    check(m["solids"] == 1 and m["is_closed"] and m["is_valid"],
          f"§18.3 step 5: the fluid domain is one closed valid solid, so the "
          f"desired volume is unambiguous (solids={m['solids']})")
    _close_to(m["volume_mm3"], g["ext_fluid_mm3"],
              "§18.3 step 5: the fluid volume (enclosure - object)")
    check(m["faces"] == g["ext_faces"],
          f"§18.3 step 5: the fluid boundary is {g['ext_faces']} faces "
          f"(6 enclosure + 6 cavity); got {m['faces']}")

    # --- step 6: Name fluid volume --------------------------------------
    # CFD.SUBTRACT_OBSTACLE already created a volume region for its result
    # (§12.18: identity by sem_id, never by object name). The naming step must
    # act on THAT region -- creating a second one over the same solid would put
    # two published volumes on one body.
    region = _region_of(subtracted)
    if not check(region is not None,
                 "§18.3 step 6: step 4 created a volume region to name"):
        return
    named = j.run("SEM.RENAME.DISPLAY", region=region, name="External air volume")
    check(_landed(named),
          "§18.3 step 6: the fluid volume was renamed through the Facade")
    classified = j.run("SEM.VOLUME.CLASSIFY", region=region, role="fluid_volume")
    check(_landed(classified),
          "§18.3 step 6: the volume is classified fluid_volume (§12.1)")
    # Membership, not equality: reconciliation contributes impacts of its own on
    # every mutation, so the claim is that THIS region was the one classified --
    # not that nothing else was touched.
    check(region in {str(i.sem_id) for i in classified.semantic_impacts},
          f"§18.3 step 6: the region classified is the one step 4 produced "
          f"({region})")

    # --- step 7: Name inlet/outlet/far-field/ground/object walls --------
    # The five names §18.3 lists, selected by §12.8 rules over the fluid
    # domain's own bounding box. Counts are closed form: 1/1/3/1/6.
    groups = (
        ("inlet", "inlet", "Inlet", _side("x_min")),
        ("outlet", "outlet", "Outlet", _side("x_max")),
        ("farfield", "farfield", "Farfield", _any_side("y_min", "y_max", "z_max")),
        ("ground", "ground", "Ground", _side("z_min")),
        # Everything that is not on the enclosure boundary is the cavity the
        # object left behind. Expressed as a negation on purpose: it is the
        # remainder by construction, so no face can escape the partition.
        ("object_wall", "wall", "Object wall",
         _not(_any_side("x_min", "x_max", "y_min", "y_max", "z_min", "z_max"))),
    )
    assigned: dict[str, str] = {}
    for key, role, display, predicate in groups:
        faces = _select(j, fluid, predicate, f"§18.3 step 7: {key}")
        want = g["ext_partition"][key]
        if not check(len(faces) == want,
                     f"§18.3 step 7: {key} selects {want} face(s) by construction "
                     f"(got {len(faces)}: {faces})"):
            continue
        result = j.run("SEM.SURFACE.CREATE", name=display, role=role,
                       members=[f"{fluid}.{face}" for face in faces])
        if not check(_landed(result), f"§18.3 step 7: {display!r} was named"):
            note(result.message)
            continue
        for face in faces:
            # Exactly one region per face is what a *partition* means (§12.9);
            # an overlap is a mesh that silently merges two boundaries.
            if face in assigned:
                check(False, f"§18.3 step 7: {face} is claimed by both "
                             f"{assigned[face]!r} and {display!r}")
            assigned[face] = display

    check(len(assigned) == g["ext_faces"],
          f"§18.3 step 7: all {g['ext_faces']} boundary faces are named exactly "
          f"once (got {len(assigned)})")
    # The other half of the continuity claim from step 4: the six faces the rule
    # called object walls must be the six the subtraction recorded as coming
    # from the obstacle. Two independent accounts of the same partition.
    if provenance is not None:
        wall_faces = {f.split(".")[-1] for f in provenance["faces"]["wall"]}
        named_walls = {f for f, d in assigned.items() if d == "Object wall"}
        check(wall_faces == named_walls,
              f"§18.3 step 7: the faces named object walls are exactly those the "
              f"subtraction attributed to the obstacle "
              f"({sorted(named_walls)} vs {sorted(wall_faces)})")

    # --- step 8: Validate naming partition ------------------------------
    report, validated = _validation(j)
    if not check(report is not None, "§18.3 step 8: SEM.VALIDATE produced a report"):
        note(validated.message)
        return
    check(report["faces_examined"] == g["ext_faces"],
          f"§18.3 step 8: the gate examined {g['ext_faces']} faces "
          f"(got {report['faces_examined']}) -- a gate that examined nothing is "
          f"not a clean partition")
    ids = _finding_ids(report)
    check("PARTITION.UNASSIGNED_FACE" not in ids,
          "§18.3 step 8: no PARTITION.UNASSIGNED_FACE")
    check("PARTITION.OVERLAP" not in ids,
          "§18.3 step 8: no PARTITION.OVERLAP")
    if not check(report["publishable"],
                 f"§18.3 step 8: the model is publishable "
                 f"(blocking: {[f['id'] for f in report['findings'] if f['severity'] == 'blocking_error']})"):
        for finding in report["findings"]:
            note(f"{finding['severity']}: {finding['id']} {finding['explanation']}")
        return

    # --- step 9: Export package ------------------------------------
    out = Path(tempfile.mkdtemp(prefix="foamcad_wf_ext_"))
    published = j.run("PUB.PUBLISH_PACKAGE", output_dir=str(out),
                      project_id="workflow-18-3")
    if not check(_landed(published), "§18.3 step 9: PUB.PUBLISH_PACKAGE executed"):
        note(published.message)
        return
    manifest_payload = _artifact(published, "manifest")
    if check(manifest_payload is not None, "§18.3 step 9: a manifest was written"):
        check(manifest_payload["surfaces"] == len(groups)
              and manifest_payload["volumes"] == 1,
              f"§18.3 step 9: the package describes {len(groups)} surface regions "
              f"and 1 volume (got {manifest_payload['surfaces']}/"
              f"{manifest_payload['volumes']})")
    for member in ("manifest.json", "geometry.step", "package.json"):
        check((out / member).exists(),
              f"§18.3 step 9: the package contains {member} (§17.1)")
    _read_package(out, "§18.3 step 9",
                     ("inlet", "outlet", "farfield", "ground", "object_wall"),
                     g["ext_fluid_mm3"])


# ==================================================================== §18.4


#: The two openings of the §18.4 duct, as the analyst picks them: a centre on
#: the aperture plane, an outward normal, and the aperture radius. Held in one
#: place because they are the journey's identity claim -- the same three numbers
#: are handed to CFD.EXTRACT_INTERNAL at step 3 and used at step 6 to prove the
#: named inlet face IS the cap that was supplied.
_CAPS = (
    {"name": "Inlet", "role": "inlet", "display": "Inlet",
     "centre": (30.0, 30.0, 0.0), "normal": (0.0, 0.0, -1.0), "radius": 8.0,
     "side": "z_min"},
    {"name": "Outlet", "role": "outlet", "display": "Outlet",
     "centre": (70.0, 30.0, 60.0), "normal": (0.0, 0.0, 1.0), "radius": 8.0,
     "side": "z_max"},
)


def journey_internal() -> None:
    """§18.4, as one session. Ten steps, in the order the Master Plan lists."""
    journey = Journey("workflow_internal")
    try:
        _journey_internal(journey)
    finally:
        journey.close()


def _build_duct(j: Journey):
    """Step 1's fixture: a plenum with a floor port and a roof port.

    Built through the Facade like everything else. The shape is chosen so the
    fluid is closed form: a rectangular cavity with 10 mm walls, and two
    cylindrical bores through opposite walls whose axes are +z (primitives have
    no orientation parameter, so a duct along x could not be created this way).
    """
    steps = (
        ("CAD.PRIMITIVE.CREATE", dict(name="Shell", kind="box",
                                      length=_q(100), width=_q(60), height=_q(60))),
        ("CAD.PRIMITIVE.CREATE", dict(name="Cavity", kind="box",
                                      length=_q(80), width=_q(40), height=_q(40),
                                      position=(_q(10), _q(10), _q(10)))),
        ("CAD.BOOLEAN.CUT", dict(base="Shell", tool="Cavity", name="Hollow")),
        ("CAD.PRIMITIVE.CREATE", dict(name="InPort", kind="cylinder",
                                      radius=_q(8), height=_q(12),
                                      position=(_q(30), _q(30), _q(-1)))),
        ("CAD.BOOLEAN.CUT", dict(base="Hollow", tool="InPort", name="Bored")),
        ("CAD.PRIMITIVE.CREATE", dict(name="OutPort", kind="cylinder",
                                      radius=_q(8), height=_q(12),
                                      position=(_q(70), _q(30), _q(49)))),
        ("CAD.BOOLEAN.CUT", dict(base="Bored", tool="OutPort", name="Duct")),
    )
    last = None
    for command_id, params in steps:
        last = j.run(command_id, **params)
        if not check(last.succeeded, f"§18.4 step 1: {command_id} "
                                     f"({params.get('name')}) executed"):
            note(last.message)
            return None
    return last.created[0].identifier


def _journey_internal(j: Journey) -> None:
    g = _GOLDENS

    # --- step 1: Import duct/equipment assembly -------------------------
    duct = _build_duct(j)
    if duct is None:
        return
    m = _measure(j, duct)
    _close_to(m["volume_mm3"], g["int_wall_mm3"],
              "§18.4 step 1: the duct wall solid")
    check(m["solids"] == 1 and m["is_valid"],
          f"§18.4 step 1: the assembly is one valid solid (solids={m['solids']})")

    # --- step 2: Detect openings and leaks ------------------------------
    diagnosed = j.run("PREP.ANALYZE", target=duct)
    diagnosis = _artifact(diagnosed, "diagnosis")
    check(diagnosis is not None,
          "§18.4 step 2: PREP.ANALYZE diagnosed the assembly (§9.1)")

    # The detection that matters here is the extractor's own: run uncapped, it
    # must report that the walls enclose nothing and say what would fix it,
    # rather than returning the bore as if it were a domain. That refusal IS
    # ADR-RG4-001's boundary, and it is the honest form of "detect openings".
    uncapped = j.run("CFD.EXTRACT_INTERNAL", walls=[duct], name="Premature",
                     region_name="Premature")
    check(_refused(uncapped) and not uncapped.created,
          f"§18.4 step 2: an uncapped duct is refused a fluid volume "
          f"({uncapped.status.value})")
    check("caps=" in uncapped.message,
          "§18.4 step 2: the refusal names the remedy (supplied caps, §21.5)")
    extraction = _artifact(uncapped, "internal_extraction")
    if check(extraction is not None,
             "§18.4 step 2: the openings are reported, not merely refused"):
        check(not extraction["leaks"] and not extraction["cavities"],
              "§18.4 step 2: nothing was invented -- no cavity, no leak")
        # Worth stating plainly: leak detection compares SOLIDS in an assembly.
        # A one-piece duct is not leak-scanned at all, so "and leaks" is only
        # half-covered by this fixture, and saying so is better than implying
        # the gate ran.
        note("leak detection runs between solids in an assembly (find_leaks); a "
             "one-piece duct has no joint to scan, so §18.4's 'and leaks' is "
             "exercised by corpus/cfd/internal/facade/leaking_joint, not here")

    # --- step 3: Create caps --------------------------------------------
    # PREP.CAP_OPENING is the matrix's cap operation, and it caps FREE-EDGE
    # loops: an open shell that was imported without its ends. A solid duct has
    # no free edges, so it refuses -- correctly for what it does, and it means
    # §18.4's "Create caps" step cannot be performed by it on a solid whose
    # openings are port apertures. Asserted as the refusal it is; the finding
    # is that the product's other capping path is a parameter of the NEXT
    # operation rather than a step of its own, so nothing here produces a cap
    # object the extraction then consumes.
    capped = j.run("PREP.CAP_OPENING", target=duct)
    check(_refused(capped),
          f"§18.4 step 3: PREP.CAP_OPENING refuses a solid duct -- it caps free "
          f"edges, and there are none ({capped.status.value})")
    check("free edges" in capped.message,
          "§18.4 step 3: the refusal says why (no free edges to cap)")
    cap_specs = [{"centre": c["centre"], "normal": c["normal"], "radius": c["radius"]}
                 for c in _CAPS]
    note(f"caps supplied to CFD.EXTRACT_INTERNAL instead: {cap_specs}")

    # --- step 4: Extract internal void ----------------------------------
    extracted = j.run("CFD.EXTRACT_INTERNAL", walls=[duct], caps=cap_specs,
                      name="Fluid", region_name="Duct air")
    if not check(_landed(extracted),
                 "§18.4 step 4: CFD.EXTRACT_INTERNAL executed with the supplied caps"):
        note(extracted.message)
        return
    report = _artifact(extracted, "internal_extraction")
    if check(report is not None, "§18.4 step 4: an extraction report was emitted"):
        check(report["method"] == "capped_shell",
              f"§18.4 step 4: method is capped_shell (got {report['method']!r})")
        check(report["caps_applied"] == len(cap_specs),
              f"§18.4 step 4: {len(cap_specs)} cap(s) were applied "
              f"(got {report['caps_applied']})")
        check(not report["leaks"], "§18.4 step 4: the capped assembly reports no leak")
    if not check(len(extracted.created) == 1,
                 f"§18.4 step 4: one cavity was extracted "
                 f"(got {len(extracted.created)})"):
        return
    fluid = extracted.created[0].identifier
    m = _measure(j, fluid)
    _close_to(m["volume_mm3"], g["int_fluid_mm3"],
              "§18.4 step 4: the internal void (cavity + both bores)")
    check(m["solids"] == 1 and m["is_closed"] and m["is_valid"],
          f"§18.4 step 4: the void is one closed valid solid (§11.2 step 10) "
          f"(solids={m['solids']})")
    check(m["faces"] == g["int_faces"],
          f"§18.4 step 4: the void has {g['int_faces']} faces (2 caps + 2 bores "
          f"+ 6 cavity); got {m['faces']}")

    # The wall solid is still a top-level object: CFD.EXTRACT_INTERNAL adds the
    # cavity as a plain Part::Feature and never links it to the walls, so
    # FoamCAD's InList leaves both at the top. §16.4 anticipates the
    # consequence -- its exclusion list names "after an internal extraction,
    # the wall solid the fluid was carved from" -- but the exclusion is opt-in
    # and §18.4 names no step for issuing it. Issued here, before any face is
    # named, because a region named while a geometric twin of its faces is
    # still top-level is a region reconciliation cannot place.
    excluded = j.run("SEM.VOLUME.CREATE", name="Duct walls", role="solid_volume",
                     intent="intermediate_tool", members=[duct])
    check(_landed(excluded),
          "§18.4 (unnamed by §18.4): the wall solid is excluded from publication "
          "(§16.4) before the boundary is named")

    # --- step 5: Name fluid volume --------------------------------------
    region = _region_of(extracted)
    if not check(region is not None,
                 "§18.4 step 5: step 4 created a volume region to name"):
        return
    named = j.run("SEM.RENAME.DISPLAY", region=region, name="Duct air volume")
    check(_landed(named), "§18.4 step 5: the fluid volume was renamed")
    classified = j.run("SEM.VOLUME.CLASSIFY", region=region, role="fluid_volume")
    check(_landed(classified) and
          region in {str(i.sem_id) for i in classified.semantic_impacts},
          f"§18.4 step 5: the region classified is the one the extraction "
          f"produced ({region})")

    # --- step 6: Convert cap faces to inlet/outlet names ----------------
    # The journey's identity claim. The extraction fused a plug into the wall
    # and handed back a rebuilt solid whose faces are new topology; the face
    # that carries `inlet` must nonetheless be the cap that was supplied. The
    # rule below asserts that with the supplied numbers and nothing else: the
    # aperture centre, and the area pi*r^2 for the supplied r. Exactly one face
    # may satisfy it.
    assigned: dict[str, str] = {}
    for cap in _CAPS:
        label = f"§18.4 step 6: {cap['display'].lower()}"
        identity = _all(
            _side(cap["side"]),
            {"predicate": "centroid_near", "point": list(cap["centre"]),
             "tolerance": 1e-6},
            {"predicate": "area_equals", "value": g["int_cap_area_mm2"],
             "rel_tol": 1e-9},
        )
        faces = _select(j, fluid, identity, label)
        if not check(len(faces) == 1,
                     f"{label}: exactly one face is at the supplied cap centre "
                     f"{cap['centre']} with the supplied cap's area "
                     f"{g['int_cap_area_mm2']:.6f} mm^2 (got {len(faces)}: {faces})"):
            continue
        face = faces[0]
        result = j.run("SEM.SURFACE.CREATE", name=cap["display"], role=cap["role"],
                       members=[f"{fluid}.{face}"])
        if not check(_landed(result),
                     f"{label}: the cap face was named {cap['display']!r}"):
            note(result.message)
            continue
        assigned[face] = cap["display"]
        check(True, f"{label}: cap identity survived the topology change -- the "
                    f"supplied cap at {cap['centre']} is {fluid}.{face}, which "
                    f"now carries the {cap['role']} name")

    # --- step 7: Group remaining walls ----------------------------------
    # The remainder, by construction: everything not on the two aperture
    # planes. 10 - 2 = 8, and a negation cannot let a face escape.
    wall_faces = _select(j, fluid,
                         _not(_any_side(*(c["side"] for c in _CAPS))),
                         "§18.4 step 7: walls")
    if check(len(wall_faces) == g["int_partition"]["wall"],
             f"§18.4 step 7: {g['int_partition']['wall']} wall faces remain "
             f"(got {len(wall_faces)}: {wall_faces})"):
        grouped = j.run("SEM.SURFACE.CREATE", name="Duct wall", role="wall",
                        members=[f"{fluid}.{f}" for f in wall_faces])
        if check(_landed(grouped), "§18.4 step 7: the remaining walls were grouped"):
            for face in wall_faces:
                if face in assigned:
                    check(False, f"§18.4 step 7: {face} is claimed by both "
                                 f"{assigned[face]!r} and 'Duct wall'")
                assigned[face] = "Duct wall"
    check(len(assigned) == g["int_faces"],
          f"§18.4 step 7: all {g['int_faces']} boundary faces are named exactly "
          f"once (got {len(assigned)})")

    # --- step 8: Create rotating/porous regions if needed ---------------
    # "if needed" (§18.4's own wording). A plain plenum needs neither, so the
    # journey takes the conditional branch that does nothing. What the branch
    # would cost is measured in section [3] rather than asserted here, because
    # a step the Master Plan marks conditional must not be forced on a case
    # that does not want it.
    note("§18.4 step 8: no rotating or porous region is needed for a plain "
         "plenum; the conditional branch is exercised in section [3]")

    # --- step 9: Validate ------------------------------------------------
    report, validated = _validation(j)
    if not check(report is not None, "§18.4 step 9: SEM.VALIDATE produced a report"):
        note(validated.message)
        return
    check(report["faces_examined"] == g["int_faces"],
          f"§18.4 step 9: the gate examined {g['int_faces']} faces "
          f"(got {report['faces_examined']})")
    ids = _finding_ids(report)
    check("PARTITION.UNASSIGNED_FACE" not in ids,
          "§18.4 step 9: no PARTITION.UNASSIGNED_FACE")
    check("PARTITION.OVERLAP" not in ids,
          "§18.4 step 9: no PARTITION.OVERLAP")
    if not check(report["publishable"], "§18.4 step 9: the model is publishable"):
        for finding in report["findings"]:
            note(f"{finding['severity']}: {finding['id']} {finding['explanation']}")
        return

    # --- step 10: Publish ------------------------------------------------
    out = Path(tempfile.mkdtemp(prefix="foamcad_wf_int_"))
    published = j.run("PUB.PUBLISH_PACKAGE", output_dir=str(out),
                      project_id="workflow-18-4")
    if not check(_landed(published), "§18.4 step 10: PUB.PUBLISH_PACKAGE executed"):
        note(published.message)
        return
    manifest_payload = _artifact(published, "manifest")
    if check(manifest_payload is not None, "§18.4 step 10: a manifest was written"):
        check(manifest_payload["surfaces"] == 3 and manifest_payload["volumes"] == 1,
              f"§18.4 step 10: the package describes 3 surface regions and 1 "
              f"volume (got {manifest_payload['surfaces']}/"
              f"{manifest_payload['volumes']})")
    for member in ("manifest.json", "geometry.step", "package.json"):
        check((out / member).exists(),
              f"§18.4 step 10: the package contains {member} (§17.1)")
    _read_package(out, "§18.4 step 10", ("inlet", "outlet", "duct_wall"),
                     g["int_fluid_mm3"])


# ============================================ §18.4 step 8, taken


def probe_conditional_zone() -> None:
    """§18.4's conditional step, taken in the position §18.4 puts it.

    §18.4 orders "Group remaining walls -> Create rotating/porous regions if
    needed -> Validate", which reads as a promise that a zone may be created
    after the boundary is named. Splitting the domain replaces the fluid solid
    with two new ones (BUG-029), so every name applied beforehand sits on
    geometry the split retired.

    Since BUG-029 made the halves replace the fluid, reconciliation carries the
    outer names across: the outside half's outer faces are exact geometric
    twins of the fluid's, so inlet, outlet and wall are accepted onto them with
    exact-equivalence evidence (BUG-134; before, the retired fluid stayed in
    the model and the names were sent to review). What this section certifies
    is that the names land on the outside half rather than on retired
    geometry, and that the gate still refuses: the interface the split created
    is unnamed boundary until it is paired and confirmed (§12.10, §12.16).

    The §18.4 ordering finding is reported in `_GAPS`; this is the evidence for
    it. Kept out of the journey above because §18.4 marks the step conditional
    and a plain plenum does not want it -- but a conditional step nobody ever
    takes is an untested step.
    """
    j = Journey("workflow_zone_probe")
    try:
        _probe_conditional_zone(j)
    finally:
        j.close()


def _probe_conditional_zone(j: Journey) -> None:
    # A fluid cylinder r=20, h=100: 3 faces (barrel + two discs).
    fluid_result = j.run("CAD.PRIMITIVE.CREATE", name="Duct", kind="cylinder",
                         radius=_q(20), height=_q(100))
    if not check(fluid_result.succeeded, "§18.4 step 8 probe: the fluid was created"):
        return
    fluid = fluid_result.created[0].identifier
    golden = math.pi * 20.0**2 * 100.0
    m = _measure(j, fluid)
    _close_to(m["volume_mm3"], golden, "§18.4 step 8 probe: the fluid before the split")

    volume = j.run("SEM.VOLUME.CREATE", name="Probe air", role="fluid_volume",
                   members=[fluid])
    check(_landed(volume), "§18.4 step 8 probe: the fluid volume was named")
    for display, role, predicate in (
        ("Probe inlet", "inlet", _side("z_min")),
        ("Probe outlet", "outlet", _side("z_max")),
        ("Probe wall", "wall", _not(_any_side("z_min", "z_max"))),
    ):
        faces = _select(j, fluid, predicate, f"§18.4 step 8 probe: {display}")
        if faces:
            j.run("SEM.SURFACE.CREATE", name=display, role=role,
                  members=[f"{fluid}.{f}" for f in faces])
    before, _ = _validation(j)
    if not check(before is not None and before["publishable"],
                 "§18.4 step 8 probe: the boundary is fully named before the split"):
        return

    # Closed form for the split: a coaxial r=10, h=40 zone from z=30 shares no
    # material with anything outside it, so inside = pi*10^2*40 and outside is
    # the rest.
    inside_golden = math.pi * 10.0**2 * 40.0
    zone = j.run("CFD.POROUS_REGION", fluid=fluid, zone="cylinder",
                 radius=_q(10), height=_q(40),
                 base=(_q(0), _q(0), _q(30)), axis=(0, 0, 1),
                 name="Filter", region_name="Filter medium",
                 outside_name="ClearAir", outside_region_name="Clear air")
    if not check(_landed(zone), "§18.4 step 8 probe: CFD.POROUS_REGION executed"):
        note(zone.message)
        return
    split = _artifact(zone, "zone_split")
    if check(split is not None, "§18.4 step 8 probe: a zone split was recorded"):
        _close_to(split["inside"]["volume_mm3"], inside_golden,
                  "§18.4 step 8 probe: the porous volume")
        _close_to(split["outside"]["volume_mm3"], golden - inside_golden,
                  "§18.4 step 8 probe: the volume left outside it")

    # The split replaced the named solid with two new ones. What must NOT happen
    # is a package that ships anyway with `inlet` pointing at a deleted face.
    after, _ = _validation(j)
    if not check(after is not None,
                 "§18.4 step 8 probe: SEM.VALIDATE produced a report after the split"):
        return
    ids = _finding_ids(after)
    check(not after["publishable"],
          "§18.4 step 8 probe: a zone created after the boundary was named is "
          "NOT quietly publishable -- the gate refuses (§12.16)")
    reconciled = _artifact(zone, "reconciliation")
    carried = {o["display_name"]: o for o in (reconciled or {}).get("outcomes", [])}
    check(all(carried.get(n, {}).get("outcome") == "accepted_automatic"
              and carried[n]["evidence"][0]["method"] == "exact_geometric_equivalence"
              for n in ("Probe inlet", "Probe outlet", "Probe wall")),
          "§18.4 step 8 probe: the split carries inlet, outlet and wall onto the "
          "outside half's identical faces (exact geometric equivalence, BUG-134) "
          f"({ {n: o.get('outcome') for n, o in carried.items()} })")
    outside = split["outside"]["object"] if split else None
    table, head = j.facade._regions, j.graph.head
    on = {r.display_name: sorted({m.object_name for m in table.membership(r.sem_id, head).members})
          for r in table.regions.values() if r.display_name in ("Probe inlet", "Probe outlet", "Probe wall")
          and table.has_membership(r.sem_id, head)}
    check(outside is not None and len(on) == 3 and all(v == [outside] for v in on.values()),
          f"§18.4 step 8 probe: the names now sit on the outside half {outside}, not the retired fluid ({on})")
    check("PARTITION.UNASSIGNED_FACE" in ids,
          f"§18.4 step 8 probe: the geometry the split created is seen as "
          f"unnamed boundary ({before['faces_examined']} faces examined before, "
          f"{after['faces_examined']} after)")

    # §12.15's queue: nothing was left unresolved, so nothing waits in it.
    queue = _artifact(j.run("SEM.REVIEW.LIST"), "review_queue")
    if check(queue is not None, "§18.4 step 8 probe: SEM.REVIEW.LIST answered"):
        pending = {entry["display_name"] for entry in queue["entries"]}
        check(not pending & {"Probe inlet", "Probe outlet", "Probe wall"},
              f"§18.4 step 8 probe: the carried names are not waiting for review "
              f"(got {sorted(pending)})")
    # PUB.PUBLISH_PACKAGE must agree with SEM.VALIDATE. A gate that says "no"
    # while the publisher says "yes" is worse than either answer alone.
    out = Path(tempfile.mkdtemp(prefix="foamcad_wf_zone_"))
    refused = j.run("PUB.PUBLISH_PACKAGE", output_dir=str(out))
    check(_refused(refused) and not list(out.glob("*")),
          f"§18.4 step 8 probe: publication is refused and nothing is written "
          f"({refused.status.value}, {len(list(out.glob('*')))} file(s))")


# ------------------------------------------------------------------- driver


def _section(label, fn, *args) -> None:
    """Run one journey, converting an abort into a visible failure.

    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing a traceback, so an exception escaping one journey would silently
    stop the other while the runner still graded the check on a partial [PASS]
    count. A journey that cannot run is a failure of that journey and must not
    take its neighbour down with it.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


#: Steps §18 names that no committed operation performs as written. Printed at
#: the end of every run, passing or failing: a journey that completes by
#: routing around a missing step has still found one, and burying that in a
#: comment is how it stays missing.
_GAPS = (
    "§18.3 'Select desired fluid volume': no committed operation selects one "
    "connected volume from several. CFD.SUBTRACT_OBSTACLE warns when its result "
    "is disconnected but offers no way to choose; the matrix has no "
    "CFD.SELECT_VOLUME, and DIRECT.SPLIT.BODY splits rather than chooses. The "
    "journey substitutes CAD.MEASURE proving the choice is unambiguous, which "
    "is only available because this fixture yields one solid.",
    "§18.4 'Create caps': PREP.CAP_OPENING caps free-edge loops on an open "
    "shell and refuses a solid duct, whose openings are port apertures rather "
    "than naked edges. The path that does work -- caps=[{centre, normal, "
    "radius}] -- is a parameter of CFD.EXTRACT_INTERNAL, not a step, so 'Create "
    "caps' produces no artifact that 'Extract internal void' then consumes and "
    "the two §18.4 steps cannot be chained as written.",
    "Both journeys need an exclusion command §18 does not name. PREP.DEFEATURE.* "
    "writes a new object and leaves the pre-repair body top-level (FoamCAD's "
    "InList never links them), and CFD.EXTRACT_INTERNAL leaves the wall solid "
    "the fluid was carved from. Both then count as required external boundary "
    "and block publication until an explicit SEM.VOLUME.CREATE with an "
    "exclusion intent (§16.4) claims them.",
    "The §18.4 exclusion above is also ORDER-SENSITIVE, and §18 gives no hint. "
    "`document_signatures` reads every top-level object, so while the wall "
    "solid is still top-level its inner faces are exact geometric twins of the "
    "extracted fluid's wall faces: a wall region named first is reconciled onto "
    "the wall solid, routed to review, and then reported MEMBER.MISSING once "
    "the exclusion hides that solid. Naming after the exclusion works; naming "
    "before it does not, and nothing warns.",
    "§18.4 orders 'Create rotating/porous regions if needed' AFTER the naming "
    "steps. CFD.POROUS_REGION replaces the named solid with two new ones; the "
    "outer names are carried onto the outside half by exact geometric "
    "equivalence (BUG-134), but the zone interface it creates is unnamed "
    "boundary, so the case still needs the interface paired and confirmed "
    "before it publishes (section [3] certifies the gate refuses until then).",
    "§18.4 'Detect openings and leaks': leak detection compares solids in an "
    "assembly, so a one-piece duct is never leak-scanned. Openings are detected "
    "only as the extractor's refusal to find a cavity -- there is no operation "
    "that enumerates open boundary loops and proposes them as openings, which "
    "is §11.2 steps 2-3.",
    "Cap specifications cross the Facade as bare numbers (centre, normal, "
    "radius in mm) rather than as Quantity, unlike every other length on the "
    "command boundary (Contract A.3).",
)


def main() -> int:
    print("=" * 72)
    print("FoamCAD §18 end-to-end CFD workflow check")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    _section("[1] §18.3 External CFD domain, as one continuous session",
             journey_external)
    _section("[2] §18.4 Internal CFD domain, as one continuous session",
             journey_internal)
    _section("[3] §18.4 step 8 taken: a porous region created after the "
             "boundary is named", probe_conditional_zone)

    print("\n" + "-" * 72)
    print("§18 steps with no committed operation as written:")
    for gap in _GAPS:
        print(f"  * {gap}")

    print("\n" + "=" * 72)
    if _failures:
        print(f"WORKFLOW CFD CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("WORKFLOW CFD CHECK: ALL CHECKS PASSED")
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
