# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check, PLAN-038 lane 31: an assembly of parts from two files whose features have the same names.

Each case is run twice: both files hold a Body with a Box (as every part does), and, as the control, features of
different names. The drawing and the exported files must be the same.

Run: python Distribution/run_checks.py --filter p38_same_names_two_files_native_check --no-units
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from uuid import uuid4

for extra in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Import  # noqa: E402

sys.modules["__main__"].App = FoamApp

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
SIZES = {"PartA": (100.0, 50.0, 20.0), "PartB": (30.0, 30.0, 60.0)}
passed = failed = 0
lines = []


def _too_long():
    print("\n" + "\n".join(lines) + "\nRESULT: time limit reached", flush=True)
    os._exit(9)


watchdog = threading.Timer(170, _too_long)
watchdog.daemon = True
watchdog.start()


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    lines.append("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % (detail,)) if detail != "" else ""))


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


def bounds(view):
    boxes = [e.BoundBox for e in view.getVisibleEdges()]
    return tuple(round(v, 2) for v in (min(b.XMin for b in boxes), max(b.XMax for b in boxes),
                                       min(b.YMin for b in boxes), max(b.YMax for b in boxes))) + (len(boxes),)


def read(path):
    """What the file holds: (volume, bounds) of each body, sorted."""
    doc = FoamApp.newDocument("Back", hidden=True)
    try:
        Import.insert(path, doc.Name)
        doc.recompute()
        found = []

        def walk(obj, matrix):
            target = obj.getLinkedObject(True) if obj.isDerivedFrom("App::Link") else obj
            if target.isDerivedFrom("Part::Feature"):
                shape = target.Shape.transformed(
                    matrix.multiply(obj.Placement.toMatrix()).multiply(target.Placement.inverse().toMatrix())
                    if obj is not target else matrix, True)
                box = shape.BoundBox
                found.append((round(shape.Volume), tuple(round(v, 1) for v in (
                    box.XMin, box.XMax, box.YMin, box.YMax, box.ZMin, box.ZMax))))
            elif target.hasExtension("App::GroupExtension"):
                for child in target.Group:
                    walk(child, matrix.multiply(obj.Placement.toMatrix()))

        for root in doc.RootObjects:
            walk(root, FoamApp.Matrix())
        return sorted(found, key=str)
    finally:
        FoamApp.closeDocument(doc.Name)


def run_case(folder, same, order, suppressed):
    close_all()
    parts = {}
    for label, size in SIZES.items():
        doc = FoamApp.newDocument(label)
        body = doc.addObject("PartDesign::Body", "Body" if same else "Body" + label)
        box = doc.addObject("PartDesign::AdditiveBox", "Box" if same else "Box" + label)
        body.addObject(box)
        box.Length, box.Width, box.Height = size
        doc.recompute()
        doc.saveAs(os.path.join(folder, "%s_%s.foamcad" % (label, same)))
        parts[label] = body
    doc = FoamApp.newDocument("Asm")
    doc.saveAs(os.path.join(folder, "Asm_%s_%s_%s.foamcad" % (same, "".join(order), suppressed)))
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(), document=doc)
    register_families(facade)

    def do(op, **params):
        result = facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.API,
                                        expected_revision=graph.head, idempotency_key=uuid4().hex, params=params))
        if not result.succeeded:
            raise RuntimeError("%s: %s" % (op, result.message))
        return result

    asm = do("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
    links = {}
    for label in order:
        links[label] = do("CAD.ASSEMBLY.INSERT", assembly=asm, source=parts[label].Name,
                          source_document=parts[label].Document.Name, name="Of" + label, fix_first=False).created[0].identifier
        doc.getObject(links[label]).Placement = FoamApp.Placement(V(0 if label == "PartA" else 200, 0, 0),
                                                                 FoamApp.Rotation())
    doc.recompute()
    if suppressed:
        do("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly=asm, targets=[links[suppressed]])
        doc.recompute()
    out = {}
    do("DRAWING.NEW_SHEET", name="Sheet")
    for direction in ("top", "iso"):
        do("DRAWING.VIEW.BASE", sheet="Sheet", source=[asm], direction=direction, name="View_" + direction, scale=0.5)
        out["view " + direction] = bounds(doc.getObject("View_" + direction))
    tinted = doc.getObject(links["PartB" if suppressed == "PartA" else "PartA"])
    frame = doc.addObject("App::Part", "Frame")
    frame.Placement = FoamApp.Placement(V(10, 0, 0), FoamApp.Rotation())
    doc.recompute()
    for name, params in (("mm", {}), ("inch", {"unit": "INCH"}), ("frame", {"frame": "Frame"}), ("own colour", {})):
        if name == "own colour":  # one occurrence with a colour of its own: the file is written from copies
            tinted.addProperty("App::PropertyColorList", "FileColours")
            tinted.FileColours = [(0.0, 1.0, 0.0)]
        path = os.path.join(folder, "out.step")
        try:
            do("DOC.EXPORT.STEP", objects=[asm], path=path, overwrite=True, **params)
            out["STEP " + name] = read(path)
        except RuntimeError as exc:
            out["STEP " + name] = str(exc)[:200]
    return out


def main():
    folder = tempfile.mkdtemp(prefix="p38_names_")
    try:
        for order in (("PartA", "PartB"), ("PartB", "PartA")):
            for suppressed in ("", "PartA", "PartB"):
                title = "%s first%s" % (order[0], ", %s suppressed" % suppressed if suppressed else "")
                try:
                    want, got = (run_case(folder, same, order, suppressed) for same in (False, True))
                except Exception as exc:  # noqa: BLE001
                    check("%s did not raise" % title, False, repr(exc)[:400])
                    continue
                for key in want:
                    check("%s: %s" % (title, key), got[key] == want[key] and not isinstance(want[key], str), (got[key], want[key]))
    finally:
        close_all()
        shutil.rmtree(folder, ignore_errors=True)
    print("\n" + "\n".join(lines))
    print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
    watchdog.cancel()
    if failed:
        raise SystemExit(1)


main()
