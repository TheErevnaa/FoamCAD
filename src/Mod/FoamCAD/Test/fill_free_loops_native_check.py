"""Headless native check: CAD.SURFACE.FILL closes the free loops of a sewn shell (BUG-170).

`features._free_loops` built each free loop with `Part.Wire`. A sewn shell can
leave a loop's corners as separate vertices a hair apart (the SM-70 992 body
after CAD.SURFACE.SYMMETRIC: `Part.sortEdges` rebuilds a reversed edge with
fresh 1e-7 vertices, 3e-4 mm off its neighbour), and `Part.Wire` then refuses
with "BRep_API: command not done", so FILL failed. The loops are now built by
ShapeFix_FreeBounds when `Part.Wire` refuses.

- an open square tube closes into one valid solid (two planar caps);
- the same with `Part.Wire` refusing every cluster, as on the SM-70 body:
  the fallback closes it into the same solid;
- negative control: with the fallback unavailable too, FILL refuses.
- the closed solid is parametric: lengthening the tube recomputes it, also
  after save and reopen (a static result kept the pre-edit envelope, SM-71).
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.prep.diagnose import _free_edges  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
FILL = "CAD.SURFACE.FILL"
VOLUME = 10.0 * 10.0 * 20.0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def tube(length=20.0):
    """A 10 x 10 square tube `length` long, open at both ends, sewn into one shell."""
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    faces = []
    for k in range(4):
        (y0, z0), (y1, z1) = square[k], square[(k + 1) % 4]
        near = Part.LineSegment(V(0, y0, z0), V(0, y1, z1)).toShape()
        far = Part.LineSegment(V(length, y0, z0), V(length, y1, z1)).toShape()
        faces.append(Part.makeRuledSurface(near, far))
    shell = Part.Shell(faces)
    shell.sewShape(1e-6)
    return shell


def fill(name, wire=None, bounds=None):
    """FILL the tube, with `Part.Wire` / `Part.ShapeFix.FreeBounds` replaced while it runs."""
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)
    obj = doc.addObject("Part::Feature", "Tube")
    obj.Shape = tube()
    doc.recompute()
    saved = Part.Wire, Part.ShapeFix.FreeBounds
    try:
        if wire is not None:
            Part.Wire = wire
        if bounds is not None:
            Part.ShapeFix.FreeBounds = bounds
        result = facade.execute(Command(FILL, Actor.USER, Source.API, facade.head, uuid4().hex,
                                        {"name": "Closed", "boundary": "Tube"}))
    finally:
        Part.Wire, Part.ShapeFix.FreeBounds = saved
    shape = doc.getObject("Closed").Shape.copy() if result.succeeded else None
    FoamApp.closeDocument(doc.Name)
    return result, shape


def follows():
    """FILL the tube, lengthen it to 30, recompute; save, reopen, lengthen to 40."""
    import tempfile  # noqa: PLC0415
    doc = FoamApp.newDocument("FillLoopsEdit")
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)
    obj = doc.addObject("Part::Feature", "Tube")
    obj.Shape = tube()
    doc.recompute()
    result = facade.execute(Command(FILL, Actor.USER, Source.API, facade.head, uuid4().hex,
                                    {"name": "Closed", "boundary": "Tube"}))
    volumes = [doc.getObject("Closed").Shape.Volume if result.succeeded else None]
    obj.Shape = tube(30.0)
    doc.recompute()
    volumes.append(doc.getObject("Closed").Shape.Volume)
    path = str(Path(tempfile.mkdtemp()) / "fill_loops_edit.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    doc.getObject("Tube").Shape = tube(40.0)
    doc.recompute()
    closed_obj = doc.getObject("Closed")
    volumes.append(closed_obj.Shape.Volume)
    state = (closed_obj.TypeId, closed_obj.Source.Name, list(closed_obj.State), closed_obj.Shape.isValid())
    FoamApp.closeDocument(doc.Name)
    return result, volumes, state


def refuse(*_args, **_kwargs):
    raise Part.OCCError("BRep_API: command not done")


def closed(shape):
    return (shape is not None and shape.ShapeType == "Solid" and shape.isValid() and not _free_edges(shape)
            and abs(shape.Volume - VOLUME) < 1e-6 * VOLUME
            and sum(1 for f in shape.Faces if f.Surface.TypeId == "Part::GeomPlane") >= 2)


def main():
    r, shape = fill("FillLoops")
    check("open tube -> one valid solid, V %s (%s)" % (shape and round(shape.Volume, 6), r.message or "ok"),
          r.succeeded and closed(shape))
    r, shape = fill("FillLoopsRefused", wire=refuse)
    check("Part.Wire refusing the loops (BUG-170) -> FreeBounds closes the same solid, V %s (%s)"
          % (shape and round(shape.Volume, 6), r.message or "ok"),
          r.succeeded and closed(shape))
    r, shape = fill("FillLoopsControl", wire=refuse, bounds=refuse)
    check("negative control: without the fallback FILL refuses (%s)" % (r.message or "")[:160],
          not r.succeeded and shape is None)
    r, volumes, state = follows()
    check("lengthening the source recomputes the closed solid, also after reopen (V %s, %s)"
          % ([v and round(v, 6) for v in volumes], state),
          r.succeeded and volumes[0] is not None
          and all(abs(v - VOLUME * k) < 1e-6 * VOLUME * k for v, k in zip(volumes, (1.0, 1.5, 2.0)))
          and state[0] == "Part::FeaturePython" and state[1] == "Tube"
          and not {"Invalid", "Error", "Touched"} & set(state[2]) and state[3])
    print("FILL LOOPS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
