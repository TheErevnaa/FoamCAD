# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 lane C2: SVG import as geometry keeps its shapes, holes and planar faces.

Written before the importSVG ports (P29-134, P29-214) as their guard. Each case writes a small SVG
to a temp folder, imports it with importSVG.insert() into a fresh document, and checks the result:

  rect_face            a filled rect gives one valid face of the rect's area
  path_hole            a filled path with an inner subpath gives one face with a hole
  circle_face          a filled circle gives one face of the circle's area
  group_translate      a translated group moves the face and keeps its area
  group_skew_planar    a skewed group gives a planar face (d142831ac0: transformCopyShape made a
                       B-spline face)
  utf16_file           a UTF-16 encoded file imports like the UTF-8 one (5807960ee2)

Prints [PASS]/[FAIL] lines. Run with FoamCADCmd; it runs as a module, so the code is at top level.
"""
import math
import shutil
import sys
import tempfile
from pathlib import Path

import FoamApp
import importSVG

_root = Path(tempfile.mkdtemp(prefix="p29_svg_"))
_failures = []
_passes = 0

HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" width="200mm" height="200mm" '
        'viewBox="0 0 200 200">')
FILL = 'style="fill:#808080;stroke:#000000;stroke-width:0.1"'


def report(name, ok, detail):
    global _passes
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)
    if ok:
        _passes += 1
    else:
        _failures.append(name)


def faces_of(name, body, encoding="utf-8"):
    path = _root / f"{name}.svg"
    path.write_text(HEAD + body + "</svg>", encoding=encoding)
    doc = FoamApp.newDocument(name)
    importSVG.insert(str(path), doc.Name)
    doc.recompute()
    return [f for o in doc.Objects if hasattr(o, "Shape") for f in o.Shape.Faces]


def run(name, body, test, encoding="utf-8"):
    try:
        test(faces_of(name, body, encoding))
    except Exception as exc:  # noqa: BLE001 - a case must not stop the others
        report(name, False, f"raised {type(exc).__name__}: {exc}")
    for d in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(d)


def one_face(name, faces, area):
    if len(faces) != 1:
        report(name, False, f"{len(faces)} faces")
        return None
    f = faces[0]
    ok = f.isValid() and abs(f.Area - area) < 1e-3 * area
    report(name, ok, f"valid={f.isValid()} area={f.Area:.3f} expected={area:.3f}")
    return f if ok else None


run("rect_face", f'<rect x="10" y="10" width="40" height="20" {FILL}/>',
    lambda fs: one_face("rect_face", fs, 800.0))


def _hole(fs):
    f = one_face("path_hole", fs, 60 * 60 - 20 * 20)
    if f is not None:
        report("path_hole_wires", len(f.Wires) == 2, f"{len(f.Wires)} wires")


run("path_hole", f'<path d="M 10 10 H 70 V 70 H 10 Z M 30 30 H 50 V 50 H 30 Z" {FILL}/>', _hole)

run("circle_face", f'<circle cx="100" cy="100" r="25" {FILL}/>',
    lambda fs: one_face("circle_face", fs, math.pi * 25 * 25))


def _translate(fs):
    f = one_face("group_translate", fs, 800.0)
    if f is not None:
        bb = f.BoundBox
        report("group_translate_moved", abs(bb.XMin - 60.0) < 1e-6, f"XMin={bb.XMin:.3f} expected 60")


run("group_translate", f'<g transform="translate(50,0)"><rect x="10" y="10" width="40" height="20" {FILL}/></g>',
    _translate)


def _skew(fs):
    f = one_face("group_skew_planar", fs, 800.0)
    if f is not None:
        kind = type(f.Surface).__name__
        report("group_skew_planar_surface", kind == "Plane", f"surface {kind}")


run("group_skew_planar",
    f'<g transform="matrix(1,0,0.5,1,0,0)"><rect x="10" y="10" width="40" height="20" {FILL}/></g>', _skew)

run("utf16_file", f'<rect x="10" y="10" width="40" height="20" {FILL}/>',
    lambda fs: one_face("utf16_file", fs, 800.0), encoding="utf-16")

shutil.rmtree(_root, ignore_errors=True)
print(f"p29_svg_import: {_passes} passed, {len(_failures)} failed", flush=True)
if _failures:
    sys.exit(1)
