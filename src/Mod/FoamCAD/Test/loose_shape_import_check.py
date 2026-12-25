# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5060: Import.insert brings in a file whose faces, wires or edges are loose.

Without a solid or a shell in it such a file came in as nothing, without a word. Files with solids come in as before.
Both with and without the preference "Enable STEP compound merge"; merged, loose faces came in as their edges only.
BUG-5083: the colours of single faces stay on their faces when a merged file names a loose face before a solid.

    python Distribution/run_checks.py --filter loose_shape_import_check --no-units
"""

from __future__ import annotations

import re
import sys
import tempfile
import traceback
from pathlib import Path

import FoamApp
import Import
import Part
from FoamApp import Vector

IGES = Path(__file__).resolve().parents[4] / "corpus" / "import" / "iges" / "box_60x50x40" / "input" / "box.iges"
RESULTS, FAILED = [], []
PREFERENCES, MERGE = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Import/hSTEP"), "ReadShapeCompoundMode"


def check(label, ok, detail="", row="BUG-5060"):
    RESULTS.append(bool(ok))
    if ok:
        print(f"[PASS] {row} {label}", flush=True)
    else:  # at the end, because the evidence keeps the last lines only
        FAILED.append(f"[FAIL] {row} {label}  ({detail})")


def insert(path):
    """([(type, solids, shells, faces, edges, volume, wires)], {box limits}) of what Import.insert makes."""
    doc = FoamApp.newDocument("LooseImport")
    try:
        Import.insert(str(path), doc.Name)
        doc.recompute()
        made = [o for o in doc.Objects if o.isDerivedFrom("Part::Feature")]
        return sorted((o.TypeId, len(o.Shape.Solids), len(o.Shape.Shells), len(o.Shape.Faces), len(o.Shape.Edges),
                       round(sum(s.Volume for s in o.Shape.Solids), 3), len(o.Shape.Wires)) for o in made), \
            {round(v, 3) for o in made
             for b in (o.Shape.BoundBox,) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)}
    finally:
        FoamApp.closeDocument(doc.Name)


def centre(face):
    return tuple(round(v, 2) for v in face.CenterOfMass)


def colours(folder):
    """BUG-5083: a coloured face and a coloured box, in both orders in the file, come in merged with their colours."""
    doc = FoamApp.newDocument("ColourSource")
    try:
        source = doc.addObject("Part::Feature", "Source")
        source.Shape = Part.makeCompound([Part.makePlane(5, 5), Part.makeBox(10, 10, 10, Vector(20, 0, 0))])
        given = [(round((k + 1) / 10, 1), 0.0, 0.0) for k in range(len(source.Shape.Faces))]
        want = {centre(face): colour for face, colour in zip(source.Shape.Faces, given)}
        path = Path(folder) / "solid_first.step"
        Import.export([(source, given)], str(path))
    finally:
        FoamApp.closeDocument(doc.Name)
    text = path.read_text(encoding="utf-8")
    solid = re.search(r"(#\d+)\s*=\s*MANIFOLD_SOLID_BREP", text).group(1)
    loose = re.search(r"(#\d+)\s*=\s*SHELL_BASED_SURFACE_MODEL", text).group(1)
    swapped, count = re.subn(rf"{solid},(\s*){loose}\)", rf"{loose},\1{solid})", text)
    check("the file names the solid before the loose face, so the check can swap them", count == 1, count, "BUG-5083")
    turned = Path(folder) / "face_first.step"
    turned.write_text(swapped, encoding="utf-8")
    for name, file in (("the solid first", path), ("the loose face first", turned)):
        doc = FoamApp.newDocument("ColourImport")
        try:
            made = Import.insert(str(file), doc.Name, merge=True)
            wrong = [(centre(face), want.get(centre(face)), colour[:3]) for item, got in made
                     for face, colour in zip(item.Shape.Faces, got)
                     if max(abs(a - b) for a, b in zip(want.get(centre(face), (9,)), colour)) > 0.01]
            sizes = [(len(item.Shape.Faces), len(got)) for item, got in made]
            check(f"{name} in the file: every face has its own colour (merged)", sizes == [(7, 7)] and not wrong,
                  f"faces and colours {sizes}; centre, colour in the file, colour here: {wrong}", "BUG-5083")
        finally:
            FoamApp.closeDocument(doc.Name)


def main(merge):
    PREFERENCES.SetBool(MERGE, merge)
    mode = " (merged)" if merge else ""
    box = Part.makeBox(10, 20, 30, Vector(5, 6, 7))
    other = Part.makeBox(4, 4, 4, Vector(40, 0, 0))
    line = Part.makeLine(Vector(0, 0, 0), Vector(9, 0, 0))
    wire = Part.makePolygon([Vector(0, 0, 50), Vector(9, 0, 50), Vector(9, 9, 50)])
    loose = [
        ("two loose edges", Part.makeCompound([line, wire.Edges[1]]), {0, 9, 50}),
        ("a loose wire", Part.makeCompound([wire, line]), {0, 9, 50}),
    ]
    whole = [
        ("a solid", box, [(1, 1, 6)]),
        ("two solids", Part.makeCompound([box, other]), [(1, 1, 6), (1, 1, 6)]),
        ("a solid beside a shell of one face", Part.makeCompound([box, other.Faces[1]]), [(0, 1, 1), (1, 1, 6)]),
        ("six faces, each a shell of its own", Part.makeCompound(box.Faces), [(0, 1, 1)] * 6),
        ("a shell", Part.makeCompound([box.Shells[0]]), [(0, 1, 6)]),
    ]
    if merge:  # one shape with all of it
        whole = [(name, shape, [tuple(map(sum, zip(*counts)))]) for name, shape, counts in whole]
    with tempfile.TemporaryDirectory() as folder:
        def through(name, shape):
            path = Path(folder) / (name.replace(" ", "_") + ".step")
            shape.exportStep(str(path))
            return insert(path)

        got, found = insert(IGES)
        check(f"the IGES box of six loose faces comes in as one shape{mode}", len(got) == 1 and got[0][3] == 6, got)
        check(f"the IGES box is as large as in the file{mode}", found == {0, 60, 50, 40}, found)
        for name, shape, where in loose:
            got, found = through(name, shape)
            check(f"{name} in a STEP file: one shape with all of it{mode}",
                  len(got) == 1 and got[0][1:5] == (0, 0, 0, len(shape.Edges)), got)
            check(f"{name}: at its place{mode}", found == where, found)
        for name, shape, counts in whole:
            got, _found = through(name, shape)
            check(f"{name}: the same shapes as before{mode}", [row[1:4] for row in got] == counts, got)
        Part.setStaticValue("write.iges.brep.mode", 1)  # solids stay solids: only IGES has faces outside a shell
        try:
            path = Path(folder) / "solid_and_face.igs"
            Part.makeCompound([other.Faces[1], box]).exportIges(str(path))
        finally:
            Part.setStaticValue("write.iges.brep.mode", 0)
        got, _found = insert(path)
        path = Path(folder) / "wire.igs"
        wire.exportIges(str(path))
        rows, _found = insert(path)
        check(f"a loose wire in an IGES file is one wire{mode}", [r[1:5] + r[6:] for r in rows] == [(0, 0, 0, 2, 1)], rows)
        if merge:
            check("a solid beside a loose face in an IGES file: one shape with both (merged)",
                  len(got) == 1 and got[0][1:4] == (1, 1, 7) and got[0][5] == 6000, got)
        else:
            check("a solid beside a loose face in an IGES file: the solid is there", (1, 1, 6) in [r[1:4] for r in got], got)
            print(f"[INFO] a solid beside a loose face, not merged: {got}")
        empty = Path(folder) / "empty.step"
        try:
            Part.makeCompound([]).exportStep(str(empty))
            got = insert(empty)[0] if empty.is_file() else []
        except Exception as exc:  # noqa: BLE001 - an empty shape may be refused by the export or the import
            got, _ = [], print(f"[INFO] empty compound: {exc}")
        check(f"an empty compound makes nothing{mode}", got == [], got)


had = MERGE in (PREFERENCES.GetBools() or ()), PREFERENCES.GetBool(MERGE, False)
try:
    main(False)
    main(True)
    with tempfile.TemporaryDirectory() as colour_folder:
        colours(colour_folder)
except Exception:  # noqa: BLE001
    check("the check ran to the end", False, traceback.format_exc()[-600:])
finally:
    if had[0]:
        PREFERENCES.SetBool(MERGE, had[1])
    else:
        PREFERENCES.RemBool(MERGE)
print("\n".join(FAILED))
print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
sys.stdout.flush()
