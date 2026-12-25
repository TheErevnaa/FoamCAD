# SPDX-License-Identifier: LGPL-2.1-or-later
"""A saved selection tells its faces, and holds the same faces after an edit (F-11-23).

Run: Distribution/run_checks.py --filter p38_saved_selection_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, is_main, mm, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent import persistence as history  # noqa: E402
from foamcad.revision import persistence  # noqa: E402
from Gui.panel import region_refs  # noqa: E402

BOX = Part.makeBox(100, 60, 40)


class Saved(Model):
    def __init__(self, shape=BOX):
        super().__init__("Saved")
        self.feature("Block", shape)

    def save(self, name="ends", wanted=lambda c, f: abs(c.x - 100) < 1e-6 or abs(c.x) < 1e-6, **params):
        params.setdefault("members", self.faces("Block", wanted))
        self.must("SEM.SELECTION.SAVE", name=name, **params)

    def at(self, name="ends"):
        """Where the faces are that the row under Selection Sets selects in the view."""
        rows = {row["display_name"]: row for row in self.facade.selection_sets()}
        places = []
        for ref in region_refs(rows[name]):
            body, face = ref.split(".")
            obj = self.doc.getObject(body)
            faces = obj.Shape.Faces if obj else []
            index = int(face[4:]) - 1
            places.append((body, round(faces[index].CenterOfMass.x, 3)) if index < len(faces) else (ref, "no such face"))
        return sorted(places)


def told():
    """the row has the faces"""
    case = Saved()
    case.save()
    check("the row selects the two faces", case.at() == [("Block", 0), ("Block", 100)], case.at())
    row = case.facade.selection_sets()[0]
    check("as many as the row says", row["member_count"] == len(region_refs(row)), row)


def edited(named=False):
    """an edit that numbers the faces anew"""
    case = Saved()
    if named:
        case.must("SEM.SURFACE.CREATE", name="top", role="wall", members=case.faces("Block", lambda c, f: c.z > 39))
    case.save()
    before = case.doc.Block.Shape
    result = case.run("DIRECT.PULL.PLANAR", base="Block",
                      faces=[i for i, f in enumerate(before.Faces, 1) if abs(f.CenterOfMass.x) < 1e-6], distance=mm(10))
    check("control: pulled", result.succeeded or result.needs_review, result.message)
    where = [x for _b, x in case.at()]
    check("both ends are still selected", where == [-10, 100], case.at())
    shown = {b for b, _x in case.at()}
    check("on the body in view", all(case.doc.getObject(b).Visibility or len(case.doc.Objects) == 1 for b in shown), shown)
    case.must("DOC.HISTORY.UNDO")
    check("undone: where they were", case.at() == [("Block", 0), ("Block", 100)], case.at())
    case.must("DOC.HISTORY.REDO")
    check("redone: at the pulled ends", [x for _b, x in case.at()] == [-10, 100], case.at())


def edited_with_names():
    """the same with a named region in the model"""
    edited(True)


def renumbered():
    """a hole that takes one number away and gives others"""
    case = Saved(BOX.cut(Part.makeBox(10, 60, 10)))
    case.save(wanted=lambda c, f: abs(c.x - 100) < 1e-6)
    tool = case.feature("Tool", Part.makeCylinder(5, 100, V(50, 30, -10)))
    case.must("CAD.BOOLEAN.CUT", base="Block", tool=tool.Name)
    got = case.at()
    check("the face at the end is selected on the result", len(got) == 1 and got[0][1] == 100 and got[0][0] != "Block", got)


def gone():
    """a face that goes away: the new face at the cut is proposed for it, with a word"""
    case = Saved()
    case.save()
    tool = case.feature("Tool", Part.makeBox(20, 60, 40, V(90, 0, 0)))
    result = case.run("CAD.BOOLEAN.CUT", base="Block", tool=tool.Name)
    check("cut", result.succeeded, result.message)
    got = case.at()
    check("the face that is left stays selected, on the result", ("Cut", 0) in got and "Block" not in dict(got), got)
    check("a warning names the set", any("ends" in str(w) for w in result.warnings), result.warnings)


def reopened():
    """saved and opened again"""
    case = Saved()
    case.save()
    path = os.path.join(tempfile.mkdtemp(), "saved.foamcad")
    history.save_to_document(case.facade)
    case.doc.saveAs(path)
    case.close()
    saved = persistence.load_from_document(FoamApp.openDocument(path)).selections.selections
    check("the set and its two faces are there", list(saved) == ["ends"] and len(saved["ends"].members) == 2, saved)


if is_main("p38_saved_selection_check"):
    watchdog(400)
    code = finish(told, edited, edited_with_names, renumbered, gone, reopened)
    sys.stdout.flush()
    os._exit(code)
