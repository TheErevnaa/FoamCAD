# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 N9-26 shared helpers for the exchange journey (headless check and GUI check).

Fixtures, the two independent readers (run in separate processes), the oracle numbers (closed form, never read from
the exporter) and a journey recorder that writes one JSON row per step into the evidence folder.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import FoamApp

HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get("FOAMCAD_W4_N926_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_n926_lib")))

# ---------------------------------------------------------------------------------------- oracle (closed form)
PLATE_V = 100 * 50 * 5.0
PLATE_A = 2 * (100 * 50 + 100 * 5 + 50 * 5.0)
BOLT_V = math.pi * 9 * 20
BOLT_A = 2 * math.pi * 3 * 20 + 2 * math.pi * 9
TOTAL_V = PLATE_V + 3 * BOLT_V
TOTAL_A = PLATE_A + 3 * BOLT_A
BOLT_COMS = [(20.0, 10.0, 15.0), (60.0, 10.0, 15.0), (80.0, 30.0, 15.0)]
PLATE_COM = (50.0, 25.0, 2.5)
RING_AREA = 4360.0 - 29.0 * math.pi
ISLAND_AREA = 100.0
UNIT_NAME = {"MM": "mm", "CM": "cm", "M": "m", "INCH": "inch", "FT": "foot"}


def close(a, b, rel=1e-5, ab=1e-6):
    return abs(a - b) <= max(ab, rel * abs(b))


# ---------------------------------------------------------------------------------------- recorder
class Journey:
    """Prints [PASS]/[FAIL] lines (the runners count them) and keeps rows for the evidence JSON."""

    def __init__(self, name):
        self.name = name
        self.rows = []
        self.failed = []
        OUT.mkdir(parents=True, exist_ok=True)

    def check(self, step, route, label, ok, detail="", oracle=""):
        ok = bool(ok)
        self.rows.append({"step": step, "route": route, "oracle": oracle or label, "result": "pass" if ok else "fail",
                          "label": label, "detail": str(detail)[:600]})
        print("[%s] %s | %s%s" % ("PASS" if ok else "FAIL", step, label, (" -- %s" % detail) if detail else ""), flush=True)
        if not ok:
            self.failed.append("%s: %s" % (step, label))
        return ok

    def info(self, step, text):
        self.rows.append({"step": step, "result": "info", "label": text})
        print("[INFO] %s | %s" % (step, text), flush=True)

    def save(self):
        path = OUT / ("journey-%s.json" % self.name)
        path.write_text(json.dumps({"journey": self.name, "failed": self.failed, "rows": self.rows}, indent=1),
                        encoding="utf-8")
        print("[INFO] evidence rows: %s (%d rows, %d failed)" % (path, len(self.rows), len(self.failed)), flush=True)


# ---------------------------------------------------------------------------------------- independent readers
def _python():
    home = os.environ.get("PYTHONHOME")
    for cand in (Path(home) / "python.exe" if home else None, shutil.which("python")):
        if cand and Path(cand).exists():
            return str(cand)
    raise RuntimeError("no stdlib python found for the independent reader")


