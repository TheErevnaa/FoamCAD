# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.REFERENCE.IMAGE blueprint underlays (SM-42).

Expected values are written out, not read back from the kernel. The picture
is a 40 x 20 px PNG written by this check.

- created on XY: 40 x 20 mm (1 px = 1 mm), centred on the origin, opacity
  0.5, unlocked, an Image::ImagePlane with no Shape; width 200 keeps the
  aspect (height 100);
- plane XZ at offset 30: centre (0, 30, 0), picture x -> X, y -> Z;
  plane YZ at offset 5: centre (5, 0, 0), x -> Y, y -> Z;
- two-point scale: p1 = (-20, 0, 0) (the left edge's middle), p2 = (0, 0, 0),
  real distance 100 mm -> factor 5, 200 x 100 mm, centre (80, 0, 0), so the
  left edge stays at x = -20;
- lock: offset and scale are refused while locked, opacity is not;
  lock: false in the same command unlocks and moves;
- bad inputs are refused and leave the document unchanged;
- a STEP export of the document holds the 10 x 20 x 30 box only; naming the underlay in an
  export is refused;
- saved and reopened, the picture is embedded and the settings kept.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(v, "mm")  # noqa: E731
OP = "CAD.REFERENCE.IMAGE"
passed = failed = 0
WORK = Path(tempfile.mkdtemp(prefix="foamcad_underlay_"))


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
          flush=True)


def write_png(path, width, height):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\x00" + b"\x20\x40\x80" * width for _ in range(height))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return str(path)


PICTURE = write_png(WORK / "blueprint.png", 40, 20)
doc = FoamApp.newDocument("Underlay")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_all(facade)
register_publish(facade)


