# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-25: the CFD-prep journey as two continuous facade sessions (Q08, Q10, Q11, Q18).

Route for every step: "headless facade" (FoamCADCmd), read back with CAD.MEASURE / shape reads.  Not a GUI pass;
the GUI half is w4_n925_cfd_journey_gui_check.py.  The oracle is Plan/artifacts/plan015-W4-20261024/N9-25/ORACLE.md,
written before this ran; every golden below is a closed form from the construction.

  A. external aero: dirty assembly -> faults -> protect passage -> selective heal -> repeat Auto-Prep (idempotent)
     -> enclosure -> subtract -> partition -> validate -> publish (read back by a SECOND process and plain json)
     -> upstream edit -> revalidate.
  B. internal: dirty manifold (duplicate import) -> faults -> detect openings -> leak refusal -> cap all -> fluid
     -> CHT heater (non-conformal report, split, conformal) -> regions -> validate -> publish -> wall edited outside
     the facade (stale blocks every PUB.* and names the fluid) -> re-extract -> publish.

Judged by [PASS]/[FAIL] lines.  Meshability is out of scope: nothing here says anything about mesh quality.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

import _autoprep_fixture as fx  # noqa: E402
import _volume_fixtures as vf  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]
READER = Path(__file__).resolve().parent / "w4_n925_step_reader.py"


def check(ok, label, detail=""):
    detail = str(detail)
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + detail[:260]) if detail else ""), flush=True)
    if not ok:
        _failures.append(label)
    return bool(ok)


def note(text):
    print("     -> %s" % text, flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def rel(a, b):
    return abs(a - b) / max(abs(b), 1e-12)


def art(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def landed(result):
    return result.status in (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW)


class Session:
    def __init__(self, tag):
        self.doc = FoamApp.newDocument("w4n925_%s" % tag)
        self.graph = RevisionGraph(root_actor="user")
        self.regions = RegionTable()
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        for register in (register_cad, register_prep, register_cfd, register_naming, register_publish):
            register(self.facade)

    def run(self, command_id, mode=ExecutionMode.EXECUTE, **params):
        _n[0] += 1
        return self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                           expected_revision=self.graph.head, mode=mode,
                                           idempotency_key="w4n925-%d" % _n[0], params=params))

    def add(self, name, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        self.doc.recompute()
        return obj

    def solids_volume(self, name):
        return sum(s.Volume for s in self.doc.getObject(name).Shape.Solids)

    def exclude(self, names, label):
        r = self.run("SEM.VOLUME.CREATE", name=label, role="exclusion_volume", intent="intermediate_tool",
                     members=list(names))
        return check(landed(r), "%s: retained intermediates excluded from publication" % label, r.message)

    def validation(self, **params):
        r = self.run("PUB.VALIDATE_PACKAGE", **params)
        return r, art(r, "package_validation")

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def digest(shape):
    return hashlib.sha256(shape.exportBrepToString().encode()).hexdigest()


def cyl_faces(shape, radius):
    return [f for f in shape.Faces if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - radius) < 1e-6]


def reread_step(step_path, out_dir):
    """Independent OCCT reader in a second FoamCADCmd process (imports nothing from foamcad)."""
    out = Path(out_dir) / "reread.json"
    env = dict(os.environ, W4N925_STEP=str(step_path), W4N925_OUT=str(out))
    exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
    proc = subprocess.run([str(exe), str(READER)], env=env, capture_output=True, timeout=300)
    if not out.exists():
        return {"ok": False, "error": "reader wrote nothing (exit %s)" % proc.returncode}
    return json.loads(out.read_text(encoding="utf-8"))


