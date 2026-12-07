# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: exact cameras, model-to-pixel scale and Match Photo solve on a real document (BUG-2300/2301).

- BUG-2300: CAD.CAMERA.SET stores an exact orthographic top camera at 2 px/mm; CAD.CAMERA.RENDER writes a PNG
  with no GUI, from Part's own tessellation; a 100 x 50 mm box covers 200 x 100 px (the model-to-pixel scale
  is what the camera says) and the scale bar is reported and drawn.
- BUG-2301: CAD.CAMERA.SOLVE recovers a perspective camera from the box's corners and their pixels under a known
  camera, and stores it on the document.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/camera_render_native_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import camera as cam  # noqa: E402
from foamcad.cad.camera_ops import CAMERA_HANDLERS  # noqa: E402
from foamcad.cad.render import BACKGROUND  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def read_png(path):
    """(width, height, rows of RGB bytes) for the filter-0 RGB PNGs render.encode_png writes."""
    data = Path(path).read_bytes()
    pos, idat, size = 8, b"", None
    while pos < len(data):
        length, tag = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if tag == b"IHDR":
            size = struct.unpack(">II", body[:8])
        elif tag == b"IDAT":
            idat += body
        pos += 12 + length
    width, height = size
    raw = zlib.decompress(idat)
    stride = 1 + 3 * width
    return width, height, [raw[r * stride + 1:(r + 1) * stride] for r in range(height)]