def run(operation=OP, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def same(a, b, tol=1e-9):
    return (a - b).Length <= tol


def size(obj):
    return obj.XSize.getValueAs("mm").Value, obj.YSize.getValueAs("mm").Value


def state():
    return sorted((o.Name, o.TypeId, str(o.Placement), str(getattr(o, "XSize", "")),
                   str(getattr(o, "YSize", "")), getattr(o, "UnderlayLocked", None),
                   getattr(o, "UnderlayOpacity", None)) for o in doc.Objects)


def refused(label, needle, operation=OP, **params):
    before = state()
    result = run(operation, **params)
    after = state()
    check(label, not result.succeeded and needle in result.message and before == after,
          "%s | %s" % (result.message[:160], "unchanged" if before == after else "CHANGED"))


def check_create():
    undo = doc.UndoCount
    result = run(file=PICTURE, name="Plan")
    obj = doc.getObject("Plan")
    check("create succeeds", result.succeeded and obj is not None, result.message[:160])
    if obj is None:
        return
    check("an Image::ImagePlane with no Shape", obj.TypeId == "Image::ImagePlane" and not hasattr(obj, "Shape"))
    check("size 40 x 20 mm at 1 px = 1 mm", size(obj) == (40.0, 20.0), str(size(obj)))
    check("centred on the origin in XY", obj.Placement.isIdentity(), str(obj.Placement))
    check("opacity 0.5, unlocked, plane XY",
          (obj.UnderlayOpacity, obj.UnderlayLocked, obj.UnderlayPlane) == (0.5, False, "XY"))
    check("the picture is embedded in the document",
          os.path.basename(obj.ImageFile) == "blueprint.png" and os.path.isfile(obj.ImageFile), obj.ImageFile)
    check("create is one undo step", doc.UndoCount == undo + 1, "%d -> %d" % (undo, doc.UndoCount))
    run(target="Plan", width=MM(200))
    check("width 200 keeps the aspect: 200 x 100", size(obj) == (200.0, 100.0), str(size(obj)))


def check_planes():
    run(file=PICTURE, name="Side", plane="XZ", offset=MM(30))
    obj = doc.getObject("Side")
    rot = obj.Placement.Rotation
    check("XZ at 30: centre (0, 30, 0), x -> X, y -> Z",
          same(obj.Placement.Base, V(0, 30, 0)) and same(rot.multVec(V(1, 0, 0)), V(1, 0, 0))
          and same(rot.multVec(V(0, 1, 0)), V(0, 0, 1)), str(obj.Placement))
    run(target="Side", plane="YZ", offset=MM(5))
    rot = obj.Placement.Rotation
    check("YZ at 5: centre (5, 0, 0), x -> Y, y -> Z",
          same(obj.Placement.Base, V(5, 0, 0)) and same(rot.multVec(V(1, 0, 0)), V(0, 1, 0))
          and same(rot.multVec(V(0, 1, 0)), V(0, 0, 1)) and obj.UnderlayPlane == "YZ", str(obj.Placement))
    run(target="Side", offset=MM(-8))
    check("offset alone moves along the free axis only", same(obj.Placement.Base, V(-8, 0, 0)),
          str(obj.Placement.Base))


def check_scale():
    run(file=PICTURE, name="Scaled")
    obj = doc.getObject("Scaled")
    result = run(target="Scaled", scale={"points": [[MM(-20), MM(0), MM(0)], [MM(0), MM(0), MM(0)]],
                                         "distance": MM(100)})
    payload = next((a.payload for a in result.artifacts if a.kind == "underlay"), {})
    check("scale factor 5", result.succeeded and abs(payload.get("scale_factor", 0) - 5) < 1e-12,
          result.message[:160] if not result.succeeded else str(payload))
    check("scaled to 200 x 100 mm", size(obj) == (200.0, 100.0), str(size(obj)))
    check("centre (80, 0, 0): the left edge stays at x = -20", same(obj.Placement.Base, V(80, 0, 0)),
          str(obj.Placement.Base))
    refused("two equal scale points refused", "same point",
            target="Scaled", scale={"points": [[MM(1), MM(1), MM(0)]] * 2, "distance": MM(5)})
    refused("scale with a bare distance refused", "Quantity",
            target="Scaled", scale={"points": [[MM(0), MM(0), MM(0)], [MM(1), MM(0), MM(0)]], "distance": 5})


def check_lock():
    run(target="Scaled", lock=True)
    obj = doc.getObject("Scaled")
    check("lock: true is stored", obj.UnderlayLocked is True)
    refused("a locked underlay refuses offset", "is locked", target="Scaled", offset=MM(3))
    refused("a locked underlay refuses scale", "is locked", target="Scaled",
            scale={"points": [[MM(0), MM(0), MM(0)], [MM(1), MM(0), MM(0)]], "distance": MM(2)})
    result = run(target="Scaled", opacity=0.25)
    check("a locked underlay still takes opacity", result.succeeded and obj.UnderlayOpacity == 0.25,
          result.message[:160])
    result = run(target="Scaled", lock=False, offset=MM(3))
    check("lock: false in the same command unlocks and moves",
          result.succeeded and not obj.UnderlayLocked and same(obj.Placement.Base, V(80, 0, 3)),
          "%s %s" % (result.message[:120], obj.Placement.Base))


def check_refusals():
    refused("opacity above 1 refused", "opacity", target="Plan", opacity=1.5)
    refused("lock as a string refused", "lock must be", target="Plan", lock="yes")
    refused("unknown plane refused", "plane must be", target="Plan", plane="XW")
    refused("name with target refused", "drop it", target="Plan", name="Other")
    refused("neither file nor target refused", "give file", plane="XY")
    refused("a missing file refused", "no image file", file=str(WORK / "nope.png"))
    raw = WORK / "picture.gif"
    raw.write_bytes(b"GIF89a" + b"\x00" * 32)
    refused("an unreadable size without width and height refused", "give both", file=str(raw))
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 10, 20, 30
    doc.recompute()
    refused("a non-image target refused", "not an image underlay", target=box.Name, opacity=0.5)
    result = run(file=str(raw), name="Gif", width=MM(30), height=MM(10))
    check("both sides given: any format is placed", result.succeeded and size(doc.getObject("Gif")) == (30.0, 10.0),
          result.message[:160])


def check_export():
    path = str(WORK / "model.step")
    result = run("DOC.EXPORT.STEP", path=path, overwrite=True)
    shape = Part.read(path) if result.succeeded and os.path.isfile(path) else None
    check("STEP export writes the box only (1 solid, 6000 mm3)",
          shape is not None and len(shape.Solids) == 1 and abs(shape.Volume - 6000) < 1e-6,
          result.message[:160] if shape is None else "%d solids %.3f" % (len(shape.Solids), shape.Volume))
    refused("naming the underlay in an export refused", "no surface to export", "DOC.EXPORT.STEP",
            path=str(WORK / "underlay.step"), objects=["Plan"], overwrite=True)


def check_reload():
    path = str(WORK / "underlay.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    again = FoamApp.openDocument(path)
    obj = again.getObject("Scaled")
    check("reopened: picture embedded, size, opacity and plane kept",
          obj is not None and os.path.isfile(obj.ImageFile) and size(obj) == (200.0, 100.0)
          and obj.UnderlayOpacity == 0.25 and obj.UnderlayPlane == "XY",
          obj and "%s %s" % (obj.ImageFile, size(obj)))
    FoamApp.closeDocument(again.Name)


def main():
    for step in (check_create, check_planes, check_scale, check_lock, check_refusals, check_export,
                 check_reload):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            import traceback  # noqa: PLC0415
            traceback.print_exc()
            check("%s raised" % step.__name__, False, repr(exc))
    print("\n%d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