def read_package(folder, label):
    try:
        manifest = json.loads((Path(folder) / "manifest.json").read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        check(False, "%s: manifest.json is readable with plain json" % label, "%s: %s" % (type(exc).__name__, exc))
        return None
    check(True, "%s: manifest.json is readable with plain json" % label)
    return manifest


# ------------------------------------------------------------------ A


def journey_external(out_root):
    print("\nA. EXTERNAL AERO: dirty assembly -> publish -> upstream edit")
    s = Session("ext")
    try:
        _journey_external(s, out_root)
    finally:
        s.close()


def _journey_external(s, out_root):
    obj = s.add("DirtyAssembly", fx.build_shape())
    shape0 = obj.Shape
    v_plate = 8000.0 - math.pi * 0.4 ** 2 * 10.0 - math.pi * 0.6 ** 2 * 3.0 - 0.5 * 0.01 * 0.01 * 20.0
    v_sum = v_plate + 2 * 6000.0
    check(rel(sum(x.Volume for x in shape0.Solids), v_sum) < 1e-6,
          "fixture: solid volumes match the closed form %.6f" % v_sum, sum(x.Volume for x in shape0.Solids))
    passage0 = [round(f.Area, 6) for f in cyl_faces(shape0, 0.4)]
    check(passage0 == [round(math.pi * 0.8 * 10.0, 6)], "fixture: one passage wall of area pi*0.8*10", passage0)

    # --- faults
    r = s.run("PREP.ANALYZE", target="DirtyAssembly")
    diag = art(r, "diagnosis") or {}
    ids = [f["id"] for f in diag.get("findings", [])]
    check(diag.get("solids") == 3, "faults: analysis counts 3 solids", diag.get("solids"))
    check("GEOM.OVERLAP" in ids, "faults: the duplicate is reported as an overlap", ids)
    overlap = next((f for f in diag.get("findings", []) if f["id"] == "GEOM.OVERLAP"), None)
    check(overlap is not None and abs(overlap["evidence"]["volume_mm3"] - 6000.0) < 1e-3,
          "faults: overlap volume 6000 mm^3", overlap and overlap["evidence"])
    gaps = [f for f in diag.get("findings", []) if f["id"] == "GEOM.THIN_GAP"]
    check(len(gaps) == 2 and all(abs(g["evidence"]["distance_mm"] - 0.05) < 1e-9 for g in gaps),
          "faults: two 0.05 mm gaps reported", [g["evidence"]["distance_mm"] for g in gaps])
    check("GEOM.SLIVER_FACES" in ids, "faults: the sliver face is reported", ids)
    check(rel(diag.get("volume_mm3", 0.0), v_sum) < 1e-6,
          "faults: analysis volume equals the sum of the solid volumes %.3f" % v_sum, diag.get("volume_mm3"))
    check(overlap is not None and ("DUPLICATES" in json.dumps(overlap) or overlap.get("auto_repair_available")),
          "faults: the overlap finding of an exact duplicate points at PREP.REMOVE_DUPLICATES",
          overlap and (overlap.get("suggested_action"), overlap.get("auto_repair_available")))

    # --- protect passage, refusal names the protection
    wall = fx.passage_face_index(shape0)
    r = s.run("PREP.PROTECT", target="DirtyAssembly", faces=[wall], label="bleed passage")
    check(landed(r), "protect: the 0.8 mm passage wall is protected", r.message)
    r = s.run("PREP.DEFEATURE.HOLE", target="DirtyAssembly", faces=[wall])
    text = " ".join([str(r.message)] + [str(w) for w in r.warnings]).lower()
    check("protect" in text and cyl_faces(obj.Shape, 0.4) and digest(obj.Shape) == digest(shape0),
          "protect: removing the passage is refused naming the protection, shape byte-identical", text[:160])

    # --- selective heal
    r = s.run("PREP.REMOVE_DUPLICATES", target="DirtyAssembly")
    check(landed(r), "heal 1: duplicates removed", r.message)
    dup = r.created[0].identifier
    check(len(s.doc.getObject(dup).Shape.Solids) == 2 and rel(s.solids_volume(dup), v_plate + 6000.0) < 1e-9,
          "heal 1: 2 solids, volume %.6f" % (v_plate + 6000.0), s.solids_volume(dup))
    r = s.run("PREP.REMOVE_SMALL", target=dup)
    check(landed(r), "heal 2: sliver removed", r.message)
    healed = r.created[0].identifier
    hs = s.doc.getObject(healed).Shape
    check(abs(s.solids_volume(healed) - (v_plate + 6000.0 + 0.001)) < 1e-6,
          "heal 2: volume + 0.001 mm^3 (the chamfer sliver)", s.solids_volume(healed))
    check([round(f.Area, 6) for f in cyl_faces(hs, 0.4)] == passage0, "heal: the protected passage wall is unchanged",
          [round(f.Area, 6) for f in cyl_faces(hs, 0.4)])
    xs = sorted(x.BoundBox.XMin for x in hs.Solids)
    check(abs(xs[1] - (fx.PLATE[0] + fx.GAP_MM)) < 1e-6, "heal: the 0.05 mm gap is still there", xs)
    check(len(hs.Solids) == 2 and all(x.isValid() for x in hs.Solids), "heal: 2 valid solids")

    # --- Auto-Prep on a fresh copy, then repeat for idempotence
    twin = s.add("DirtyTwin", fx.build_shape())
    s.run("PREP.PROTECT", target="DirtyTwin", faces=[fx.passage_face_index(twin.Shape)], label="bleed passage")
    h0 = s.graph.head
    r = s.run("PREP.AUTO", target="DirtyTwin", preset="external_aero")
    rep = art(r, "autoprep_report") or {}
    check(landed(r) and rep.get("changed") is True and rep.get("after", {}).get("solids") == 2,
          "auto-prep: applied once, 2 solids", (r.message, rep.get("after")))
    check(rep.get("ready") is False and any("THIN_GAP" in x for x in rep.get("not_ready_because", [])),
          "auto-prep: verdict is NOT ready because of the 0.05 mm gap", rep.get("not_ready_because"))
    auto = rep.get("result")
    check(auto and [round(f.Area, 6) for f in cyl_faces(s.doc.getObject(auto).Shape, 0.4)] == passage0,
          "auto-prep: protected passage unchanged", auto)
    n_obj, d_auto, head1 = len(s.doc.Objects), digest(s.doc.getObject(auto).Shape), s.graph.head
    r2 = s.run("PREP.AUTO", target=auto, preset="external_aero")
    rep2 = art(r2, "autoprep_report") or {}
    stages = [(x["stage"], x["status"]) for x in rep2.get("stages", [])]
    check(landed(r2) and rep2.get("changed") is False and not r2.created,
          "idempotent: second Auto-Prep reports changed=False and creates nothing", (r2.message, rep2.get("changed")))
    check(len(s.doc.Objects) == n_obj and digest(s.doc.getObject(auto).Shape) == d_auto,
          "idempotent: object count and geometry digest identical", (n_obj, len(s.doc.Objects)))
    check(all(st in ("nothing_to_do", "skipped") or name == "check" for name, st in stages),
          "idempotent: every repair stage is nothing_to_do/skipped", stages)
    note("revision head %s -> %s after the no-op Auto-Prep (a no-op committing a revision is recorded as BUG-1861 if so)"
         % (head1, s.graph.head))
    check(s.graph.head == head1, "idempotent: a no-op Auto-Prep adds no revision", (head1, s.graph.head))
    r3 = s.run("PREP.AUTO", target=auto, preset="external_aero", mode=ExecutionMode.DRY_RUN)
    check(len(s.doc.Objects) == n_obj, "dry-run: nothing committed", r3.message)

    # --- enclosure + fluid (chain on the selectively healed body)
    r = s.run("CFD.ENCLOSURE.BOX", around=[healed], name="Farfield", flow_axis="+x", up_axis="+z",
              margins={"upstream": mm(30), "downstream": mm(60), "side": mm(20), "top": mm(20), "bottom": mm(20)})
    check(landed(r), "enclosure: created", r.message)
    enc = r.created[0].identifier
    check(abs(s.doc.getObject(enc).Shape.Volume - 160.05 * 60 * 50) < 1e-6, "enclosure: 160.05 x 60 x 50",
          s.doc.getObject(enc).Shape.Volume)
    r = s.run("CFD.SUBTRACT_OBSTACLE", enclosure=enc, obstacle=healed, name="FluidDomain", region_name="External air")
    check(landed(r), "fluid: obstacle subtracted", r.message)
    fluid = r.created[0].identifier
    fshape = s.doc.getObject(fluid).Shape
    v_fluid = 160.05 * 60 * 50 - (v_plate + 6000.0 + 0.001)
    check(len(fshape.Solids) == 1 and fshape.isValid() and rel(fshape.Volume, v_fluid) < 1e-9,
          "fluid: one valid solid, volume %.6f" % v_fluid, fshape.Volume)
    check([round(f.Area, 6) for f in cyl_faces(fshape, 0.4)] == passage0,
          "fluid: the passage bore is a wall of the fluid domain (area pi*0.8*10)",
          [round(f.Area, 6) for f in cyl_faces(fshape, 0.4)])
    prov = art(r, "face_provenance") or {}
    n_wall = len(hs.Faces)
    check(len(prov.get("faces", {}).get("farfield", [])) == 6 and len(prov["faces"]["wall"]) == n_wall
          and not prov["faces"]["ambiguous"],
          "fluid: 6 far-field + %d wall faces, none ambiguous" % n_wall,
          {k: len(v) for k, v in prov.get("faces", {}).items()})

    # --- partition and publish
    far = [int(f.replace("Face", "")) for f in prov["faces"]["farfield"]]
    wal = [int(f.replace("Face", "")) for f in prov["faces"]["wall"]]
    bb = fshape.BoundBox
    sides = {}
    for i in far:
        c = fshape.Faces[i - 1].CenterOfMass
        key = ("x_min" if abs(c.x - bb.XMin) < 1e-6 else "x_max" if abs(c.x - bb.XMax) < 1e-6 else
               "y" if abs(c.y - bb.YMin) < 1e-6 or abs(c.y - bb.YMax) < 1e-6 else
               "z_min" if abs(c.z - bb.ZMin) < 1e-6 else "z_max")
        sides.setdefault(key, []).append(i)
    plan = [("Inlet", "inlet", sides.get("x_min", [])), ("Outlet", "outlet", sides.get("x_max", [])),
            ("Far field", "farfield", sides.get("y", []) + sides.get("z_max", [])),
            ("Ground", "ground", sides.get("z_min", [])), ("Body wall", "wall", wal)]
    check([len(p[2]) for p in plan] == [1, 1, 3, 1, n_wall], "partition: 1/1/3/1/%d by construction" % n_wall,
          [len(p[2]) for p in plan])
    for display, role, faces in plan:
        r = s.run("SEM.SURFACE.CREATE", name=display, role=role, members=["%s.Face%d" % (fluid, i) for i in faces])
        check(landed(r), "partition: %s named (%d faces)" % (display, len(faces)), r.message)
    s.exclude(["DirtyAssembly", "DirtyTwin", dup, auto, healed], "Intermediates A")
    r, payload = s.validation()
    block = [(b["id"], b.get("entity")) for b in (payload or {}).get("blocking", [])]
    check(payload is not None and payload["publishable"], "validate: publishable", block[:6])
    out = out_root / "ext_publish"
    r = s.run("PUB.PUBLISH_PACKAGE", output_dir=str(out), project_id="w4-n925-ext")
    check(landed(r) and (out / "manifest.json").exists(), "publish: package written", r.message)
    man = read_package(out, "publish")
    if man:
        names = sorted(x.get("name", x.get("display_name", "?")) for x in man.get("semantics", {}).get("surfaces", [])) \
            if isinstance(man.get("semantics"), dict) else []
        note("manifest surfaces: %s" % names)
        check(len(names) == 5, "publish: manifest lists the 5 named surface regions", names)
    reread = reread_step(out / "geometry.step", out)
    check(reread.get("ok") and reread["solids"] == 1 and rel(reread["volume"], v_fluid) < 1e-6,
          "publish: independent OCCT process re-reads 1 solid of volume %.3f" % v_fluid, reread)
    check_areas(man, 160.05, "publish")

    # --- upstream edit and revalidate
    r = s.run("CAD.FEATURE.SET", object=enc, property="Length", value=mm(200))
    check(landed(r), "edit: Farfield.Length 160.05 -> 200 through CAD.FEATURE.SET", r.message)
    fshape = s.doc.getObject(fluid).Shape
    v_fluid2 = 200.0 * 60 * 50 - (v_plate + 6000.0 + 0.001)
    check(rel(fshape.Volume, v_fluid2) < 1e-9, "edit: fluid followed, volume %.6f" % v_fluid2, fshape.Volume)
    check([round(f.Area, 6) for f in cyl_faces(fshape, 0.4)] == passage0, "edit: passage wall still intact")
    r, payload = s.validation()
    block = [(b["id"], b.get("entity")) for b in (payload or {}).get("blocking", [])]
    note("after the edit: publishable=%s blocking=%s" % (payload and payload["publishable"], block[:4]))
    out2 = out_root / "ext_publish_after_edit"
    r = s.run("PUB.PUBLISH_PACKAGE", output_dir=str(out2))
    # PLAN-038 F-11-28: each face is known by what it comes from, so the names follow the edit; the areas below prove it
    check(landed(r) and not block, "revalidate: the names follow the edit and nothing waits for a review", (r.message, block[:3]))
    queue = (art(s.run("SEM.REVIEW.LIST"), "review_queue") or {})
    entries = queue.get("entries") or queue.get("regions") or []
    check(not entries, "review: the queue is empty", [e["display_name"] for e in entries])
    r, payload = s.validation()
    block = [(b["id"], b.get("entity")) for b in (payload or {}).get("blocking", [])]
    check(payload is not None and payload["publishable"], "revalidate: publishable", block[:4])
    check(landed(r) and (out2 / "manifest.json").exists(), "revalidate: package written", r.message)
    man2 = read_package(out2, "revalidate")
    check_areas(man2, 200.0, "revalidate")
    reread = reread_step(out2 / "geometry.step", out2)
    check(reread.get("ok") and reread["solids"] == 1 and rel(reread["volume"], v_fluid2) < 1e-6,
          "revalidate: independent re-read matches the EDITED fluid volume %.3f (not the old one)" % v_fluid2, reread)


def check_areas(man, length, label):
    """Silent-wrong-association oracle: each named region's area against the enclosure arithmetic."""
    if not man:
        return
    surfaces = man.get("semantics", {}).get("surfaces", []) if isinstance(man.get("semantics"), dict) else []
    area = {x.get("display_name"): x.get("area") for x in surfaces}
    want = {"Inlet": 60.0 * 50.0, "Outlet": 60.0 * 50.0, "Far field": 2 * length * 50.0 + length * 60.0,
            "Ground": length * 60.0}
    bad = {k: (area.get(k), v) for k, v in want.items() if area.get(k) is None or abs(area[k] - v) > 1e-6}
    check(not bad, "%s: named region areas match the enclosure arithmetic for L=%s (Inlet/Outlet 3000, Far field, Ground)"
          % (label, length), bad or {k: area.get(k) for k in want})


# ------------------------------------------------------------------ B


def manifold_shape():
    half = 60.0
    block = Part.makeBox(2 * half, 2 * half, 2 * half, V(-half, -half, -half))

    def cyl(radius, length, d):
        return Part.makeCylinder(radius, length, V(0, 0, 0), V(*d))
    return block.cut([Part.makeSphere(15.0), cyl(4, 70, (1, 0, 0)), cyl(4, 70, (-1, 0, 0)), cyl(4, 70, (0, 1, 0)),
                      cyl(4, 40, (0, 0, 1))])


def journey_internal(out_root):
    print("\nB. INTERNAL MANIFOLD + CHT: dirty import -> caps -> fluid -> heater -> publish -> stale")
    s = Session("int")
    try:
        _journey_internal(s, out_root)
    finally:
        s.close()


def _journey_internal(s, out_root):
    one = manifold_shape()
    v_one = one.Volume
    s.add("Manifold", Part.makeCompound([one, one.copy()]))
    r = s.run("PREP.ANALYZE", target="Manifold")
    diag = art(r, "diagnosis") or {}
    ids = [f["id"] for f in diag.get("findings", [])]
    ov = next((f for f in diag.get("findings", []) if f["id"] == "GEOM.OVERLAP"), None)
    check(diag.get("solids") == 2 and ov is not None and rel(ov["evidence"]["volume_mm3"], v_one) < 1e-6,
          "faults: 2 solids, overlap = one whole solid (%.1f mm^3)" % v_one, (diag.get("solids"), ov and ov["evidence"]))
    r = s.run("PREP.REMOVE_DUPLICATES", target="Manifold")
    check(landed(r), "heal: duplicate solid removed", r.message)
    clean = r.created[0].identifier
    check(len(s.doc.getObject(clean).Shape.Solids) == 1 and rel(s.solids_volume(clean), v_one) < 1e-9,
          "heal: 1 solid of the original volume", s.solids_volume(clean))

    r = s.run("CFD.DETECT_OPENINGS", walls=[clean])
    props = (art(r, "opening_proposals") or {}).get("proposals", [])
    areas = sorted(round(p["area_mm2"], 6) for p in props)
    check(len(props) == 3 and areas == [round(math.pi * 16, 6)] * 3, "openings: 3 bore ends of area pi*4^2", areas)
    centres = sorted(tuple(round(c) for c in p["centre"]) for p in props)
    check(centres == [(-60, 0, 0), (0, 60, 0), (60, 0, 0)], "openings: at the three port ends", centres)
    pid = {tuple(round(c) for c in p["centre"]): p["id"] for p in props}

    n_obj = len(s.doc.Objects)
    missing = pid[(-60, 0, 0)]
    r = s.run("CFD.EXTRACT_INTERNAL", walls=[clean], caps_accepted=[pid[(60, 0, 0)], pid[(0, 60, 0)]], name="Leaky",
              seed=[mm(0), mm(0), mm(0)], leak_max_gap=mm(20))
    check(not r.succeeded and len(s.doc.Objects) == n_obj, "leak: 2 of 3 openings accepted -> refused, no object added",
          r.message)
    check(missing in str(r.message) or "(-60" in str(r.message) or "-60" in str(r.message),
          "leak: the refusal names the unaccepted opening %s / its location" % missing, r.message)

    names = {pid[(60, 0, 0)]: "Inlet", pid[(0, 60, 0)]: "Outlet", pid[(-60, 0, 0)]: "Heater cap"}
    r = s.run("CFD.EXTRACT_INTERNAL", walls=[clean], caps_accepted=list(pid.values()), port_names=names, name="Fluid")
    check(landed(r), "caps: 3 openings accepted with port names, fluid extracted", r.message)
    fluid = r.created[0].identifier
    fshape = s.doc.getObject(fluid).Shape
    v_f = vf.plenum_volume(15.0, 4.0, [60.0, 60.0, 60.0, 40.0])
    check(len(fshape.Solids) == 1 and rel(fshape.Volume, v_f) < 1e-6 and len(fshape.Faces) == 9,
          "fluid: 1 solid, 9 faces, volume %.6f" % v_f, (len(fshape.Solids), len(fshape.Faces), fshape.Volume))
    ports = {p["id"]: p["fluid_face"] for p in (art(r, "internal_extraction") or {}).get("ports", [])}
    check(len(ports) == 3, "fluid: the extraction maps each port to its fluid cap face", ports)
    cav = ((art(r, "extracted_cavities") or {}).get("cavities") or [{}])[0].get("region")
    port_regions = {a.payload["display_name"]: a.payload for a in r.artifacts if a.kind == "semantic_region"}
    check(set(port_regions) == {"Inlet", "Outlet", "Heater cap"},
          "regions: the three port names became regions on their cap faces", sorted(port_regions))
    note("roles of the port-named regions straight after extraction: %s"
         % {k: v["role"] for k, v in port_regions.items()})

    heater = s.add("Heater", Part.makeBox(10, 20, 20, V(-70, -10, -10)))
    r = s.run("CFD.INTERFACE_REPORT", bodies=[fluid, "Heater"])
    pair = ((art(r, "interface_report") or {}).get("pairs") or [{}])[0]
    check(abs(pair.get("contact_area_mm2", 0) - math.pi * 16) < 1e-6 and pair.get("kind") == "non_conformal",
          "CHT: contact area pi*16 and non-conformal before the split", (pair.get("contact_area_mm2"), pair.get("kind")))
    vh0 = heater.Shape.Volume
    r = s.run("CFD.CHT_SPLIT", fluid=fluid, solid="Heater")
    cht = art(r, "cht_contact") or {}
    check(landed(r) and cht.get("conformal") and cht.get("paired") == 1 and abs(cht["contact_area_mm2"] - math.pi * 16) < 1e-6,
          "CHT: split -> conformal, 1 pair, contact pi*16", cht)
    check(rel(s.doc.getObject("Heater").Shape.Volume, 4000.0) < 1e-9 and rel(vh0, 4000.0) < 1e-9,
          "CHT: heater volume unchanged at 4000 mm^3", s.doc.getObject("Heater").Shape.Volume)
    fshape = s.doc.getObject(fluid).Shape
    check(rel(fshape.Volume, v_f) < 1e-6 and len(fshape.Faces) == 9, "CHT: fluid unchanged by the split")

    # regions: the three caps are already named (port_names); the wall is the other 6 fluid faces
    cap_faces = set(int(f.replace("Face", "")) for f in ports.values())
    wall_faces = [i for i in range(1, len(fshape.Faces) + 1) if i not in cap_faces]
    check(len(cap_faces) == 3 and len(wall_faces) == 6 and sum(1 for i in cap_faces
          if abs(fshape.Faces[i - 1].Area - math.pi * 16) < 1e-6) == 3,
          "regions: 3 cap faces of area pi*16 + 6 wall faces = all 9 named once", (sorted(cap_faces), wall_faces))
    r = s.run("SEM.SURFACE.CREATE", name="Manifold wall", role="wall", members=["%s.Face%d" % (fluid, i) for i in wall_faces])
    check(landed(r), "regions: Manifold wall named (6 faces)", r.message)
    r = s.run("SEM.RENAME.DISPLAY", region=cav, name="Air")
    check(landed(r) and cav, "regions: the extraction's own fluid volume region renamed Air", r.message)
    contact = {c["solid_face"] for c in cht["solid_faces"]}  # F-11-19: CHT Contact names it as a side of the interface
    hface = [i for i, f in enumerate(s.doc.getObject("Heater").Shape.Faces, 1) if "Face%d" % i not in contact]
    r = s.run("SEM.SURFACE.CREATE", name="Heater skin", role="wall", members=["Heater.Face%d" % i for i in hface])
    check(landed(r), "regions: heater skin named (the other %d faces)" % len(hface), r.message)
    r = s.run("SEM.VOLUME.CREATE", name="Heater solid", role="solid_volume", members=["Heater"])
    check(landed(r), "regions: heater solid volume named", r.message)
    # BUG-1863: extraction names the openings but never classifies them; SEM.SURFACE.CLASSIFY is the step
    for display, role in (("Inlet", "inlet"), ("Outlet", "outlet")):
        r = s.run("SEM.SURFACE.CLASSIFY", region=port_regions[display]["sem_id"], role=role)
        check(landed(r), "regions: %s classified as %s with SEM.SURFACE.CLASSIFY" % (display, role), r.message)
    r = s.run("SEM.SURFACE.CLASSIFY", region=cav, role="wall")
    check(not r.succeeded, "regions: a volume region is refused by SEM.SURFACE.CLASSIFY (names SEM.VOLUME.CLASSIFY)",
          r.message)
    s.exclude(["Manifold", clean], "Intermediates B")
    r, payload = s.validation(require_fluid_volume=True)
    block = [(b["id"], b.get("entity"), b.get("why", "")[:80]) for b in (payload or {}).get("blocking", [])]
    check(payload is not None and payload["publishable"], "validate: publishable", block[:5])
    out = out_root / "int_publish"
    r = s.run("PUB.PUBLISH_PACKAGE", output_dir=str(out), project_id="w4-n925-int")
    check(landed(r) and (out / "manifest.json").exists(), "publish: package written", r.message)
    man = read_package(out, "publish")
    if man:
        surfaces = man.get("semantics", {}).get("surfaces", []) if isinstance(man.get("semantics"), dict) else []
        roles = {x.get("display_name", x.get("name")): x.get("role") for x in surfaces}
        note("manifest surface roles: %s" % roles)
        check(roles.get("Inlet") == "inlet" and roles.get("Outlet") == "outlet",
              "publish: the regions NAMED Inlet / Outlet carry the roles inlet / outlet in the manifest", roles)
        reread = reread_step(out / "geometry.step", out)
        check(reread.get("ok") and reread["solids"] >= 1,
              "publish: independent OCCT process re-reads the STEP", reread)

    # --- stale: walls changed outside the facade (plenum R 15 -> 18)
    half = 60.0

    def cyl(radius, length, d):
        return Part.makeCylinder(radius, length, V(0, 0, 0), V(*d))
    r18 = Part.makeBox(2 * half, 2 * half, 2 * half, V(-half, -half, -half)).cut(
        [Part.makeSphere(18.0), cyl(4, 70, (1, 0, 0)), cyl(4, 70, (-1, 0, 0)), cyl(4, 70, (0, 1, 0)),
         cyl(4, 40, (0, 0, 1))])
    s.doc.getObject(clean).Shape = r18
    s.doc.recompute()
    r, payload = s.validation(require_fluid_volume=True)
    rows = [b for b in (payload or {}).get("blocking", []) if "STALE" in b["id"]]
    check(payload is not None and not payload["publishable"] and any(fluid in (b.get("why", "") + b.get("entity", ""))
                                                                      for b in rows),
          "stale: walls edited outside the facade -> not publishable, finding names %s" % fluid,
          [(b["id"], b.get("why", "")[:100]) for b in rows] or (payload and payload["publishable"]))
    for op in ("PUB.PUBLISH_PACKAGE", "PUB.GENERATE_EXACT", "PUB.GENERATE_MANIFEST"):
        folder = out_root / ("stale_" + op.replace(".", "_"))
        r = s.run(op, output_dir=str(folder))
        written = [p.name for p in folder.glob("*")] if folder.exists() else []
        check(not r.succeeded and not written and fluid in str(r.message),
              "stale: %s refused, names %s, wrote nothing" % (op, fluid), (r.message, written))
    # recovery: do what the finding says (BUG-1864, H-10): run CFD.EXTRACT_INTERNAL again on those walls; it replaces
    # the stale fluid itself, in one undoable step, keeping region names and roles where the faces are recognised.
    v18 = vf.plenum_volume(18.0, 4.0, [60.0, 60.0, 60.0, 40.0])
    advice = " ".join(b.get("why", "") for b in (payload or {}).get("blocking", []) if "STALE" in b["id"])
    check("CFD.EXTRACT_INTERNAL" in advice and "replaces" in advice.lower() and "delete" not in advice.lower(),
          "recover: the STALE_FLUID advice is 'run CFD.EXTRACT_INTERNAL again' (it replaces the fluid; no delete first)",
          advice[:300])
    undo0 = s.doc.UndoCount
    r = s.run("CFD.EXTRACT_INTERNAL", walls=[clean], caps_accepted=list(pid.values()), port_names=names, name="FluidR18")
    check(landed(r), "recover: ONE CFD.EXTRACT_INTERNAL call with the same port names replaces the stale fluid "
                     "(no delete, no renaming)", r.message)
    new_fluid = r.created[0].identifier if landed(r) and r.created else None
    check(new_fluid is not None and s.doc.getObject(fluid) is None and s.doc.UndoCount - undo0 == 1,
          "recover: the stale fluid %s is gone and the replacement is ONE undo step" % fluid,
          (s.doc.getObject(fluid), s.doc.UndoCount - undo0))
    ports2 = {p["id"]: int(p["fluid_face"].replace("Face", "")) for p in (art(r, "internal_extraction") or {}).get("ports", [])}
    if new_fluid:
        v_new = s.doc.getObject(new_fluid).Shape.Volume
        check(rel(v_new, v18) < 1e-6, "recover: the new fluid matches the R=18 closed form %.6f" % v18, v_new)
    fnew = s.doc.getObject(new_fluid).Shape if new_fluid else None
    rep = art(r, "stale_replacement") or {}
    kept = {x["display_name"]: x["role"] for x in rep.get("regions_kept", [])}
    check(kept.get("Inlet") == "inlet" and kept.get("Outlet") == "outlet",
          "recover: Inlet / Outlet keep their roles through the replacement (no re-classify needed)", kept)
    cap_ids = sorted(ports2.values())
    if fnew is not None:
        wall_ids = [i for i in range(1, len(fnew.Faces) + 1) if i not in cap_ids]
        named = {str(x) for reg in s.regions.regions.values() if reg.display_name == "Manifold wall"
                 for x in s.regions.memberships[(reg.sem_id, s.graph.head)].members}
        note("R18: faces not carried (listed by the replacement): %d" % len(rep.get("members_not_carried", [])))
        open_faces = ["%s.Face%d" % (new_fluid, i) for i in wall_ids
                      if not any(m.endswith("%s.Face%d" % (new_fluid, i)) for m in named)]
        if open_faces:
            r = s.run("SEM.SURFACE.CREATE", name="R18 wall", role="wall", members=open_faces)
            note("R18 wall over the %d faces the replacement could not carry: %s %s" % (
                len(open_faces), r.status, str(r.message)[:120]))
        # F-11-19: the interface lost its side on the replaced fluid; CHT Contact again pairs the contact faces
        r = s.run("CFD.CHT_SPLIT", fluid=new_fluid, solid="Heater")
        check(landed(r) and sum(1 for x in s.regions.regions.values() if x.pair is not None) == 1,
              "recover: CHT Contact again replaces the interface that lost its side", r.message)
    r, payload = s.validation(require_fluid_volume=True)
    rows = [(b["id"], b.get("entity"), b.get("why", "")[:90]) for b in (payload or {}).get("blocking", [])]
    note("after naming the faces the replacement could not carry: publishable=%s blocking=%s" % (
        payload and payload["publishable"], rows[:8]))
    check(payload is not None and payload["publishable"],
          "recover: a user can reach a publishable state again using only the finding's next actions", rows[:5])


def journey_cap_all(out_root):
    print("\nC. CAP_ALL_OPENINGS route: can its unclassified end faces become inlet/outlet?")
    s = Session("capall")
    try:
        s.add("Manifold", manifold_shape())
        r = s.run("CFD.CAP_ALL_OPENINGS", walls=["Manifold"])
        check(landed(r), "cap-all: fluid extracted with every opening capped", r.message)
        fluid = r.created[0].identifier
        regs = {a.payload["display_name"]: a.payload for a in r.artifacts if a.kind == "semantic_region"}
        check(len(regs) == 3 and all(v["role"] == "unclassified" for v in regs.values()),
              "cap-all: the 3 end faces are named regions with role unclassified (as the warning says)",
              {k: v["role"] for k, v in regs.items()})
        shape = s.doc.getObject(fluid).Shape
        cap = next(int(v["members"][0].split("Face")[-1]) for v in regs.values())
        auto = next(v["sem_id"] for v in regs.values() if int(v["members"][0].split("Face")[-1]) == cap)
        r = s.run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=["%s.Face%d" % (fluid, cap)])
        warned = " ".join(r.warnings)
        check(landed(r) and "SEM.SURFACE.CLASSIFY" in warned,
              "cap-all: naming an already-named cap face Inlet warns that two published patches now claim it and "
              "names SEM.SURFACE.CLASSIFY (the way)", warned[:200])
        _, payload = s.validation()
        ids = [b["id"] for b in (payload or {}).get("blocking", [])]
        note("blocking after SEM.SURFACE.CREATE over a claimed cap face: %s" % ids[:4])
        # BUG-1865: the way is to classify the auto end-face region, then merge it into the new Inlet
        r1 = s.run("SEM.SURFACE.CLASSIFY", region=auto, role="inlet")
        check(landed(r1), "cap-all: the auto end-face region can be classified inlet (SEM.SURFACE.CLASSIFY)", r1.message)
        new_inlet = next((a.payload["sem_id"] for a in r.artifacts if a.kind == "semantic_region"), None)
        r2 = s.run("SEM.SURFACE.MERGE", into=new_inlet, regions=[auto]) if new_inlet else None
        check(r2 is not None and landed(r2),
              "cap-all: after reclassifying, the auto end-face region can be merged into the new Inlet region",
              r2 and r2.message)
        _, payload = s.validation()
        ids = [b["id"] for b in (payload or {}).get("blocking", [])]
        check("PARTITION.OVERLAP" not in ids, "cap-all: after classify + merge no cap face is claimed twice", ids[:4])
    finally:
        s.close()


def main():
    out_root = Path(os.environ.get("W4N925_OUT_DIR") or tempfile.mkdtemp(prefix="w4_n925_"))
    out_root.mkdir(parents=True, exist_ok=True)
    print("[w4_n925] output folder %s" % out_root, flush=True)
    for journey in (journey_external, journey_internal, journey_cap_all):
        try:
            journey(out_root)
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(False, "%s completed without exception" % journey.__name__, "%s: %s" % (type(exc).__name__, exc))
    print("\nN9-25 CFD JOURNEY: %d failed" % len(_failures))
    for f in _failures:
        print("  FAILED: %s" % f)
    if _failures:
        raise SystemExit(1)
    print("ALL PASS")


main()
