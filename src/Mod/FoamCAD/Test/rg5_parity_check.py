# SPDX-License-Identifier: LGPL-2.1-or-later
"""RG5 evidence collection: GUI/headless contract parity, measured.

RG5's question (artifact 6 §7): which operations are deterministic without
GUI state? Its pass criteria demand contract-equivalent results for every
matrix row marked `headless=required`, honest `gui_only` classification for
the rest, and a Worker that loads App/ without Gui/.

**This file collects evidence. It does not close the gate.** The programme
review was explicit: one harness run is a smoke test, and RG5 requires
coverage of every `headless=required` row before anyone may write CLOSED.
So this harness does three honest things:

  1. Runs one canonical, deterministic command corpus through the Facade in
     WHICHEVER environment it finds itself (FoamCADCmd or the full GUI
     binary -- `FoamApp.GuiUp` says which) and records the contract-visible
     outcome per command: status, artifact kinds, and a normalized semantic
     digest with volatile identifiers (revision ids, publication ids,
     timestamps) stripped, because parity is about *contracts*, not ULIDs.
  2. When records from BOTH environments exist, compares them per command
     and reports every divergence as a failure -- a parity harness that
     shrugged at a divergence would be worse than none.
  3. Accounts for coverage against the authoritative matrix: how many
     `headless=required` V1 rows this corpus exercises, and which it does
     not, by name. The uncovered list is the gate's remaining work, printed
     rather than implied.

Records land in corpus/parity/evidence/record-{headless,gui}.json.

Run the headless half:   foamcadcmd Test/rg5_parity_check.py
Run the GUI half:        FoamCAD.exe Test/rg5_parity_check.py
                         (writes its record, then the harness may be
                         terminated; the record is the product)
Then re-run either half to get the comparison.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import evidence_dir  # noqa: E402

# Source-owned evidence location, discovered by anchor rather than a fixed
# parents[n] depth (which resolved to a non-existent build-tree dir). Falls back
# to a Test-local dir only if the source root cannot be found at all.
_EVIDENCE = evidence_dir("parity", "evidence") or (_HERE / "Test" / "_parity_evidence")

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    Quantity,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable, ReviewState  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
#: A failure DETAIL line, not a marker. `[FAIL]` is counted by the release
#: runner, so printing one for an explanatory line makes the runner report
#: more failures than the check itself recorded -- the record disagreeing
#: with reality in the direction that inflates it.
DETAIL = "     ->"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


# --------------------------------------------------------------- the corpus
#
# One deterministic scenario, broad rather than deep: representative
# operations from every registered family, each with integer dimensions and
# fixed names. Fragile cleverness is worse than honest gaps -- anything not
# exercised here is REPORTED uncovered, not smuggled in.


def _cover_remaining(outcomes: list, counter: list) -> None:
    """Exercise the headless=required V1 rows the main corpus does not reach.

    Each is run on fresh, isolated geometry and recorded (any status counts as
    exercised for coverage; the status is what the GUI/headless comparison then
    reads). This is what lets RG5 report coverage of all 88 rows headless.
    """
    import tempfile  # noqa: PLC0415
    import Part  # noqa: PLC0415

    doc = FoamApp.newDocument("rg5cov")
    graph = RevisionGraph(root_actor="user")
    regions = RegionTable()
    facade = Facade(graph=graph, regions=regions, capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    for register in (register_cad, register_direct, register_prep, register_cfd,
                     register_naming, register_param, register_publish):
        register(facade)
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    tmp = Path(tempfile.mkdtemp(prefix="foamcad_rg5cov_"))

    def run(command_id, **params):
        counter[0] += 1
        r = facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                   expected_revision=graph.head, idempotency_key=f"rg5c-{counter[0]}",
                                   params=params))
        outcomes.append({
            "seq": counter[0], "command_id": command_id, "status": r.status.value,
            "artifact_kinds": sorted({a.kind for a in r.artifacts}), "created": len(r.created),
            "pending_after": 0, "pending_regions": [],
            # Coverage-completion rows exercise the remaining headless=required
            # V1 operations for RG5's coverage deliverable. Some legitimately
            # roll back in isolation (e.g. the DIRECT.FILL.HOLE through-hole
            # limitation, KNOWN_ISSUES ISSUE-1); their status is recorded for the
            # GUI/headless comparison but is not part of the main corpus's
            # "ran clean" invariant.
            "coverage": True,
        })
        return r

    def newbox(l, w, h, name, pos=None):
        kw = dict(kind="box", name=name, length=mm(l), width=mm(w), height=mm(h))
        if pos:
            kw["position"] = tuple(mm(c) for c in pos)
        return run("CAD.PRIMITIVE.CREATE", **kw)

    def topface(ident):
        s = doc.getObject(ident).Shape
        for i, f in enumerate(s.Faces, 1):
            try:
                n = f.normalAt(0, 0)
            except Exception:  # noqa: BLE001
                continue
            if abs(n.z - 1) < 1e-6 and abs(n.x) < 1e-6 and abs(n.y) < 1e-6:
                return i
        return None

    # -- DOC lifecycle + imports ----------------------------------------
    run("DOC.CREATE", name="CoverStudy")
    run("DOC.REVISION.CREATE", label="cover")
    run("DOC.REVISION.COMPARE")
    box = Part.makeBox(30, 20, 10)
    for op, ext, exporter in (("DOC.IMPORT.STEP", "step", box.exportStep),
                              ("DOC.IMPORT.BREP", "brep", box.exportBrep),
                              ("DOC.IMPORT.IGES", "iges", box.exportIges),
                              ("DOC.IMPORT.STL", "stl", box.exportStl)):
        f = tmp / f"cov.{ext}"
        exporter(str(f))
        run(op, path=str(f))

    # -- CAD ------------------------------------------------------------
    a = newbox(40, 40, 40, "CovA")
    b = newbox(20, 20, 20, "CovB", pos=(30, 10, 10))
    run("CAD.BOOLEAN.CUT", base=a.created[0].identifier, tool=b.created[0].identifier, name="CovCut")
    a2 = newbox(40, 40, 40, "CovA2")
    b2 = newbox(20, 20, 20, "CovB2", pos=(30, 10, 10))
    run("CAD.BOOLEAN.COMMON", base=a2.created[0].identifier, tool=b2.created[0].identifier, name="CovCommon")
    part = newbox(12, 8, 6, "CovPart")
    run("CAD.ASSEMBLY.PLACE", target=part.created[0].identifier, position=(mm(100), mm(0), mm(0)))
    sk = run("CAD.SKETCH.CONSTRAIN", name="CovProf", plane="XY", width=mm(80), height=mm(60))
    pad = run("CAD.PAD", name="CovPlate", profile=sk.created[0].identifier, length=mm(10))
    # The slot must sit ON the face being entered. CAD.POCKET extrudes along the
    # profile plane's normal with Reversed defaulting to true, so a profile left
    # at z=0 cuts downward into empty space below the pad and removes nothing --
    # the call succeeded while certifying no geometry.
    slot = run("CAD.SKETCH.CONSTRAIN", name="CovSlot", plane="XY",
               position=(mm(0), mm(0), mm(10)), width=mm(10), height=mm(10))
    run("CAD.POCKET", name="CovPocket", base=pad.created[0].identifier, profile=slot.created[0].identifier, depth=mm(3))
    seed = newbox(4, 4, 4, "CovSpoke", pos=(20, 0, 0))
    run("CAD.PATTERN.CIRCULAR", base=seed.created[0].identifier, count=Quantity(6, "count"), angle=Quantity(360, "deg"), axis="Z", name="CovSpokes")
    rp = run("CAD.SKETCH.CONSTRAIN", name="CovRevP", plane="XZ", position=(mm(20), mm(0), mm(0)), width=mm(10), height=mm(20))
    run("CAD.REVOLVE", name="CovRev", profile=rp.created[0].identifier, angle=Quantity(360, "deg"), axis="Z")
    f1 = doc.addObject("Part::Feature", "CovF1"); f1.Shape = Part.makePlane(20, 20)
    f2 = doc.addObject("Part::Feature", "CovF2"); f2.Shape = Part.makePlane(20, 20, FoamApp.Vector(20, 0, 0))
    doc.recompute()
    run("CAD.SURFACE.SEW", name="CovShell", sources=["CovF1", "CovF2"])

    # -- DIRECT ---------------------------------------------------------
    m1 = newbox(50, 40, 30, "CovM1")
    m2 = newbox(30, 30, 30, "CovM2", pos=(30, 20, 10))
    run("DIRECT.COMBINE.MERGE", base=m1.created[0].identifier, tool=m2.created[0].identifier, name="CovMerge")
    s1 = newbox(50, 40, 30, "CovS1")
    s2 = newbox(30, 30, 30, "CovS2", pos=(30, 20, 10))
    run("DIRECT.COMBINE.SUBTRACT", base=s1.created[0].identifier, tool=s2.created[0].identifier, name="CovSub")
    i1 = newbox(50, 40, 30, "CovI1")
    i2 = newbox(30, 30, 30, "CovI2", pos=(30, 20, 10))
    run("DIRECT.COMBINE.INTERSECT", base=i1.created[0].identifier, tool=i2.created[0].identifier, name="CovInt")
    sp1 = newbox(40, 40, 40, "CovSp1")
    sp2 = newbox(140, 140, 140, "CovSp2", pos=(-50, -50, 20))
    run("DIRECT.SPLIT.BODY", base=sp1.created[0].identifier, tool=sp2.created[0].identifier, name="CovSplit")
    # DIRECT.SPLIT.FACE requires a tool; calling it with only `faces=` could
    # never succeed, so this row exercised nothing but the refusal path.
    sf = newbox(40, 40, 40, "CovSF")
    sfk = newbox(60, 60, 10, "CovSFKnife", pos=(-10, -10, 20))
    # faces is refused (BUG-264 NEW-9): the tool splits every face it crosses.
    run("DIRECT.SPLIT.FACE", base=sf.created[0].identifier, tool=sfk.created[0].identifier,
        name="CovSplitFace")
    im1 = newbox(40, 40, 40, "CovIm1")
    im2 = newbox(20, 20, 60, "CovIm2", pos=(10, 10, -10))
    run("DIRECT.IMPRINT", base=im1.created[0].identifier, tool=im2.created[0].identifier, name="CovImprint")
    hb = newbox(50, 50, 40, "CovHB")
    hole = run("CAD.HOLE", base=hb.created[0].identifier, diameter=mm(10), through=True, axis="Z",
               position=(mm(25), mm(25), mm(0)), name="CovHoled")
    run("DIRECT.FILL.HOLE", base=hole.created[0].identifier, name="CovFilled")
    mb = newbox(10, 10, 10, "CovMB")
    run("DIRECT.MOVE.BODY", base=mb.created[0].identifier, position=(mm(50), mm(0), mm(0)))
    run("DIRECT.MOVE.COMPONENT", target=mb.created[0].identifier, position=(mm(10), mm(0), mm(0)))
    cyl = run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="CovCyl", radius=mm(15), height=mm(40))
    cyl_lat = None
    cs = doc.getObject(cyl.created[0].identifier).Shape
    for idx, fc in enumerate(cs.Faces, 1):
        if type(fc.Surface).__name__ == "Cylinder":
            cyl_lat = idx
            break
    run("DIRECT.PULL.CYLINDRICAL", base=cyl.created[0].identifier, faces=[cyl_lat], distance=mm(2), name="CovPullCyl")
    ssk = run("CAD.SKETCH.CONSTRAIN", name="CovRegion", plane="XY", width=mm(20), height=mm(20))
    run("DIRECT.PULL.SKETCH_REGION", base=ssk.created[0].identifier, distance=mm(8), name="CovPullRegion")
    rr = newbox(30, 30, 30, "CovRule")
    run("DIRECT.SELECT.RULE", target=rr.created[0].identifier, surface_type="Plane")
    stk = newbox(40, 30, 20, "CovStk")
    pull = run("DIRECT.PULL.PLANAR", base=stk.created[0].identifier, faces=[topface(stk.created[0].identifier)], distance=mm(5), name="CovPulled")
    run("DIRECT.STACK.SUPPRESS", target=pull.created[0].identifier, suppressed=True)

    # -- PREP -----------------------------------------------------------
    dh = newbox(50, 50, 40, "CovDH")
    dhh = run("CAD.HOLE", base=dh.created[0].identifier, diameter=mm(10), through=True, axis="Z",
              position=(mm(25), mm(25), mm(0)), name="CovDHoled")
    run("PREP.DEFEATURE.HOLE", target=dhh.created[0].identifier, name="CovDefHole")
    df = newbox(40, 40, 40, "CovDF")
    dff = run("CAD.FILLET", base=df.created[0].identifier, radius=mm(3), edges=[1], name="CovFilleted")
    run("PREP.DEFEATURE.FILLET", target=dff.created[0].identifier, name="CovDefFillet")
    dr = newbox(40, 40, 40, "CovDR")
    run("PREP.DEFEATURE.RULE", target=dr.created[0].identifier, name="CovDefRule")
    # Inverted normals: a clean box is a no-op that ORIENT_FIX refuses (TD-L5-008).
    of = doc.addObject("Part::Feature", "CovOrient"); of.Shape = Part.makeBox(20, 20, 20).reversed(); doc.recompute()
    run("PREP.ORIENT_FIX", target="CovOrient", name="CovOriented")
    shell = doc.addObject("Part::Feature", "CovSewShell")
    shell.Shape = Part.Shell(Part.makeBox(30, 30, 30).Faces)
    doc.recompute()
    run("PREP.SEW", target="CovSewShell", name="CovSewn")

    # -- CFD ------------------------------------------------------------
    box_margins = {"upstream": mm(30), "downstream": mm(30), "side": mm(30), "top": mm(30), "bottom": mm(30)}
    body = newbox(20, 20, 20, "CovBody")
    run("CFD.ENCLOSURE.CYLINDER", around=[body.created[0].identifier], margins=box_margins, name="CovEncCyl")
    body2 = newbox(20, 20, 20, "CovBody2")
    run("CFD.ENCLOSURE.SPHERE", around=[body2.created[0].identifier], clearance=mm(30), name="CovEncSph")
    fluid = doc.addObject("Part::Feature", "CovFluid")
    fluid.Shape = Part.makeCylinder(50, 200)
    doc.recompute()
    run("CFD.ROTATING_REGION", fluid="CovFluid", zone="cylinder", radius=mm(30), height=mm(40),
        base=(mm(0), mm(0), mm(80)), axis=(0, 0, 1), name="CovRotor", region_name="CovRot")
    fluid2 = doc.addObject("Part::Feature", "CovFluid2")
    fluid2.Shape = Part.makeCylinder(50, 200)
    doc.recompute()
    run("CFD.POROUS_REGION", fluid="CovFluid2", zone="cylinder", radius=mm(50), height=mm(30),
        base=(mm(0), mm(0), mm(10)), name="CovPorous", region_name="CovPor")
    vane = doc.addObject("Part::Feature", "CovVane"); vane.Shape = Part.makePlane(40, 30); doc.recompute()
    run("CFD.BAFFLE_DEFINE", object="CovVane", name="CovBaffle")

    # -- PARAM ----------------------------------------------------------
    pbox = newbox(100, 60, 40, "CovPBox")
    run("PARAM.REGISTER", name="Cover length", value=mm(100))
    run("PARAM.BIND.PROPERTY", parameter="cover_length", object="CovPBox", property="Length")
    run("PARAM.REGENERATE", values={"cover_length": mm(150)})
    run("PARAM.REGISTER", name="Cover sketch p", value=mm(20))
    run("PARAM.BIND.SKETCH", parameter="cover_sketch_p", object=ssk.created[0].identifier, constraint="width")
    run("PARAM.REGISTER", name="Cover ss", value=mm(5))
    run("PARAM.BIND.SPREADSHEET", parameter="cover_ss", object="CovPBox", alias="B1")
    run("PARAM.REGISTER", name="Cover de", value=mm(5))
    run("PARAM.BIND.DIRECT_EDIT", parameter="cover_de", object=pull.created[0].identifier, property="Distance")

    # -- SEM interface / classify / remap -------------------------------
    nb = newbox(100, 60, 40, "CovNamed")
    nfaces = [f"CovNamed.Face{i}" for i in range(1, len(doc.getObject(nb.created[0].identifier).Shape.Faces) + 1)]
    sa = run("SEM.SURFACE.CREATE", name="CovSideA", role="wall", members=[nfaces[0]])
    sb = run("SEM.SURFACE.CREATE", name="CovSideB", role="wall", members=[nfaces[1]])
    sa_id = next((a.payload["sem_id"] for a in sa.artifacts if a.kind == "semantic_region"), None)
    sb_id = next((a.payload["sem_id"] for a in sb.artifacts if a.kind == "semantic_region"), None)
    if sa_id and sb_id:
        run("SEM.INTERFACE.CREATE", name="CovPair", side_a=sa_id, side_b=sb_id)
    vol = run("SEM.VOLUME.CREATE", name="CovVolume", role="fluid_volume", members=["CovNamed"])
    vol_id = next((a.payload["sem_id"] for a in vol.artifacts if a.kind == "semantic_region"), None)
    if vol_id:
        run("SEM.VOLUME.CLASSIFY", region=vol_id, role="solid_volume")
    from foamcad.semantic.region import GeometricSignature, SurfaceType  # noqa: PLC0415
    from foamcad.direct.handlers import all_face_info  # noqa: PLC0415
    sigs = {}
    for info in all_face_info(doc.getObject(nb.created[0].identifier).Shape):
        kind = info.surface_type.lower()
        sigs[info.reference] = GeometricSignature(
            surface_type=SurfaceType(kind) if kind in {s.value for s in SurfaceType} else SurfaceType.OTHER,
            area=info.area, centroid=info.centroid, normal=info.normal, radius=info.radius, parent_body="CovNamed")
    run("SEM.REMAP", from_revision=str(graph.head), after=sigs)

    # -- PUB generate sub-ops -------------------------------------------
    # A fully-named box publishes; the generate sub-ops need that package context.
    pubbox = newbox(60, 40, 20, "CovPub")
    pf = [f"CovPub.Face{i}" for i in range(1, len(doc.getObject(pubbox.created[0].identifier).Shape.Faces) + 1)]
    run("SEM.SURFACE.CREATE", name="CovInlet", role="inlet", members=[pf[0]])
    run("SEM.SURFACE.CREATE", name="CovWalls", role="wall", members=pf[1:])
    run("SEM.VOLUME.CREATE", name="CovAir", role="fluid_volume", members=["CovPub"])
    out2 = tmp / "pkg"
    run("PUB.GENERATE_EXACT", output_dir=str(out2))
    run("PUB.GENERATE_TESSELLATION", output_dir=str(out2))
    run("PUB.GENERATE_MANIFEST", output_dir=str(out2))

    FoamApp.closeDocument(doc.Name)


def _cover_promoted_and_queries(outcomes: list, counter: list) -> None:
    """Cover the rows the main corpus and the first coverage pass still miss.

    Two groups, and they are missing for two different reasons.

    **The promoted rows.** Sixteen V1 rows were `headless=target` until they
    were promoted to `required` on corpus evidence. Promotion moved them into
    RG5's denominator without adding them to its corpus, so coverage fell to
    92/117 the moment the matrix was corrected -- an honest regression that
    says the parity corpus, not the product, was behind.

    **The queries.** MP 15.9's eleven read models are now matrix rows too, and
    parity applies to a read exactly as it does to a command: a read model that
    answered differently under a GUI would be a divergence RG5 exists to catch.
    They are recorded through the same outcome stream so the GUI/headless
    comparison reads them without knowing they are queries -- a query recorded
    in a separate format could not be compared at all.

    Everything runs on fresh, isolated state; any status counts as exercised,
    and the status is what the comparison then reads.
    """
    import tempfile  # noqa: PLC0415

    import Part  # noqa: PLC0415

    doc = FoamApp.newDocument("rg5cov2")
    graph = RevisionGraph(root_actor="user")
    regions = RegionTable()
    facade = Facade(
        graph=graph, regions=regions, capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(), document=doc,
    )
    for register in (register_cad, register_direct, register_prep, register_cfd,
                     register_naming, register_param, register_publish):
        register(facade)
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    tmp = Path(tempfile.mkdtemp(prefix="foamcad_rg5cov2_"))

    def run(command_id, **params):
        counter[0] += 1
        result = facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=graph.head, idempotency_key=f"rg5q-{counter[0]}",
            params=params,
        ))
        outcomes.append({
            "seq": counter[0], "command_id": command_id, "status": result.status.value,
            "artifact_kinds": sorted({a.kind for a in result.artifacts}),
            "created": len(result.created), "pending_after": 0, "pending_regions": [],
            "coverage": True,
        })
        return result

    def newbox(length, width, height, name, pos=None):
        kw = dict(kind="box", name=name, length=mm(length), width=mm(width), height=mm(height))
        if pos:
            kw["position"] = tuple(mm(c) for c in pos)
        return run("CAD.PRIMITIVE.CREATE", **kw)

    def plusz(ident):
        shape = doc.getObject(ident).Shape
        for index, face in enumerate(shape.Faces, 1):
            try:
                normal = face.normalAt(0, 0)
            except Exception:  # noqa: BLE001
                continue
            if abs(normal.z - 1) < 1e-6 and abs(normal.x) < 1e-6 and abs(normal.y) < 1e-6:
                return index
        return 1

    # -- promoted CAD rows ----------------------------------------------
    loft_a = run("CAD.SKETCH.CONSTRAIN", name="Q_LoftA", plane="XY", width=mm(20), height=mm(20))
    loft_b = run("CAD.SKETCH.CONSTRAIN", name="Q_LoftB", plane="XY",
                 position=(mm(0), mm(0), mm(30)), width=mm(10), height=mm(10))
    if loft_a.created and loft_b.created:
        run("CAD.LOFT", name="Q_Loft",
            sections=[loft_a.created[0].identifier, loft_b.created[0].identifier])

    path = run("CAD.SKETCH.CONSTRAIN", name="Q_SwPath", plane="XZ", width=mm(40), height=mm(30))
    prof = run("CAD.SKETCH.CONSTRAIN", name="Q_SwProf", plane="XY", width=mm(4), height=mm(4))
    if path.created and prof.created:
        run("CAD.SWEEP", name="Q_Sweep",
            profile=prof.created[0].identifier, path=path.created[0].identifier)

    surf = doc.addObject("Part::Feature", "Q_OpenShell")
    surf.Shape = Part.Shell(Part.makeBox(30.0, 24.0, 16.0).Faces[:5])
    doc.recompute()
    run("CAD.SURFACE.FILL", boundary="Q_OpenShell", name="Q_Filled")

    # -- promoted DIRECT rows -------------------------------------------
    shell_box = newbox(46, 34, 22, "Q_Shell")
    if shell_box.created:
        run("DIRECT.SHELL", base=shell_box.created[0].identifier,
            faces=[plusz(shell_box.created[0].identifier)], thickness=mm(3), name="Q_Shelled")

    edge_box = newbox(32, 26, 18, "Q_EdgeRound")
    if edge_box.created:
        ident = edge_box.created[0].identifier
        vertical = [
            i for i, e in enumerate(doc.getObject(ident).Shape.Edges, 1)
            if abs(e.Vertexes[0].Point.z - e.Vertexes[1].Point.z) > 1e-9
        ]
        run("DIRECT.PULL.EDGE_ROUND", base=ident, edges=vertical[:1], radius=mm(4),
            name="Q_Rounded")

    rep_box = newbox(40, 30, 20, "Q_Replace")
    if rep_box.created:
        ident = rep_box.created[0].identifier
        run("DIRECT.REPLACE_FACE.ANALYTIC", base=ident, faces=[plusz(ident)],
            offset=mm(5), name="Q_Replaced")

    fillet_src = doc.addObject("Part::Feature", "Q_FilletSrc")
    block = Part.makeBox(40.0, 30.0, 20.0)
    vertical_edges = [
        e for e in block.Edges
        if abs(e.Vertexes[0].Point.z - e.Vertexes[1].Point.z) > 1e-9
    ]
    fillet_src.Shape = block.makeFillet(3.0, vertical_edges[:1])
    doc.recompute()
    rounds = [
        i for i, f in enumerate(fillet_src.Shape.Faces, 1)
        if type(f.Surface).__name__ == "Cylinder"
    ]
    run("DIRECT.FILL.ROUND", base="Q_FilletSrc", faces=rounds, name="Q_Unrounded")
    run("PREP.DEFEATURE.FILLET", target="Q_FilletSrc", faces=rounds)

    pocket_src = doc.addObject("Part::Feature", "Q_PocketSrc")
    pocket_src.Shape = Part.makeBox(46.0, 36.0, 24.0).cut(
        Part.makeBox(12.0, 10.0, 6.0, FoamApp.Vector(8.0, 8.0, 18.0))
    )
    doc.recompute()
    hull = pocket_src.Shape.BoundBox
    inner = [
        i for i, f in enumerate(pocket_src.Shape.Faces, 1)
        if f.BoundBox.XMin > hull.XMin + 1e-6 and f.BoundBox.XMax < hull.XMax - 1e-6
    ]
    run("DIRECT.FILL.FACE_SET", base="Q_PocketSrc", faces=inner, name="Q_Unpocketed")

    # An open shell is exactly what a cap operation is for: five faces of a
    # box leave one free-edge loop, so the opening is unambiguous.
    capped = doc.addObject("Part::Feature", "Q_CapSrc")
    capped.Shape = Part.Shell(Part.makeBox(33.0, 25.0, 17.0).Faces[:5])
    doc.recompute()
    run("PREP.CAP_OPENING", target="Q_CapSrc", name="Q_Capped")

    patch = doc.addObject("Part::Feature", "Q_LoopSrc")
    patch.Shape = Part.Shell(Part.makeBox(27.0, 19.0, 12.0).Faces[:5])
    doc.recompute()
    run("DIRECT.FILL.LOOP_PATCH", base="Q_LoopSrc", name="Q_Patched")

    # -- promoted CFD rows ----------------------------------------------
    vessel = doc.addObject("Part::Feature", "Q_Vessel")
    vessel.Shape = Part.makeBox(60.0, 44.0, 30.0).cut(
        Part.makeBox(40.0, 24.0, 14.0, FoamApp.Vector(10.0, 10.0, 8.0))
    )
    doc.recompute()
    run("CFD.EXTRACT_INTERNAL", walls=["Q_Vessel"], name="Q_Cavity")

    hot = newbox(30, 20, 10, "Q_Hot")
    cold = newbox(30, 20, 10, "Q_Cold", pos=(0, 0, 10))
    if hot.created and cold.created:
        run("CFD.CHT_SPLIT", fluid=hot.created[0].identifier, solid=cold.created[0].identifier)

    # -- promoted SEM rows ----------------------------------------------
    rule = {
        "entity_kind": "face",
        "predicate": {"kind": "surface_type", "surface_type": "plane"},
    }
    sem_box = newbox(38, 26, 14, "Q_Sem")
    if sem_box.created:
        run("SEM.RULE.EVALUATE", rule=rule, target=sem_box.created[0].identifier)
        run("SEM.SUGGEST_NAMES", target=sem_box.created[0].identifier)
    run("SEM.SELECTION.SAVE", name="Q_Saved", rule=rule)

    # -- the 15.9 read models -------------------------------------------
    #
    # Recorded through the same outcome stream as the commands. A query whose
    # answer differed between a GUI and a Worker would be exactly the
    # divergence this gate exists to find, so it must be comparable, and that
    # means it must be recorded in the shape the comparison already reads.
    try:
        from foamcad.query import Query, query_facade  # noqa: PLC0415

        queries = query_facade(facade)
        for query_id in sorted(queries.query_ids()):
            counter[0] += 1
            try:
                answer = queries.execute(Query(
                    query_id=query_id, actor=Actor.USER, source=Source.GUI, params={},
                ))
                status = answer.status.value
                kinds = sorted(answer.payload) if isinstance(answer.payload, dict) else []
            except Exception as exc:  # noqa: BLE001 - recorded, never fatal
                status = "FAILED"
                kinds = [type(exc).__name__]
            outcomes.append({
                "seq": counter[0], "command_id": query_id, "status": status,
                # A read model's payload keys are its contract surface, so they
                # stand in for artifact kinds: a GUI that answered with a
                # different key set has diverged even if the status matches.
                "artifact_kinds": kinds, "created": 0,
                "pending_after": 0, "pending_regions": [], "coverage": True,
            })
    except ImportError:
        pass

    FoamApp.closeDocument(doc.Name)


def run_corpus() -> dict:
    doc = FoamApp.newDocument("rg5")
    out = Path(tempfile.mkdtemp(prefix="foamcad_rg5_"))

    regions = RegionTable()
    facade = Facade(
        graph=(graph := RevisionGraph(root_actor="user")),
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    for register in (
        register_cad, register_direct, register_prep, register_cfd,
        register_naming, register_param, register_publish,
    ):
        register(facade)

    outcomes: list[dict] = []
    counter = [0]

    def run(command_id, **params):
        counter[0] += 1
        result = facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key=f"rg5-{counter[0]}",
                params=params,
            )
        )
        outcomes.append(
            {
                "seq": counter[0],
                "command_id": command_id,
                "status": result.status.value,
                "artifact_kinds": sorted({a.kind for a in result.artifacts}),
                "created": len(result.created),
                # Review pressure is contract-visible state: two environments
                # whose reconcilers doubt different regions are not at parity,
                # whatever the statuses say.
                "pending_after": sum(
                    1
                    for r in regions.regions.values()
                    if r.review_state.value == "pending_review"
                ),
                "pending_regions": sorted(
                    r.display_name
                    for r in regions.regions.values()
                    if r.review_state.value == "pending_review"
                ),
            }
        )
        return result

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    # -- CAD ------------------------------------------------------------
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(40), width=mm(30), height=mm(20))
    run("CAD.PRIMITIVE.CREATE", kind="cylinder", radius=mm(8), height=mm(25))
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(10), width=mm(10), height=mm(10))
    run("CAD.BOOLEAN.FUSE", base="Box", tool="Cylinder")
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20), height=mm(5))
    run("CAD.FILLET", base="Box002", radius=mm(1), edges=[1])
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20), height=mm(6))
    run("CAD.CHAMFER", base="Box003", distance=mm(1), edges=[1])
    run("CAD.MEASURE", target="Box001")
    run("CAD.DATUM.CREATE", kind="plane", position=(mm(0), mm(0), mm(0)))
    run("CAD.SKETCH.CREATE", plane="XY")
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(15), width=mm(15), height=mm(15))
    run("CAD.MIRROR", base="Box004", plane="YZ")
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(5), width=mm(5), height=mm(5))
    run("CAD.PATTERN.LINEAR", base="Box005", count=Quantity(3, "count"),
        spacing=mm(15), axis="X")
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(30), width=mm(30), height=mm(12))
    run("CAD.SHELL", base="Box006", thickness=mm(2), faces=[6])
    run("CAD.HOLE", base="Box001", diameter=mm(4), position=(mm(0), mm(0), mm(0)))

    # -- DIRECT ----------------------------------------------------------
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(25), width=mm(25), height=mm(25))
    target = doc.Objects[-1].Name
    run("DIRECT.SELECT", target=target, seed=1, intent="single")
    run("DIRECT.PULL.PLANAR", base=target, faces=[6], distance=mm(3))
    pulled = doc.Objects[-1].Name
    run("DIRECT.MOVE.FACE", base=pulled, faces=[6], distance=mm(2))
    moved = doc.Objects[-1].Name
    run("DIRECT.OFFSET.FACE", base=moved, faces=[6], distance=mm(1))

    # -- PREP -------------------------------------------------------------
    run("PREP.ANALYZE", target="Box001")
    # REMOVE_SMALL and HEAL need something genuinely small, or they (correctly)
    # refuse the no-op: give them a 0.05-micron chamfer, the corpus
    # dirty-geometry case. (HEAL on the clean Box002 was a blessed no-op.)
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20), height=mm(8))
    sliver_host = doc.Objects[-1].Name
    run("CAD.CHAMFER", base=sliver_host, distance=Quantity(0.00005, "mm"), edges=[1])
    sliver = doc.Objects[-1].Name
    run("PREP.HEAL", target=sliver)
    run("PREP.REMOVE_SMALL", target=sliver)

    # -- CFD --------------------------------------------------------------
    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(100), width=mm(40), height=mm(20))
    obstacle = doc.Objects[-1].Name
    run("CFD.ENCLOSURE.BOX", around=[obstacle],
        margins={"upstream": mm(100), "downstream": mm(200), "side": mm(50),
                 "top": mm(50), "bottom": mm(50)},
        flow_axis="+x", name="Farfield")
    run("CFD.SUBTRACT_OBSTACLE", enclosure="Farfield", obstacle=obstacle,
        name="Fluid", region_name="Air")
    # Non-zero margins, and not for looks: with margins={} the refinement box
    # is EXACTLY the fluid's bounding box, so its six faces are geometrically
    # identical twins of the fluid's outer faces -- and §12.15's uniqueness
    # rule then correctly sends every named outer face to review at the next
    # reconciliation (two exact candidates, no unique mapping). The first run
    # of this corpus tripped it; the same trap top_level_objects documents.
    run("CFD.REFINEMENT_VOLUME", around=["Fluid"],
        margins={"upstream": mm(10), "downstream": mm(10), "side": mm(10),
                 "top": mm(10), "bottom": mm(10)},
        name="Refine")

    # -- SEM ---------------------------------------------------------------
    # §16.4 first: everything the corpus built on the way here is authoring
    # scratch, and the partition gate is right to demand names for it unless
    # it is excluded on the record. This is the product's own mechanism, not
    # a harness trick -- the first run of this corpus was refused publication
    # for exactly this reason, which was the gate working.
    from foamcad.facade.dispatch import top_level_objects  # noqa: PLC0415

    # Shaped objects only. A shapeless member (the datum plane, the sketch)
    # trips a real reconciler subtlety: the whole-object survival rule tests
    # presence in the after-signature map, which only ever contains faces --
    # so a datum 'vanishes' at every reconciliation and drags its region into
    # review. The partition gate never demands names for shapeless objects
    # anyway (_external_faces skips them), so excluding them buys nothing.
    scratch = [
        obj.Name
        for obj in top_level_objects(doc)
        if obj.Name != "Fluid"
        and getattr(getattr(obj, "Shape", None), "Faces", None)
    ]
    run("SEM.VOLUME.CREATE", name="Authoring scratch", role="solid_volume",
        intent="excluded", members=scratch)

    fluid = doc.getObject("Fluid")
    faces = [f"Fluid.Face{i}" for i in range(1, len(fluid.Shape.Faces) + 1)]
    inlet = run("SEM.SURFACE.CREATE", name="Inlet", role="inlet",
                members=[faces[0]])
    inlet_id = next(
        a.payload["sem_id"] for a in inlet.artifacts if a.kind == "semantic_region"
    )
    walls = run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
    walls_id = next(
        a.payload["sem_id"] for a in walls.artifacts if a.kind == "semantic_region"
    )
    run("SEM.SURFACE.ADD_MEMBER", region=walls_id, members=[faces[1]])
    split = run("SEM.SURFACE.SPLIT", region=walls_id, members=[faces[2]],
                name="Split walls")
    split_id = next(
        (a.payload["sem_id"] for a in split.artifacts
         if a.kind == "semantic_region"),
        None,
    )
    if split_id:
        run("SEM.SURFACE.MERGE", into=walls_id, regions=[split_id])
    run("SEM.RENAME.DISPLAY", region=inlet_id, name="Main inlet")
    run("SEM.RENAME.EXPORT", region=inlet_id, name="inlet_main")
    run("SEM.BULK_RENAME", regions=[walls_id], prefix="Case ")
    run("SEM.DETECT_OVERLAP")
    run("SEM.FIND_UNASSIGNED")
    run("SEM.VALIDATE", require_fluid_volume=False)
    run("SEM.REVIEW.LIST")
    # A deterministic review round-trip: doubt one region by hand, then
    # resolve EVERY pending region -- resolving "the first pending one" once
    # picked a different region than the one just doubted, and the corpus
    # ended unpublishable with the reviewer certain they had reviewed.
    regions.get_region(
        next(r.sem_id for r in regions.regions.values() if r.role.value == "wall")
    ).review_state = ReviewState.PENDING_REVIEW
    for pending_id in [
        str(r.sem_id)
        for r in regions.regions.values()
        if r.review_state is ReviewState.PENDING_REVIEW
    ]:
        run("SEM.REVIEW.RESOLVE", region=pending_id,
            decision="accept", note="rg5 parity corpus")

    # -- PARAM ---------------------------------------------------------------
    # Bound to a scratch box, deliberately: driving the obstacle would
    # regenerate the named fluid mid-corpus and turn this into a
    # reconciliation test, which fc8 already is. Parity wants the same
    # commands, not maximum drama.
    run("PARAM.REGISTER", name="Scratch length", value=mm(15),
        minimum=mm(5), maximum=mm(400))
    run("PARAM.BIND.PROPERTY", parameter="scratch_length", object="Box004",
        property="Length")
    run("PARAM.SET", parameter="scratch_length", value=mm(18))
    run("PARAM.COMPARE")
    run("PARAM.STUDY_CONTRACT")

    # -- PUB -------------------------------------------------------------------
    gatecheck = run("PUB.VALIDATE_PACKAGE")
    report = next(
        (a.payload for a in gatecheck.artifacts if a.kind == "package_validation"),
        {},
    )
    if not report.get("publishable", False):
        # Print the blockers before the publish refusal makes them opaque:
        # a parity corpus that cannot publish is a corpus bug to fix, and
        # the finding IDs are how it gets fixed.
        for finding in report.get("blocking", []):
            print(f"{INFO} blocking: {finding['id']} {finding['entity']}: {finding['why']}")
    run("PUB.PUBLISH_PACKAGE", output_dir=str(out))

    if (out / "manifest.json").exists():
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        normal = {
            "surfaces": sorted(
                (s["export_name"], s["role"], s["member_count"], round(s["area"], 6))
                for s in manifest["semantics"]["surfaces"]
            ),
            "volumes": sorted(
                (v["export_name"], v["classification"], v["body_count"])
                for v in manifest["semantics"]["volumes"]
            ),
        }
    else:
        # A refused publish must still produce a record: the statuses check
        # will fail loudly on it, and the record is how the refusal gets
        # diagnosed. A harness that dies here diagnoses nothing.
        normal = {"unpublishable": True}

    FoamApp.closeDocument(doc.Name)

    # Coverage completion: exercise every remaining headless=required V1 row on
    # fresh, isolated geometry, so the record covers all 88 (RG5's deliverable).
    _cover_remaining(outcomes, counter)
    _cover_promoted_and_queries(outcomes, counter)

    return {
        "gate": "RG5",
        "environment": "gui" if FoamApp.GuiUp else "headless",
        "runtime": {
            "exe": FoamApp.ConfigGet("ExeName") or "FoamCAD",
            "core": ".".join(FoamApp.Version()[0:3]),
            "build_revision": FoamApp.ConfigGet("BuildRevision"),
        },
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "outcomes": outcomes,
        "semantic_digest": normal,
        "exercised": sorted({o["command_id"] for o in outcomes}),
    }


def coverage(record: dict) -> None:
    registry = CapabilityRegistry.from_csv()
    required = sorted(
        c.operation_id
        for c in registry
        if c.release_class.value == "V1" and c.headless.value == "required"
    )
    target = sorted(
        c.operation_id
        for c in registry
        if c.release_class.value == "V1" and c.headless.value == "target"
    )
    exercised = set(record["exercised"])
    covered = [op for op in required if op in exercised]
    uncovered = [op for op in required if op not in exercised]

    print(f"\n{INFO} coverage against the authoritative matrix:")
    print(f"{INFO}   headless=required V1 rows: {len(required)}")
    print(f"{INFO}   exercised by this corpus:  {len(covered)}")
    print(f"{INFO}   NOT yet exercised:         {len(uncovered)}")
    for op in uncovered:
        print(f"{INFO}     - {op}")
    if target:
        print(f"{INFO}   rows still marked headless=target (gate blockers "
              f"regardless of this corpus): {len(target)}")
    print(f"{INFO} the gate cannot close before the uncovered rows have parity")
    print(f"{INFO} evidence; this run does not claim otherwise.")


def _published(value):
    """Both sides in the form they are PUBLISHED in, not the form they are held in.

    Only one of the two records has been through a file. `theirs` was loaded
    from JSON; `mine` is still the live object this session just built. The
    digest is a sorted collection of TUPLES, and JSON has no tuple -- so
    `theirs` comes back as lists and `mine == theirs` was false however
    perfectly the two environments agreed.

    That is not a divergence, it is a comparison against the wrong form, and it
    could not have passed: RG5's central claim was unfalsifiable in the
    direction that mattered, always reporting divergence and so never closable.
    Exactly the error ISSUE-3 was, pointed the other way -- there a check
    claimed a defect that was the detector's; here it claimed a divergence that
    was the serialiser's.

    Round-tripping both sides answers the question actually being asked: not
    "do these two Python objects compare equal", but "would these two
    environments publish the same semantics". Any real difference survives the
    round trip; only the tuple-versus-list artefact does not.
    """
    return json.loads(json.dumps(value, sort_keys=True))


def compare(mine: dict, theirs: dict) -> None:
    print(f"\n[comparison] {mine['environment']} vs {theirs['environment']} "
          f"(recorded {theirs['recorded_at']})")
    mine_by_seq = {o["seq"]: o for o in mine["outcomes"]}
    theirs_by_seq = {o["seq"]: o for o in theirs["outcomes"]}
    check(
        len(mine_by_seq) == len(theirs_by_seq),
        f"both environments ran the same corpus length "
        f"({len(mine_by_seq)} vs {len(theirs_by_seq)})",
    )
    divergent = []
    for seq in sorted(set(mine_by_seq) & set(theirs_by_seq)):
        a, b = mine_by_seq[seq], theirs_by_seq[seq]
        # `artifact_kinds` happens to be a list on both sides today, so this
        # comparison works. It is normalised anyway: the moment anything builds
        # it as a tuple, EVERY command would read as divergent, and a report of
        # 190 divergences is exactly the false alarm that cost this programme a
        # review cycle once already.
        if _published((a["command_id"], a["status"], a["artifact_kinds"])) != _published(
            (b["command_id"], b["status"], b["artifact_kinds"])
        ):
            divergent.append((seq, a, b))
    check(
        not divergent,
        f"every command's contract-visible outcome matches ({len(divergent)} divergent)",
    )
    for seq, a, b in divergent[:8]:
        print(f"{DETAIL} #{seq} {a['command_id']}: "
              f"{a['status']}/{a['artifact_kinds']} vs {b['status']}/{b['artifact_kinds']}")
    check(
        _published(mine["semantic_digest"]) == _published(theirs["semantic_digest"]),
        "the published semantic digests are identical",
    )


def main() -> int:
    print("=" * 72)
    print("RG5 parity evidence (collection only -- the gate stays OPEN)")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}  GuiUp={FoamApp.GuiUp}")
    print("=" * 72)

    record = run_corpus()
    # The main corpus must run clean (COMMITTED or the reconciler's review). The
    # coverage-completion rows (tagged) exercise the remaining headless=required
    # operations for coverage; some legitimately roll back in isolation and are
    # reported separately rather than gating the main corpus.
    main_statuses = {o["status"] for o in record["outcomes"] if not o.get("coverage")}
    check(
        main_statuses <= {"COMMITTED", "REQUIRES_REVIEW"},
        f"the main corpus ran clean in this environment ({main_statuses})",
    )
    cov = [o for o in record["outcomes"] if o.get("coverage")]
    cov_rolled = sorted({o["command_id"] for o in cov if o["status"] == "ROLLED_BACK"})
    print(f"{INFO} coverage-completion rows: {len(cov)} exercised; "
          f"{len(cov_rolled)} rolled back in isolation "
          f"(recorded for GUI/headless comparison): {cov_rolled}")

    _EVIDENCE.mkdir(parents=True, exist_ok=True)
    mine_path = _EVIDENCE / f"record-{record['environment']}.json"
    with open(mine_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(f"{INFO} record written: {mine_path}")

    other = "gui" if record["environment"] == "headless" else "headless"
    other_path = _EVIDENCE / f"record-{other}.json"
    if other_path.exists():
        compare(record, json.loads(other_path.read_text(encoding="utf-8")))
    else:
        print(f"{INFO} no {other} record yet ({other_path}); parity is")
        print(f"{INFO} UNMEASURED until both halves exist. Run the {other} half.")

    coverage(record)

    print("\n" + "=" * 72)
    if _failures:
        print(f"RG5 PARITY: {len(_failures)} FAILED")
        for failure in _failures:
            print(f"  - {failure}")
    else:
        print("RG5 PARITY: EVIDENCE RECORDED (the gate stays OPEN)")
    print("=" * 72)
    return 1 if _failures else 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
