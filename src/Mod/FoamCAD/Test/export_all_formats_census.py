# SPDX-License-Identifier: LGPL-2.1-or-later
"""Every file FoamCAD writes, for the PLAN-018 brand census (lane A5, output mode).

Builds a small fixture (box, cylinder, Part boolean, sketch, BIM wall when BIM loads), saves it
as .FCStd, then exports it through every writer reachable headless: the stock FoamCAD writers
and FoamCAD's own facade operations. Each format gets a status line. Writes to the folder in the
environment variable EXPORT_OUT_DIR (default: a fresh temp folder) and a
``status.json`` there. It searches nothing: the brand search is a separate step.

Needs the GUI, not run here: TechDraw PDF/SVG/DXF page export, DRAWING.EXPORT.SVG's TechDraw
route, screenshots, PDF printing.

Run:  FoamCADCmd.exe Test/export_all_formats_census.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402

OUT = os.environ.get("EXPORT_OUT_DIR") or tempfile.mkdtemp(prefix="foamcad-export-all-")
os.makedirs(OUT, exist_ok=True)
STATUS: dict = {}


def p(name):
    return os.path.join(OUT, name)


def step(label, fn, *paths):
    """Run one writer; record written / failed with the reason."""
    for old in paths:
        if os.path.exists(old):
            os.remove(old)
    try:
        fn()
        written = [x for x in paths if os.path.exists(x) and os.path.getsize(x) > 0]
        ok = len(written) == len(paths)
        STATUS[label] = {"status": "written" if ok else "no-file", "files": [os.path.basename(x) for x in written]}
    except Exception as exc:  # noqa: BLE001
        STATUS[label] = {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"[:300]}
        traceback.print_exc()
    print(f"  [{STATUS[label]['status'].upper():8}] {label} {STATUS[label].get('reason', '')}")


def not_run(label, reason):
    STATUS[label] = {"status": "not-run", "reason": reason}
    print(f"  [NOT RUN ] {label} -- {reason}")


print("=" * 72)
print("export_all_formats_census: output ->", OUT)
print("runtime:", FoamApp.ConfigGet("ExeName"), ".".join(FoamApp.Version()[0:3]))
print("=" * 72)

# ---------------------------------------------------------------- fixture
doc = FoamApp.newDocument("BrandCensus")
box = doc.addObject("Part::Box", "Box")
box.Length, box.Width, box.Height = 40, 30, 20
cyl = doc.addObject("Part::Cylinder", "Cylinder")
cyl.Radius, cyl.Height = 8, 40
cyl.Placement.Base = FoamApp.Vector(20, 15, -5)
cut = doc.addObject("Part::Cut", "Cut")
cut.Base, cut.Tool = box, cyl
sk = doc.addObject("Sketcher::SketchObject", "Sketch")
V = FoamApp.Vector
for a, b in (((0, 0), (30, 0)), ((30, 0), (30, 20)), ((30, 20), (0, 20)), ((0, 20), (0, 0))):
    sk.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)))
sk.addGeometry(Part.Circle(V(15, 10, 0), V(0, 0, 1), 4))
sk.Placement.Base = V(100, 0, 0)
solids = [box, cyl, cut]
wall = None
try:
    import Arch  # noqa: E402
    import Draft  # noqa: E402
    line = Draft.makeLine(V(0, 60, 0), V(3000, 60, 0))
    wall = Arch.makeWall(line, width=200, height=2500)
    doc.recompute()
    print("  BIM wall built:", wall.Name, wall.Shape.Volume)
except Exception as exc:  # noqa: BLE001
    print("  BIM wall not built:", type(exc).__name__, exc)
    wall = None
doc.recompute()
print("fixture objects:", [o.Name for o in doc.Objects])

# ---------------------------------------------------------------- FCStd
step("FCStd (doc.saveAs)", lambda: doc.saveAs(p("fixture.FCStd")), p("fixture.FCStd"))
step("FCStd 2nd save (makes a backup)", lambda: doc.save(), p("fixture.FCStd"))

# ---------------------------------------------------------------- stock Part / Import writers
import Import  # noqa: E402

shape_objs = solids + ([wall] if wall is not None else [])
step("STEP (Import.export)", lambda: Import.export(shape_objs, p("stock.step")), p("stock.step"))
step("IGES (Import.export)", lambda: Import.export(shape_objs, p("stock.iges")), p("stock.iges"))
step("BREP (Part.export)", lambda: Part.export([cut], p("stock.brep")), p("stock.brep"))
step("STEP (Part.export)", lambda: Part.export([cut], p("part.step")), p("part.step"))
step("IGES (Part.export)", lambda: Part.export([cut], p("part.iges")), p("part.iges"))
step("glTF .gltf (Import.export)", lambda: Import.export(solids, p("stock.gltf")), p("stock.gltf"))
step("GLB (Import.export)", lambda: Import.export(solids, p("stock.glb")), p("stock.glb"))

# ---------------------------------------------------------------- Mesh writers
mesh_ok = False
try:
    import Mesh  # noqa: E402
    import MeshPart  # noqa: E402
    mesh_ok = True
except Exception as exc:  # noqa: BLE001
    not_run("Mesh writers (STL/OBJ/PLY/OFF/AMF/3MF/...)", f"Mesh/MeshPart import failed: {exc}")
if mesh_ok:
    mesh = MeshPart.meshFromShape(Shape=cut.Shape, LinearDeflection=0.1, AngularDeflection=0.5)
    mobj = doc.addObject("Mesh::Feature", "MeshCut")
    mobj.Mesh = mesh
    for label, name in (
        ("STL (Mesh.export)", "mesh.stl"), ("OBJ (Mesh.export)", "mesh.obj"), ("PLY (Mesh.export)", "mesh.ply"),
        ("OFF (Mesh.export)", "mesh.off"), ("AMF (Mesh.export)", "mesh.amf"), ("3MF (Mesh.export)", "mesh.3mf"),
        ("VRML (Mesh.export)", "mesh.wrl"), ("X3D (Mesh.export)", "mesh.x3d"), ("Inventor (Mesh.export)", "mesh.iv"),
        ("SMF (Mesh.export)", "mesh.smf"), ("NAS (Mesh.export)", "mesh.nas"), ("AST (Mesh.export)", "mesh.ast"),
    ):
        step(label, (lambda n=name: Mesh.export([mobj], p(n))), p(name))
    step("STL (Part shape via Mesh.export)", lambda: Mesh.export([cut], p("shape.stl")), p("shape.stl"))
    for ext in ("stl", "obj", "amf", "3mf", "ply", "off"):
        step("%s (Mesh.Mesh.write)" % ext.upper(), (lambda e=ext: mesh.write(p("meshwrite." + e))), p("meshwrite." + ext))
doc.recompute()

# ---------------------------------------------------------------- Draft: DXF, SVG
try:
    import importDXF  # noqa: E402
    step("DXF (importDXF.export)", lambda: importDXF.export([sk, cut], p("draft.dxf")), p("draft.dxf"))
except Exception as exc:  # noqa: BLE001
    not_run("DXF (importDXF.export)", f"import failed: {exc}")
try:
    import importSVG  # noqa: E402
    step("SVG (importSVG.export)", lambda: importSVG.export([sk, cut], p("draft.svg")), p("draft.svg"))
except Exception as exc:  # noqa: BLE001
    not_run("SVG (importSVG.export)", f"import failed: {exc}")

# ---------------------------------------------------------------- BIM IFC
if wall is not None:
    try:
        from importers import importIFC  # noqa: E402
        step("IFC (importIFC.export, BIM)", lambda: importIFC.export([wall], p("bim.ifc")), p("bim.ifc"))
    except Exception as exc:  # noqa: BLE001
        not_run("IFC (importIFC.export, BIM)", f"import failed: {exc}")
else:
    not_run("IFC (importIFC.export, BIM)", "BIM wall could not be built headless")

# ---------------------------------------------------------------- FoamCAD facade
try:
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.cad import register_all as register_cad  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402
    from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
    from foamcad.naming import register_all as register_naming  # noqa: E402
    from foamcad.publish import register_all as register_publish  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    _n = [0]

    def make_run(d):
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=d)
        register_naming(facade)
        register_cad(facade)
        register_publish(facade)

        def run(cid, **params):
            _n[0] += 1
            return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                          expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
                                          idempotency_key=f"a5-{_n[0]}", params=params))
        return run

    run = make_run(doc)

    def need(r):
        if not r.succeeded:
            raise RuntimeError(f"{r.status.value}: {r.message}"[:250])
        return r

    def facade_step(label, cid, name, **params):
        path = p(name)
        for f in (path, path + ".json"):
            if os.path.exists(f):
                os.remove(f)
        step(label, lambda: need(run(cid, path=path, **params)), path)
        if os.path.exists(path + ".json") and STATUS[label]["status"] == "written":
            STATUS[label]["files"].append(name + ".json")

    for cid, name in (("DOC.EXPORT.STEP", "fc_export.step"), ("DOC.EXPORT.IGES", "fc_export.iges"),
                      ("DOC.EXPORT.BREP", "fc_export.brep"), ("DOC.EXPORT.STL", "fc_export.stl"),
                      ("DOC.EXPORT.OBJ", "fc_export.obj"), ("DOC.EXPORT.3MF", "fc_export.3mf"),
                      ("DOC.EXPORT.PLY", "fc_export.ply"), ("DOC.EXPORT.GLTF", "fc_export.glb"),
                      ("DOC.EXPORT.GLTF", "fc_export.gltf")):
        facade_step("facade %s -> %s" % (cid, name), cid, name)
    facade_step("facade DOC.EXPORT.STEP unit=M", "DOC.EXPORT.STEP", "fc_export_m.step", unit="M")
    facade_step("facade DOC.EXPORT.STL binary", "DOC.EXPORT.STL", "fc_export_bin.stl", binary=True)
    facade_step("facade PUB.IFC_EXPORT", "PUB.IFC_EXPORT", "fc_export.ifc", deviation_mm=Quantity(1.0, "mm"))

    step("facade SKETCH.EXPORT.DXF R12", lambda: need(run("SKETCH.EXPORT.DXF", sketch=sk.Name,
                                                         file=p("fc_sketch.dxf"), overwrite=True)), p("fc_sketch.dxf"))
    step("facade SKETCH.EXPORT.DXF R2000", lambda: need(run("SKETCH.EXPORT.DXF", sketch=sk.Name,
                                                           file=p("fc_sketch2000.dxf"), overwrite=True,
                                                           version="R2000")), p("fc_sketch2000.dxf"))

    # governed package: name the boundary, publish (geometry.step/.stl, manifest.json, package.json)
    pkg_dir = p("package")
    os.makedirs(pkg_dir, exist_ok=True)
    pkdoc = FoamApp.newDocument("BrandPkg")
    duct = pkdoc.addObject("Part::Feature", "Duct")
    duct.Shape = Part.makeBox(100, 60, 40)
    pkdoc.recompute()
    prun = make_run(pkdoc)

    def package():
        faces = ["Duct.Face%d" % i for i in range(1, len(duct.Shape.Faces) + 1)]
        need(prun("SEM.SURFACE.CREATE", name="Housing wall", role="wall", members=faces))
        need(prun("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Duct"]))
        need(prun("PUB.PUBLISH_PACKAGE", output_dir=pkg_dir))
    label = "facade PUB.PUBLISH_PACKAGE"
    step(label, package, os.path.join(pkg_dir, "manifest.json"), os.path.join(pkg_dir, "geometry.step"))
    STATUS[label]["package_files"] = sorted(os.listdir(pkg_dir))

    def cfd():
        need(prun("PUB.CFD_GEOMETRY", output_dir=p("cfd_geometry")))
    step("facade PUB.CFD_GEOMETRY", cfd)
except Exception as exc:  # noqa: BLE001
    traceback.print_exc()
    not_run("facade operations", f"setup failed: {type(exc).__name__}: {exc}")

# ---------------------------------------------------------------- needs the GUI
for label in ("TechDraw page PDF", "TechDraw page SVG", "TechDraw page DXF",
              "DRAWING.EXPORT.SVG (TechDraw route)", "DRAWING.EXPORT.DXF (needs a sheet built in the GUI)",
              "Screenshot / saveImage (View3DInventor)", "PDF print (QPrinter)"):
    not_run(label, "needs GUI")

with open(p("status.json"), "w", encoding="utf-8") as fh:
    json.dump(STATUS, fh, indent=1)
counts = {}
for v in STATUS.values():
    counts[v["status"]] = counts.get(v["status"], 0) + 1
print("\nSUMMARY", counts)
print("files in", OUT, ":", len(os.listdir(OUT)))