def read_text(kind, path):
    """Stdlib-only reader in its own process (python -I): no FoamCAD, no OCCT, no foamcad."""
    proc = subprocess.run([_python(), "-I", str(HERE / "w4_n926_reader.py"), kind, str(path)],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        return {"readable": False, "error": proc.stderr[-400:]}
    return json.loads(proc.stdout.strip().splitlines()[-1])


def read_occt(path, tag="read"):
    """Part.read + Import.insert in a separate FoamCADCmd process."""
    exe = os.environ.get("FOAMCAD_CMD_EXE") or str(Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe")
    out = OUT / ("occt-%s-%s.json" % (tag, uuid4().hex[:6]))
    env = dict(os.environ, FOAMCAD_W4_READ=str(path), FOAMCAD_W4_OUT=str(out))
    # FoamCADCmd runs a .py as a module named after the file; the script does its work at import time.
    proc = subprocess.run([exe, str(HERE / "w4_n926_occt_reader.py")], capture_output=True, text=True, env=env, timeout=300)
    if not out.exists():
        # said here: a caller that only compares volumes showed an empty list, as if the STEP file were empty
        print("[INFO] the reader process gave no answer for %s: exit 0x%X\nstderr: %s\nstdout: %s" % (
            path, proc.returncode & 0xFFFFFFFF, proc.stderr[-1500:], proc.stdout[-1500:]), flush=True)
        return {"process_error": (proc.stderr or proc.stdout)[-500:], "returncode": proc.returncode}
    return json.loads(out.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------------------- fixtures
def facade_for(doc):
    from foamcad.agent.discovery import register_families
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Facade
    from foamcad.revision import OperationJournal, RevisionGraph
    from foamcad.semantic import RegionTable

    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_families(facade)
    return facade


def execute(facade, op, mode=None, **params):
    from foamcad.facade import Actor, Command, ExecutionMode, Source

    return facade.execute(Command(op, Actor.USER, Source.API, facade.head, uuid4().hex, params,
                                  **({"mode": mode} if mode is not None else {})))


def build_machine(doc, material=False):
    """Fixture 1 (ORACLE.md): Machine{Plate, Fastener{Bolt}, 2 links to Fastener}."""
    import Part
    from foamcad.prep.handlers import set_file_colours, set_file_face_names

    V, P, R = FoamApp.Vector, FoamApp.Placement, FoamApp.Rotation
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = Part.makeBox(100, 50, 5)
    bolt = doc.addObject("Part::Feature", "Bolt")
    bolt.Shape = Part.makeCylinder(3, 20)
    machine = doc.addObject("App::Part", "Machine")
    fastener = doc.addObject("App::Part", "Fastener")
    fastener.Placement = P(V(20, 10, 5), R(V(0, 0, 1), 30))
    machine.addObject(plate)
    machine.addObject(fastener)
    fastener.addObject(bolt)
    for i, (x, y, deg) in enumerate(((60, 10, 90), (80, 30, 180)), 2):
        link = doc.addObject("App::Link", "Fastener%d" % i)
        link.LinkedObject = fastener
        link.Placement = P(V(x, y, 5), R(V(0, 0, 1), deg))
        machine.addObject(link)
    set_file_colours(plate, [(1.0, 0.0, 0.0, 1.0)] * len(plate.Shape.Faces))
    set_file_colours(bolt, [(0.0, 0.0, 1.0, 1.0)] + [(0.0, 1.0, 0.0, 1.0)] * (len(bolt.Shape.Faces) - 1))
    set_file_face_names(bolt, ["shank"] + [""] * (len(bolt.Shape.Faces) - 1))
    if material:
        plate.addProperty("App::PropertyString", "Material", "Data")
        plate.Material = "Steel"
    doc.recompute()
    return machine


def sketch_plate(doc, name="PlateSketch"):
    """Fixture 2: 100x60 plate, hole, slot with two semicircles, pocket with island (mm)."""
    import Part
    import Sketcher

    V = FoamApp.Vector
    sk = doc.addObject("Sketcher::SketchObject", name)

    def rect(x0, y0, x1, y1):
        pts = [V(x0, y0, 0), V(x1, y0, 0), V(x1, y1, 0), V(x0, y1, 0)]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            sk.addGeometry(Part.LineSegment(a, b), False)

    rect(0, 0, 100, 60)
    sk.addGeometry(Part.Circle(V(20, 30, 0), V(0, 0, 1), 5), False)
    sk.addGeometry(Part.LineSegment(V(10, 8, 0), V(20, 8, 0)), False)
    sk.addGeometry(Part.LineSegment(V(10, 12, 0), V(20, 12, 0)), False)
    sk.addGeometry(Part.ArcOfCircle(Part.Circle(V(10, 10, 0), V(0, 0, 1), 2), math.pi / 2, 3 * math.pi / 2), False)
    sk.addGeometry(Part.ArcOfCircle(Part.Circle(V(20, 10, 0), V(0, 0, 1), 2), -math.pi / 2, math.pi / 2), False)
    rect(55, 10, 95, 50)
    rect(70, 25, 80, 35)
    doc.recompute()
    return sk


def sketch_curves(doc, name="CurveSketch"):
    """An ellipse (a=20, b=10) and a B-spline: ELLIPSE/SPLINE with R2000, sampled POLYLINE with R12."""
    import Part

    V = FoamApp.Vector
    sk = doc.addObject("Sketcher::SketchObject", name)
    sk.addGeometry(Part.Ellipse(V(0, 0, 0), 20, 10), False)
    sk.addGeometry(Part.BSplineCurve([V(40, 0, 0), V(50, 15, 0), V(60, -15, 0), V(70, 0, 0)], None, None, False, 3,
                                     None, False), False)
    doc.recompute()
    return sk


def expected_plate_dxf(unit_mm):
    """Fixture 2 expected DXF content after writing in a unit of ``unit_mm`` millimetres per unit."""
    return {"entities": {"LINE": 14, "CIRCLE": 1, "ARC": 2}, "total": 17,
            "extents": [0.0, 0.0, 100.0 / unit_mm, 60.0 / unit_mm]}


def plate_dxf_text(version="AC1027", insunits=4):
    """Fixture 3: 100x60 plate with an r=10 hole in the requested DXF version header (ASCII)."""
    sys.path.insert(0, str(HERE))
    import dxf_corpus as C

    return C.dxf([C.rect("0", 0, 0, 100, 60), C.circle("0", 50, 30, 10)], insunits=insunits, version=version)


def bolt_world_coms(doc):
    """World centres of mass of the three bolt occurrences in an imported Machine, composed from the document's own
    placements (Fastener and its two links; Machine is at the origin): placement * the bolt's local centre."""
    bolt = next((o for o in doc.Objects if o.Label == "Bolt" and o.TypeId.startswith("Part::")), None)
    if bolt is None:
        return []
    local = bolt.Shape.CenterOfMass
    carriers = [o for o in doc.Objects if o.Label == "Fastener" and o.TypeId == "App::Part"]
    carriers += [o for o in doc.Objects if o.TypeId == "App::Link"]
    return [tuple(round(c, 3) for c in o.Placement.multVec(local)) for o in carriers]


# ---------------------------------------------------------------------------------------- STEP judge
def judge_step(j, step, route, path, unit_key="MM", expect_loss_material=False):
    """Judge an exported Machine STEP with both independent readers. GEOMETRY and METADATA are separate lines."""
    path = str(path)
    text = read_text("step", path)
    occt = read_occt(path, tag=step.replace(" ", "_")[:30])
    j.check(step, route, "GEOMETRY text reader parses the file as Part 21", text.get("readable"), str(text.get("error", "")))
    j.check(step, route, "GEOMETRY OCCT reader (separate process) reads solids", "solids" in occt and len(occt.get("solids", [])) > 0,
            str({k: occt.get(k) for k in ("part_read_error", "process_error")}))
    solids = occt.get("solids", [])
    vols = sorted(s["volume"] for s in solids)
    want = sorted([PLATE_V] + [BOLT_V] * 3)
    j.check(step, route, "GEOMETRY 4 solids with volumes plate %.1f and 3 x bolt %.4f (OCCT, mm3)" % (PLATE_V, BOLT_V),
            len(vols) == 4 and all(close(a, b, 1e-5) for a, b in zip(vols, want)), "got %s" % [round(v, 4) for v in vols])
    j.check(step, route, "GEOMETRY total area %.3f within 1e-4" % TOTAL_A,
            close(occt.get("total_area", 0.0), TOTAL_A, 1e-4), "got %s" % occt.get("total_area"))
    j.check(step, route, "GEOMETRY all solids valid", bool(solids) and all(s["valid"] for s in solids) and occt.get("valid"))
    coms = sorted(tuple(round(c, 3) for c in s["com"]) for s in solids)
    want_coms = sorted([tuple(PLATE_COM)] + [tuple(c) for c in BOLT_COMS])
    j.check(step, route, "GEOMETRY placements: world centres of mass %s" % want_coms,
            len(coms) == 4 and all(all(abs(a - b) < 1e-3 for a, b in zip(c1, c2)) for c1, c2 in zip(coms, want_coms)),
            "got %s" % coms)
    ext = [tuple(s["sorted_extents_mm"]) for s in text.get("solids", [])]
    j.check(step, route, "GEOMETRY text reader: local vertex extents of a plate (5,50,100) and a bolt (0,0,20)",
            any(all(abs(a - b) < 1e-3 for a, b in zip(e, (5, 50, 100))) for e in ext)
            and any(all(abs(a - b) < 1e-3 for a, b in zip(e, (0, 0, 20))) for e in ext), "got %s" % ext)
    # METADATA
    j.check(step, route, "METADATA length unit declared as %s" % UNIT_NAME[unit_key],
            str(text.get("unit", "")).lower() == UNIT_NAME[unit_key].lower(), "got %s" % text.get("unit"))
    names = set(text.get("products", []))
    j.check(step, route, "METADATA product names include Machine, Plate, Fastener, Bolt",
            {"Machine", "Plate", "Fastener", "Bolt"} <= names, "got %s" % sorted(names))
    j.info(step, "assembly usages in file: %s (oracle: 5 expected, >= 4 asserted)" % text.get("assembly_usages"))
    j.check(step, route, "METADATA assembly usages >= 4 (3 fastener occurrences + plate)", (text.get("assembly_usages") or 0) >= 4,
            "got %s" % text.get("assembly_usages"))
    cols = {tuple(round(v, 2) for v in c) for c in text.get("colours", [])}
    j.check(step, route, "METADATA colours red, blue, green present", {(1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)} <= cols,
            "got %s" % sorted(cols))
    j.check(step, route, "METADATA face name 'shank' present", text.get("has_text", {}).get("shank"))
    xde_parts = set(occt.get("xde_parts", []))
    j.check(step, route, "METADATA OCCT XDE reader: assemblies Machine and Fastener, shapes Plate and Bolt",
            {"Machine", "Fastener"} <= xde_parts and {"Plate", "Bolt"} <= set(occt.get("xde_shapes", [])),
            "parts=%s shapes=%s links=%s err=%s" % (sorted(xde_parts), occt.get("xde_shapes"), occt.get("xde_links"), occt.get("xde_error")))
    if expect_loss_material:
        # BUG-1881 (H-11): the property used to be a declared loss; it is now written as a property set. The
        # old assertion (Steel absent from the file) was wrong once the property is carried.
        j.check(step, route, "CARRIED the plate's custom property Material=Steel is in the file's property sets",
                (text.get("user_properties", {}).get("Plate") or {}).get("Material") == "Steel",
                str(text.get("user_properties")))
    return text, occt