def main():
    doc = FoamApp.newDocument("CameraRender")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    for op, handler in CAMERA_HANDLERS.items():
        facade.register(op, handler)
    keys = [0]

    def run(op, **params):
        keys[0] += 1
        return facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.API,
                                      expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
                                      idempotency_key="camrender-%d" % keys[0], params=params))

    box = doc.addObject("Part::Feature", "Block")
    box.Shape = Part.makeBox(100, 50, 20, FoamApp.Vector(-50, -25, 0))
    doc.recompute()

    # A JSON client sends 2.5 as a float: the facade takes it for the declared-dimensionless scale; the fov
    # and the lengths are dimensional (Contract A.3), so they carry a unit and then take any float.
    for op, extra in (("CAD.CAMERA.SET", dict(name="Float", eye=[0, 0, 500], target=[0, 0, 0], up=[0, 1, 0],
                                                projection="orthographic", scale=2.5, width=400, height=300)),
                      ("CAD.CAMERA.SET", dict(name="FloatFov", eye=[300, -400, 200], target=[0, 0, 0],
                                                fov=Quantity(37.5, "deg")))):
        r = run(op, **extra)
        check("BUG-2300: %s takes a float %s (as a JSON client sends it)" % (op, "scale" if "scale" in extra else "fov"),
              r.succeeded, r.message)
    r = run("CAD.CAMERA.GET", name="FloatFov")
    got = next((a.payload for a in r.artifacts if a.kind == "cameras"), {}).get("cameras", {}).get(
        "FloatFov", {}).get("camera", {})
    check("BUG-2300: the fov 37.5 deg is stored as 37.5", abs(got.get("fov", 0) - 37.5) < 1e-9, str(got.get("fov")))
    # A plain number on the camera's angle/lengths is degrees / mm, int or float alike (old workflows hold
    # int fov steps); a Quantity is read in its unit.
    for label, fov in (("int", 40), ("float", 37.5), ("Quantity", Quantity(0.6544984694978736, "rad"))):
        r = run("CAD.CAMERA.SET", name="Fov" + label, eye=[300, -400, 200], target=[0, 0, 0], fov=fov)
        got = next((a.payload for a in r.artifacts if a.kind == "camera"), {}).get("camera", {}).get("fov")
        want = 40.0 if label == "int" else 37.5
        check("BUG-2300: a %s fov is degrees (%s -> %s)" % (label, fov, got),
              r.succeeded and got is not None and abs(got - want) < 1e-6, r.message)
    r = run("CAD.CAMERA.SET", name="Lens", eye=[300, -400, 200], target=[0, 0, 0],
            focal_length=Quantity(35.5, "mm"), sensor_height=Quantity(23.9, "mm"))
    check("BUG-2300: focal_length and sensor_height take float lengths", r.succeeded, r.message)
    r = run("CAD.CAMERA.SET", name="Top", eye=[0, 0, 500], target=[0, 0, 0], up=[0, 1, 0],
            projection="orthographic", scale=2, width=400, height=300)
    check("BUG-2300: an exact orthographic camera at 2 px/mm is stored", r.succeeded, r.message)
    folder = tempfile.mkdtemp(prefix="foamcad-camrender-")
    path = os.path.join(folder, "top.png")
    r = run("CAD.CAMERA.RENDER", camera="Top", path=os.path.join(folder, "float.png"), scale=2.5,
            tolerance=Quantity(0.05, "mm"), scale_bar=Quantity(12.5, "mm"))
    check("BUG-2300: CAD.CAMERA.RENDER takes float scale, tolerance and scale bar length", r.succeeded, r.message)
    from foamcad.agent.capture_headless import render_params  # noqa: PLC0415

    inline = {"eye": [0, 0, 500], "target": [0, 0, 0], "up": [0, 1, 0], "projection": "orthographic",
              "ortho_height": 150.0, "width": 400, "height": 300}
    params = render_params({"path": os.path.join(folder, "inline.png"), "camera": inline, "scale_bar": 25.5})
    r = run("CAD.CAMERA.RENDER", **params)
    info2 = next((a.payload for a in r.artifacts if a.kind == "camera_render"), {})
    check("BUG-2300: a view_capture-style inline camera with plain numbers renders (ortho_height 150 mm -> 2 px/mm)",
          r.succeeded and abs(info2.get("pixels_per_mm", 0) - 2.0) < 1e-9, "%s %s" % (r.message, info2.get("pixels_per_mm")))
    persp = render_params({"path": os.path.join(folder, "inline2.png"), "camera": {
        "eye": [300, -400, 200], "target": [0, 0, 0], "focal_length": 35, "sensor_height": 24.0}})
    r = run("CAD.CAMERA.RENDER", **persp)
    check("BUG-2300: an inline perspective camera with an int focal_length renders", r.succeeded, r.message)
    r = run("CAD.CAMERA.RENDER", camera="Top", path=path, scale_bar=True)
    info = next((a.payload for a in r.artifacts if a.kind == "camera_render"), {})
    check("BUG-2300: CAD.CAMERA.RENDER writes a PNG with no GUI", r.succeeded and os.path.isfile(path)
          and info.get("renderer") == "headless", r.message)
    if os.path.isfile(path):
        width, height, rows = read_png(path)
        bg = bytes(BACKGROUND)
        cols = [x for x in range(width) if any(row[3 * x:3 * x + 3] != bg for row in rows[100:200])]
        lines = [y for y in range(height) if any(rows[y][3 * x:3 * x + 3] != bg for x in range(120, 280))]
        span = (max(cols) - min(cols) + 1 if cols else 0, max(lines) - min(lines) + 1 if lines else 0)
        check("BUG-2300: the 100 x 50 mm box covers 200 x 100 px at 2 px/mm (+-2 px)",
              (width, height) == (400, 300) and abs(span[0] - 200) <= 2 and abs(span[1] - 100) <= 2,
              "image %dx%d, box %s px" % (width, height, span))
        check("BUG-2300: the render reports its scale and a scale bar",
              abs(info.get("pixels_per_mm", 0) - 2.0) < 1e-9 and bool(info.get("scale_bar")),
              "%s %s" % (info.get("pixels_per_mm"), info.get("scale_bar")))

    truth = cam.Camera(eye=(300, -400, 200), target=(0, 0, 10), fov=40, width=640, height=480)
    corners = [(v.X, v.Y, v.Z) for v in box.Shape.Vertexes]
    pixels = [truth.project(p)[:2] for p in corners]
    r = run("CAD.CAMERA.SOLVE", name="Photo", points=corners, pixels=pixels, width=640, height=480, tolerance=2.5)
    solved = next((a.payload for a in r.artifacts if a.kind == "camera"), {})
    eye = solved.get("camera", {}).get("eye", [0, 0, 0])
    check("BUG-2301: Match Photo solves the camera from the box corners (rms < 0.5 px, eye within 2 mm, fov 40)",
          r.succeeded and solved.get("rms_px", 9) < 0.5 and max(abs(a - b) for a, b in zip(eye, truth.eye)) < 2.0
          and abs(solved["camera"]["fov"] - 40) < 0.5, "%s %s" % (r.message, solved.get("rms_px")))
    stored = run("CAD.CAMERA.GET", name="Photo")
    check("BUG-2301: the solved camera is stored on the document", stored.succeeded, stored.message)
    FoamApp.closeDocument(doc.Name)
    print("CAMERA RENDER NATIVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if main():
    raise SystemExit(1)
