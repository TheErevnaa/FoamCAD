# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 21d, F-9-11, F-9-20 and F-9-21: the colours of an imported glTF show on the faces, also after save and reopen.

Run: python Distribution/gui_evidence.py --script Test/p38_l21d_gltf_colours_gui_check.py
The ribbon command, its Import card and Done are used; only the answer of the file dialog is put in. The colours are
read from the view and counted in a picture of it.
"""
import base64
import faulthandler
import json
import os
import struct
import sys
import tempfile
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide import QtGui
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from job_wait import wait_idle  # noqa: E402
import w4_n926_lib as L  # noqa: E402
from foamcad.cad import appearance_style as style  # noqa: E402

RED, BLUE = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)
VIOLET, LINEAR = (0.5, 0.25, 0.8), (0.21404, 0.05088, 0.60383)  # one colour in sRGB, and as a glTF file has it
folder = Path(tempfile.mkdtemp())
stacks = open(folder / "stacks.txt", "w")  # noqa: SIM115 - open as long as the watchdog runs
faulthandler.dump_traceback_later(240, exit=True, file=stacks)  # a hang ends this process, and only this one
window = Gui.getMainWindow()
failed = []


def check(label, ok, got=""):
    print("[%s] %s: %s" % ("PASS" if ok else "FAIL", label, got), flush=True)
    if not ok:
        failed.append(label)


def settle(ms=800):
    wait_idle()
    QtTest.QTest.qWait(ms)


def coloured_box(path):
    doc = App.newDocument("Source")
    box = doc.addObject("Part::Box", "Block")
    box.addProperty("App::PropertyColorList", "FileColours", "Import")
    box.FileColours = [RED] * 3 + [BLUE] * 3
    style.show_file_colours(box)
    doc.recompute()
    L.execute(L.facade_for(doc), "DOC.EXPORT.GLTF", path=str(path), overwrite=True)
    App.closeDocument(doc.Name)


def one_primitive(path, alpha=1.0, more=False, own=False):
    """Meshes of one primitive with a material, as other programs write them: one tetrahedron, or with *more* the same
    mesh at two nodes and a second mesh with that material at a third, which shares its data or has its *own*."""
    points = [(0, 0, 0), (.01, 0, 0), (0, .01, 0), (0, 0, .01)]
    data = b"".join(struct.pack("<3f", *p) for p in points) + struct.pack("<12H", 0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3)
    mesh = {"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}
    other = {"primitives": [{"attributes": {"POSITION": 2}, "indices": 3, "material": 0}]}
    material = {"name": "Violet", "pbrMetallicRoughness": {"baseColorFactor": [*LINEAR, alpha], "metallicFactor": 0}}
    nodes = [{"mesh": 0, "name": "First"}]
    if more:
        nodes += [{"mesh": 0, "name": "Second", "translation": [.02, 0, 0]},
                  {"mesh": 1, "name": "Third", "translation": [.04, 0, 0]}]
    accessors = [{"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3", "min": [0, 0, 0],
                  "max": [.01, .01, .01]}, {"bufferView": 1, "componentType": 5123, "count": 12, "type": "SCALAR"}]
    path.write_text(json.dumps({
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes,
        "meshes": [{"name": "One", **mesh}] + ([{"name": "Two", **(other if own else mesh)}] if more else []),
        "materials": [{**material, "alphaMode": "BLEND"} if alpha < 1 else material],
        "accessors": accessors * 2,
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 48}, {"buffer": 0, "byteOffset": 48, "byteLength": 24}],
        "buffers": [{"byteLength": 72, "uri": "data:application/octet-stream;base64," + base64.b64encode(data).decode()}],
    }))


def import_by_card(path):
    os.environ.pop("FOAMCAD_MCP_INPUT", None)  # with it FoamCAD opens Qt's own dialog instead (BUG-4915)
    real = QtGui.QFileDialog.getOpenFileName
    QtGui.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(path), ""))
    try:
        Gui.runCommand("FoamCAD_ImportGltf")
        settle()
    finally:
        QtGui.QFileDialog.getOpenFileName = real
    dock = next(d for d in window.findChildren(QtWidgets.QDockWidget) if getattr(d, "_foamcad_apply_button", None))
    QtTest.QTest.mouseClick(dock._foamcad_apply_button, QtCore.Qt.LeftButton)
    settle(1500)


def area_of(body):
    """{colour: area of the faces the view shows in it}."""
    shown = style.face_appearance(body.ViewObject, len(body.Shape.Faces))
    area = {}
    for face, (colour, _clear) in zip(body.Shape.Faces, shown):
        key = tuple(round(v, 2) for v in colour)
        area[key] = area.get(key, 0) + face.Area
    return {key: round(value) for key, value in area.items()}


def picture_of(name):
    """The colours in a picture of the view from the front, right and top."""
    view = Gui.ActiveDocument.ActiveView
    view.viewIsometric()
    Gui.SendMsgToActiveView("ViewFit")
    settle()
    picture = folder / (name + ".png")
    view.saveImage(str(picture), 300, 200, "White")
    image = QtGui.QImage(str(picture))
    return [image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())]


def red_and_blue(colours):
    """The box shows three faces, red and blue."""
    seen = (sum(c.red() > 2 * max(c.green(), c.blue(), 20) for c in colours),
            sum(c.blue() > 2 * max(c.red(), c.green(), 20) for c in colours))
    return min(seen) > 500, seen


def violet(colours):
    """Light makes the colour brighter or darker, but red stays 0.62 of blue; in the linear values it is 0.35."""
    parts = sorted(c.red() / c.blue() for c in colours if c.blue() > c.red() + 15 and c.red() > c.green() + 15)
    middle = parts[len(parts) // 2] if parts else 0
    return len(parts) > 500 and 0.5 < middle < 0.75, (len(parts), round(middle, 2))


def journey(path, label, want, look, names, alpha=1.0):
    App.setActiveDocument(App.newDocument("Target").Name)
    import_by_card(path)
    saved = folder / (label + ".foamcad")
    for when in ("imported", "saved and opened again"):
        doc = App.ActiveDocument
        bodies = [o for o in doc.Objects if o.isDerivedFrom("Part::Feature")]
        check("%s, %s: bodies" % (label, when), sorted(b.Label for b in bodies) == names, [b.Label for b in bodies])
        check("%s, %s: the colours are on the faces" % (label, when), all(area_of(b) == want for b in bodies),
              [area_of(b) for b in bodies])
        kept = [{round(c[3], 2) for c in getattr(b, "FileColours", ())} for b in bodies]
        check("%s, %s: the body keeps the colour with its alpha" % (label, when), all(k == {alpha} for k in kept), kept)
        ok, seen = look(picture_of("%s-%s" % (label, when.split()[0])))
        check("%s, %s: they are in the picture" % (label, when), ok, seen)
        if when == "imported":
            doc.saveAs(str(saved))
            App.closeDocument(doc.Name)
            settle()
            App.openDocument(str(saved))
            settle()
    App.closeDocument(App.ActiveDocument.Name)


def cancelled():
    """An import that is cancelled while it runs leaves no temporary copy and no body."""
    from Gui import job_host  # noqa: PLC0415
    from Gui.commands import invoke_then  # noqa: PLC0415

    path = folder / "many.gltf"
    one_primitive(path)
    gltf = json.loads(path.read_text())
    gltf["meshes"][0]["primitives"] *= 2  # in pieces: read through a copy
    gltf["nodes"] = [{"mesh": 0, "translation": [n / 50, 0, 0]} for n in range(3000)]
    gltf["scenes"][0]["nodes"] = list(range(3000))
    path.write_text(json.dumps(gltf))

    def copies():
        return [str(p) for p in Path(tempfile.gettempdir()).rglob("foamcad-gltf-*")]

    doc = App.newDocument("Cancelled")
    invoke_then("DOC.IMPORT.GLTF", lambda result: None, path=str(path))
    seen = []
    for _ in range(3000):
        QtTest.QTest.qWait(10)
        seen = copies()
        if seen or not job_host.host().jobs():
            break
    jobs = job_host.host().jobs()
    check("cancel: the import is running and has its copy", bool(seen and jobs), (len(seen), len(jobs)))
    job_host.host()._cancel_first()
    settle(5000)
    check("cancel: no temporary copy is left", not copies(), copies())
    bodies = [o.Name for o in doc.Objects if o.isDerivedFrom("Part::Feature") and not o.Name.startswith("FoamCAD")]
    check("cancel: no body came in", not bodies, len(bodies))
    App.closeDocument(doc.Name)


def main():
    try:
        coloured_box(folder / "box.glb")
        journey(folder / "box.glb", "box in two colours", {RED: 300, BLUE: 300}, red_and_blue, ["Block"])
        tetrahedron = {VIOLET: round(150 + 50 * 3 ** .5)}
        for label, names, alpha in (("one primitive", ["First"], 1.0), ("one primitive with alpha", ["First"], 0.5),
                                     ("one material at three nodes", ["First", "Second", "Third"], 1.0),
                                    ("two meshes with their own data", ["First", "Second", "Third"], 1.0)):
            one_primitive(folder / "one.gltf", alpha, len(names) > 1, "own" in label)
            journey(folder / "one.gltf", label, tetrahedron, violet, names, alpha)
        cancelled()
    except Exception:  # noqa: BLE001
        check("the check ran to its end", False, traceback.format_exc())
    faulthandler.cancel_dump_traceback_later()
    print("P38 L21D GLTF COLOURS: %d failed" % len(failed), flush=True)
    if failed:
        raise RuntimeError("; ".join(failed))


main()
