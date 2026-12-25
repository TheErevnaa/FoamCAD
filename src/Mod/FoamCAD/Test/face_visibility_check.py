# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.VISIBILITY.FACES, headless (PLAN-016 4.1, wave V6).

Real shapes through the real facade: the stored state, its refusals, that the
face colours are never touched, one undo step per hide or show, a topology
change clearing the faces, and save and reopen. The scene-graph half (the faces
leaving the render and the pick) is Test/face_hide_gui_check.py.

Run:  foamcadcmd Test/face_visibility_check.py   (Distribution/run_checks.py --filter face_visibility)
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

_spec = importlib.util.spec_from_file_location("solid_ft1_check_for_fv", str(Path(__file__).with_name("solid_ft1_check.py")))
_ft1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ft1)

from foamcad.cad import face_visibility as hidden  # noqa: E402

Env = _ft1.Env
_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return bool(condition)


def part(env, name, shape):
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = shape
    env.doc.recompute()
    return obj


def stored(obj):
    return list(getattr(obj, hidden.HIDDEN_FACES_PROPERTY, []))


def state() -> None:
    print("[1] Hide, show, colours, undo, topology, save and reopen")
    env = Env("fv_state")
    a = part(env, "A", Part.makeBox(20, 20, 20))
    b = part(env, "B", Part.makeBox(10, 10, 10))
    r = env.run("CAD.APPEARANCE.SET", objects=[a.Name], color="#ff0000", faces=[2, 3])
    colours = list(a.FoamCADFaceColors)
    check(r.succeeded and colours == ["2:#FF0000", "3:#FF0000"], "fixture: faces 2 and 3 are painted red: %s" % colours)

    r = env.run("CAD.VISIBILITY.FACES", targets=[{"object": "A", "faces": [2, 3]}])
    check(r.succeeded and stored(a) == [2, 3], "hide faces 2 and 3: %s %s" % (r.message, stored(a)))
    check(list(a.FoamCADFaceColors) == colours, "the face colours are untouched while hidden: %s" % list(a.FoamCADFaceColors))
    check(stored(b) == [] and not hasattr(b, hidden.HIDDEN_FACES_PROPERTY), "the other body is untouched")
    check(len(a.Shape.Faces) == 6 and abs(a.Shape.Volume - 8000) < 1e-6, "the geometry is unchanged (6 faces, volume %.3f)" % a.Shape.Volume)

    r = env.run("CAD.VISIBILITY.FACES", targets=[{"object": "A", "faces": [3, 5]}])
    check(r.succeeded and stored(a) == [2, 3, 5], "hiding adds to what is hidden: %s" % stored(a))
    r = env.run("CAD.VISIBILITY.FACES", visible=True, targets=[{"object": "A", "faces": [3]}])
    check(r.succeeded and stored(a) == [2, 5], "showing face 3 leaves 2 and 5: %s" % stored(a))

    env.doc.undo()
    check(stored(a) == [2, 3, 5], "undo of the show restores face 3 as hidden: %s" % stored(a))
    env.doc.redo()
    check(stored(a) == [2, 5], "redo shows it again: %s" % stored(a))

    r = env.run("CAD.VISIBILITY.FACES", visible=True, targets=[{"object": "A"}])
    check(r.succeeded and stored(a) == [], "show with no face numbers shows every face of the body: %s" % stored(a))
    check(list(a.FoamCADFaceColors) == colours, "show restores the face colours exactly: %s" % list(a.FoamCADFaceColors))
    env.doc.undo()
    check(stored(a) == [2, 5], "undo of Show all brings the hidden faces back: %s" % stored(a))
    env.doc.redo()
    check(stored(a) == [], "redo of Show all: %s" % stored(a))

    r = env.run("CAD.VISIBILITY.FACES", targets=[{"object": "A", "faces": [1]}, {"object": "B", "faces": [4, 6]}])
    check(r.succeeded and stored(a) == [1] and stored(b) == [4, 6], "several bodies in one call: A %s B %s" % (stored(a), stored(b)))
    env.doc.undo()
    check(stored(a) == [] and stored(b) == [], "one undo reverts every body of that call: A %s B %s" % (stored(a), stored(b)))
    env.doc.redo()
    check(stored(a) == [1] and stored(b) == [4, 6], "one redo hides them again: A %s B %s" % (stored(a), stored(b)))

    for label, params in (("a face past the count", dict(targets=[{"object": "A", "faces": [7]}])),
                          ("face zero", dict(targets=[{"object": "A", "faces": [0]}])),
                          ("a text face", dict(targets=[{"object": "A", "faces": ["Face1"]}])),
                          ("an empty list", dict(targets=[])),
                          ("an unknown key", dict(targets=[{"object": "A", "faces": [1], "colour": "red"}])),
                          ("an unknown object", dict(targets=[{"object": "Nope", "faces": [1]}])),
                          ("hiding with no face numbers", dict(targets=[{"object": "A"}])),
                          ("every face", dict(targets=[{"object": "B", "faces": [1, 2, 3, 4, 5, 6]}])),
                          ("a non-boolean visible", dict(visible="no", targets=[{"object": "A", "faces": [1]}]))):
        before = (stored(a), stored(b))
        r = env.run("CAD.VISIBILITY.FACES", quiet=True, **params)
        check(not r.succeeded and (stored(a), stored(b)) == before, "refused, state kept: %s -> %s" % (label, r.message[:90]))

    # another body in its place clears the faces (PLAN-038 F-10-3: a face that is still there keeps its state)
    from foamcad.cad import face_values

    said = []
    a.Shape = Part.makeBox(30, 20, 20)
    env.doc.recompute()
    check(stored(a) == [1], "a same-topology rebuild (a bigger box) keeps the hidden faces: %s" % stored(a))
    check(hidden.reconcile(a) == [], "reconcile finds nothing to clear on the same topology")
    with face_values.notes_to(said):
        a.Shape = Part.makeCylinder(5, 10)
        env.doc.recompute()
    check(stored(a) == [] and any("Face(s) 1 of 'A' were hidden" in text for text in said),
          "a body with none of the faces clears them and says which: %s now %s" % (said, stored(a)))
    r = env.run("CAD.VISIBILITY.FACES", targets=[{"object": "A", "faces": [2]}])
    check(r.succeeded and stored(a) == [2], "the new topology can hide its own faces: %s" % stored(a))
    a.Shape = Part.makeBox(5, 5, 5)
    env.doc.recompute()
    r = env.run("CAD.VISIBILITY.FACES", targets=[{"object": "A", "faces": [1]}])
    check(r.succeeded and stored(a) == [1], "a face of the body before is not hidden on the new one: %s" % stored(a))

    path = os.path.join(tempfile.mkdtemp(prefix="fv_"), "fv.FCStd")
    env.doc.saveAs(path)
    FoamApp.closeDocument(env.doc.Name)
    doc = FoamApp.openDocument(path)
    a2, b2 = doc.getObject("A"), doc.getObject("B")
    check(stored(a2) == [1] and stored(b2) == [4, 6],
          "save and reopen keep the hidden faces: A %s B %s" % (stored(a2), stored(b2)))
    check(hidden.reconcile(a2) == [] and hidden.reconcile(b2) == [], "the reopened bodies still match the topology the faces were hidden on")
    exported = os.path.join(os.path.dirname(path), "fv.step")
    Part.export([a2], exported)
    back = Part.read(exported)
    check(len(back.Faces) == len(a2.Shape.Faces), "export writes every face, hidden or not (%d of %d)" % (len(back.Faces), len(a2.Shape.Faces)))
    FoamApp.closeDocument(doc.Name)


def main() -> int:
    import traceback  # noqa: PLC0415

    try:
        state()
    except Exception:  # noqa: BLE001 - a crash is a failed check, with its traceback
        traceback.print_exc()
        check(False, "section state ran to the end")
    print("")
    print("FACE VISIBILITY CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    sys.stdout.flush()
    return 0 if not _failures else 1


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
