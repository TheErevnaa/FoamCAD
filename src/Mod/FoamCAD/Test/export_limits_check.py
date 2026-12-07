# SPDX-License-Identifier: LGPL-2.1-or-later
"""The export limits ISSUE-26 left open, closed (round 2).

Drives the facade, headless:

  1. IGES carries every body's name and the group tree: a document with a
     box at the origin, a placed box, a placed Part::Cylinder, a two-solid
     compound body and an App::Part group "Wing" holding "Rib" is exported
     with DOC.EXPORT.IGES; the receipt has no ``names_not_carried``, every
     label is a 406 name in the file, and DOC.IMPORT.IGES (structure kept)
     reads the same labels back, "Rib" inside "Wing".
  2. STL cancel acts inside one body: a single many-faced body is exported
     with a progress indicator that cancels after the first chunk; the
     export is refused, no file is left, and far fewer faces were read than
     the body has. Uncancelled, the chunked mesh is triangle for triangle the
     whole-body mesh (no free edge), and is timed against it.
  3. glTF imports: the .glb written by DOC.EXPORT.GLTF is read back with
     DOC.IMPORT.GLTF as tessellated bodies of the same area and extent (so
     in millimetres), named after the file's nodes; .gltf too, and an empty
     file is refused.

Run:  python Distribution/run_checks.py --filter export_limits
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.publish import handlers as publish  # noqa: E402
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def session(name: str):
    doc = FoamApp.newDocument(name)
    graph = RevisionGraph(root_actor="user")
    f = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    for register in (register_cad, register_prep, register_publish):
        register(f)

    def run(command_id, **params):
        _n[0] += 1
        return f.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                mode=ExecutionMode.EXECUTE,
                idempotency_key=f"exportlimits-{_n[0]}",
                params=params,
            )
        )

    return doc, run


def add(doc, name, label, shape=None, kind="Part::Feature"):
    obj = doc.addObject(kind, name)
    if shape is not None:
        obj.Shape = shape
    obj.Label = label
    return obj


def iges_names(path) -> set:
    """Every 406 name in the P section (data in columns 1-64)."""
    import re  # noqa: PLC0415

    with open(path, encoding="latin-1") as handle:
        text = "".join(line[:64] for line in handle if line[72:73] == "P")
    return {text[m.end():m.end() + int(m.group(1))]
            for m in re.finditer(r"(?:^|(?<=[\s;,]))406,1,(\d+)H", text)}


def iges_section(out: str) -> None:
    print("\n[1] IGES carries body names and groups")
    doc, run = session("exportlimitsiges")
    add(doc, "A", "Boxy", Part.makeBox(10, 10, 10))
    placed = add(doc, "P", "Placed", Part.makeBox(5, 5, 5))
    placed.Placement = FoamApp.Placement(V(0, 40, 0), FoamApp.Rotation(V(0, 0, 1), 30))
    cyl = add(doc, "C", "Cyl", kind="Part::Cylinder")
    cyl.Placement.Base = V(30, 0, 0)
    add(doc, "K", "Compo", Part.makeCompound([Part.makeBox(5, 5, 5, V(0, 80, 0)),
                                             Part.makeBox(5, 5, 5, V(10, 80, 0))]))
    wing = doc.addObject("App::Part", "Wing")
    wing.Label = "Wing"
    wing.Placement.Base = V(0, 0, 50)
    rib = add(doc, "R", "Rib", Part.makeBox(3, 3, 3))
    wing.addObject(rib)
    doc.recompute()
    labels = {"Boxy", "Placed", "Cyl", "Compo", "Wing", "Rib"}

    path = os.path.join(out, "bodies.igs")
    r = run("DOC.EXPORT.IGES", path=path)
    check("iges: exports", r.succeeded, r.message[:300])
    receipt = json.loads(Path(path + ".json").read_text("utf-8")) if r.succeeded else {}
    check("iges: no names_not_carried in the receipt", "names_not_carried" not in receipt,
          str(receipt.get("names_not_carried")))
    check("iges: no names warning", not any("did not carry" in w for w in getattr(r, "warnings", [])),
          str(getattr(r, "warnings", [])))
    found = iges_names(path) if r.succeeded else set()
    check("iges: every label is a 406 name in the file", labels <= found,
          f"missing {sorted(labels - found)}; found {sorted(found)}")

    back, run2 = session("exportlimitsigesback")
    r = run2("DOC.IMPORT.IGES", path=path, structure=True, sew=False)
    check("iges: reads back (DOC.IMPORT.IGES, structure kept)", r.succeeded, r.message[:300])
    read = {o.Label: o for o in back.Objects}
    check("iges: the labels read back", labels <= set(read),
          f"missing {sorted(labels - set(read))}; read {sorted(read)}")
    rib_back, wing_back = read.get("Rib"), read.get("Wing")
    check("iges: Rib reads back inside Wing",
          rib_back is not None and wing_back is not None
          and rib_back in getattr(wing_back, "Group", []))
    placed_back = read.get("Placed")
    if placed_back is not None:
        shape = placed_back.Shape.copy()
        shape.Placement = placed_back.getGlobalPlacement()
        centre = shape.BoundBox.Center
        check("iges: Placed reads back where it was",
              placed.Shape.BoundBox.Center.distanceToPoint(centre) < 1e-3, str(centre))
    FoamApp.closeDocument(doc.Name)
    FoamApp.closeDocument(back.Name)


def _plate(n: int):
    """One body of many faces: a plate with n*n holes and bosses."""
    plate = Part.makeBox(20 * n, 20 * n, 5)
    plate = plate.cut(Part.makeCompound([
        Part.makeCylinder(3, 20, V(10 + 20 * i, 10 + 20 * j, -5)) for i in range(n) for j in range(n)]))
    return plate.fuse([Part.makeSphere(4, V(20 + 20 * i, 20 + 20 * j, 5))
                       for i in range(n - 1) for j in range(n - 1)]).removeSplitter()


def _whole_body(shape, tolerance):
    """The mesh before ISSUE-26: the whole body at once, then face by face."""
    shape = shape.copy()
    shape.tessellate(tolerance, True)
    return [t for face in shape.Faces for t in publish._triangles(*face.tessellate(tolerance))]


def _free_edges(triangles) -> int:
    count: dict = {}
    for t in triangles:
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            key = (a, b) if a < b else (b, a)
            count[key] = count.get(key, 0) + 1
    return sum(1 for v in count.values() if v == 1)


class _CancelAfter:
    """A progress indicator the user cancels after *n* steps."""

    def __init__(self, n):
        self.n, self.steps = n, 0

    def next(self, _check):  # noqa: A003 - FoamCAD API
        self.steps += 1
        if self.steps > self.n:
            raise RuntimeError("cancelled")

    def stop(self):
        pass


def stl_section(out: str) -> None:
    print("\n[2] STL cancel acts inside one body")
    doc, run = session("exportlimitsstl")
    plate = add(doc, "Plate", "Plate", _plate(12))
    doc.recompute()
    faces = len(plate.Shape.Faces)
    step = publish._FACES_PER_STEP
    check("stl: the body is larger than one step", faces > 3 * step, f"{faces} faces, {step} per step")

    read = [0]
    original = publish._triangles

    def counting(points, facets):
        read[0] += 1
        return original(points, facets)

    path = os.path.join(out, "plate.stl")
    cancel = _CancelAfter(1)
    publish._triangles = counting
    try:
        publish_indicator = publish._progress_indicator
        publish._progress_indicator = lambda _text, _steps: cancel
        try:
            r = run("DOC.EXPORT.STL", path=path)
        finally:
            publish._progress_indicator = publish_indicator
    finally:
        publish._triangles = original
    check("stl: a cancel inside the body refuses the export",
          not r.succeeded and "cancelled while tessellating" in r.message, r.message[:200])
    check("stl: no file is left", not os.path.exists(path) and not any(
        name.startswith("plate") for name in os.listdir(out)), str(os.listdir(out)))
    check("stl: it stopped at the cancel, not at the end of the body",
          read[0] <= 2 * step and read[0] < faces, f"{read[0]} of {faces} faces read")

    tolerance = 0.05
    start = time.perf_counter()
    before = _whole_body(plate.Shape, tolerance)
    whole = time.perf_counter() - start
    start = time.perf_counter()
    patches = publish._surface_patches(
        SimpleNamespace(command=SimpleNamespace(command_id="DOC.EXPORT.STL"), warnings=[]),
        [plate], tolerance, {}, {})
    chunked = time.perf_counter() - start
    after = [t for _name, triangles in patches for t in triangles]
    check("stl: the chunked mesh is the whole-body mesh", sorted(after) == sorted(before),
          f"{len(after)} vs {len(before)} triangles")
    check("stl: the chunked mesh has no free edge", _free_edges(after) == 0, str(_free_edges(after)))
    check("stl: the chunked path is not noticeably slower", chunked <= 1.5 * whole + 0.5,
          f"whole body {whole:.2f} s, chunked {chunked:.2f} s, {len(after)} triangles")

    r = run("DOC.EXPORT.STL", path=path)
    check("stl: exports without a cancel", r.succeeded and os.path.isfile(path), r.message[:200])
    FoamApp.closeDocument(doc.Name)


def gltf_section(out: str) -> None:
    print("\n[3] glTF imports")
    doc, run = session("exportlimitsgltf")
    add(doc, "A", "Boxy", Part.makeBox(10, 20, 30))
    placed = add(doc, "P", "Placed", Part.makeBox(5, 5, 5))
    placed.Placement.Base = V(100, 0, 0)
    doc.recompute()
    area = sum(o.Shape.Area for o in doc.Objects)
    box = doc.getObject("A").Shape.BoundBox
    box.add(placed.Shape.BoundBox)
    for ext in (".glb", ".gltf"):
        path = os.path.join(out, "bodies" + ext)
        r = run("DOC.EXPORT.GLTF", path=path)
        check(f"gltf{ext}: exports", r.succeeded and os.path.isfile(path), r.message[:200])
        back, run2 = session("exportlimitsgltfback")
        r = run2("DOC.IMPORT.GLTF", path=path)
        check(f"gltf{ext}: DOC.IMPORT.GLTF reads it", r.succeeded, r.message[:300])
        bodies = [o for o in back.Objects if not o.Shape.isNull()] if r.succeeded else []
        labels = sorted(o.Label for o in bodies)
        check(f"gltf{ext}: one body per node, named after it", labels == ["Boxy", "Placed"], str(labels))
        got = sum(o.Shape.Area for o in bodies)
        check(f"gltf{ext}: same area", abs(got - area) < 1e-3 * area, f"{got:.3f} vs {area:.3f} mm2")
        span = FoamApp.BoundBox()
        for o in bodies:
            span.add(o.Shape.BoundBox)
        check(f"gltf{ext}: read in millimetres, where it was",
              bodies and abs(span.XMax - box.XMax) < 1e-3 and abs(span.ZMax - box.ZMax) < 1e-3,
              f"x {span.XMin:.3f}..{span.XMax:.3f}, z ..{span.ZMax:.3f}")
        check(f"gltf{ext}: tessellated, and says so",
              any("glTF is tessellated" in w for w in getattr(r, "warnings", [])),
              str(getattr(r, "warnings", []))[:200])
        check(f"gltf{ext}: no scratch document is left",
              not any(d.startswith("FoamCADGltfImport") for d in FoamApp.listDocuments()),
              str(list(FoamApp.listDocuments())))
        FoamApp.closeDocument(back.Name)
    empty = os.path.join(out, "empty.glb")
    Path(empty).write_bytes(b"")
    back, run2 = session("exportlimitsgltfempty")
    r = run2("DOC.IMPORT.GLTF", path=empty)
    check("gltf: an empty file is refused", not r.succeeded, r.message[:200])
    FoamApp.closeDocument(back.Name)
    FoamApp.closeDocument(doc.Name)


def main() -> int:
    out = tempfile.mkdtemp(prefix="foamcad-export-limits-")
    iges_section(out)
    stl_section(tempfile.mkdtemp(prefix="foamcad-export-limits-stl-"))
    gltf_section(tempfile.mkdtemp(prefix="foamcad-export-limits-gltf-"))
    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
