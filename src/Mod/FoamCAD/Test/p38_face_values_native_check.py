# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-3 (FoamCADCmd): a face's own colour and its hidden state stay with that face when the source is
edited and never go to another face. Also: two bodies with different labels stay two patches in an STL file."""
import os
import sys
import tempfile
import threading
import traceback
from uuid import uuid4

threading.Timer(170, lambda: os._exit(9)).start()
import FoamApp

sys.modules["__main__"].App = FoamApp
from foamcad.agent.discovery import register_families
from foamcad.cad import appearance_style as style, face_visibility
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Actor, Command, Facade, Source
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable

V = FoamApp.Vector
LINES = []


def check(label, ok, detail=""):
    LINES.append(("[PASS] " if ok else "[FAIL] ") + label + (" -- " + ascii(detail) if detail != "" else ""))


def main():
    doc = FoamApp.newDocument("Face38")
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_families(facade)

    def run(op, **params):
        r = facade.execute(Command(op, Actor.USER, Source.API, facade.head, uuid4().hex, params))
        if not r.succeeded:
            raise RuntimeError("%s: %s" % (op, r.message))
        return r

    def cut(name, x, y, tool):
        base, t = doc.addObject("Part::Box", name + "B"), doc.addObject(tool, name + "T")
        base.Length = base.Width = base.Height = 40
        if tool == "Part::Box":
            t.Length = t.Width = 10
        else:
            t.Radius = 5
        t.Height = 60
        t.Placement.Base = V(x, y, -10)
        c = doc.addObject("Part::Cut", name)
        c.Base, c.Tool = base, t
        doc.recompute()
        return c, t

    def top(o):
        return [i for i, f in enumerate(o.Shape.Faces, 1)
                if abs(f.CenterOfMass.z - 40) < 1e-6 and f.BoundBox.ZLength < 1e-6]

    def painted(o):
        return sorted(style.decode_face_colours(getattr(o, "FoamCADFaceColors", None)))

    def hidden(o):
        return sorted(int(k) for k in getattr(o, "FoamCADHiddenFaces", ()) or ())

    def change(fn):
        doc.openTransaction("edit")
        fn()
        doc.recompute()
        doc.commitTransaction()

    def to(t, x, y):
        return lambda: setattr(t, "Placement", FoamApp.Placement(V(x, y, -10), FoamApp.Rotation()))

    def on_top(label, o):
        check(label, painted(o) == top(o), "painted %s, top %s" % (painted(o), top(o)))

    c, t = cut("Holed", 20, 20, "Part::Cylinder")
    run("CAD.APPEARANCE.SET", objects=["Holed"], faces=top(c), color="#ff0000")
    change(lambda: setattr(t, "Radius", 8))
    on_top("control: a wider hole leaves the colour on the top", c)
    change(to(t, 100, 20))
    on_top("the hole goes: the colour stays on the top", c)
    doc.undo()
    doc.recompute()
    on_top("control: undo has the colour on the top", c)
    change(to(t, 0, 20))
    on_top("a notch in the side: the colour stays on the top", c)
    change(to(t, 20, 20))
    on_top("the hole is back: the colour is on the top", c)
    c, t = cut("Groove", 15, -5, "Part::Box")
    run("CAD.APPEARANCE.SET", objects=["Groove"], faces=top(c), color="#ff0000")
    change(lambda: setattr(t, "Width", 60))
    check("a groove splits the top: both pieces have the colour", painted(c) == top(c) and len(top(c)) == 2,
          "painted %s, top %s" % (painted(c), top(c)))
    c, t = cut("Corner", -5, -5, "Part::Box")
    run("CAD.VISIBILITY.FACES", targets=[{"object": "Corner", "faces": top(c)}], visible=False)
    check("control: the top is hidden", hidden(c) == top(c), (hidden(c), top(c)))
    change(to(t, 35, -5))
    face_visibility.reconcile(c)  # as the window does after a change
    check("the cut moves to another corner: no other face is hidden", hidden(c) in ([], top(c)),
          "hidden %s, top %s" % (hidden(c), top(c)))

    b = doc.addObject("Part::Box", "Plain")
    b.Length = b.Width = b.Height = 40
    doc.recompute()
    run("CAD.APPEARANCE.SET", objects=["Plain"], faces=top(b), color="#ff0000")
    change(lambda: setattr(b, "Length", 60))
    on_top("a box made longer keeps the red top", b)
    change(lambda: setattr(b, "Placement", FoamApp.Placement(V(5, 0, 0), FoamApp.Rotation(V(0, 0, 1), 30))))
    on_top("a box moved and turned keeps the red top", b)

    # a face that is gone: said once, and no other face is red
    from foamcad.cad import face_values
    c, t = cut("Lost", 100, 20, "Part::Cylinder")
    change(to(t, 20, 20))
    wall = [i for i, f in enumerate(c.Shape.Faces, 1) if "Cylinder" in str(f.Surface)]
    run("CAD.APPEARANCE.SET", objects=["Lost"], faces=wall, color="#ff0000")
    said = []
    with face_values.notes_to(said):
        change(to(t, 100, 20))
    check("the coloured wall of a hole that goes: no face is red, and it is said", painted(c) == [] and len(said) == 1,
          (painted(c), said))
    doc.undo()
    check("undo: the wall is red again", painted(c) == wall, (painted(c), wall))

    # without an element map a number is no name: a face of a box never becomes one of the cylinder in its place
    import Part
    raw = doc.addObject("Part::Feature", "Raw")
    raw.Shape = Part.makeBox(20, 20, 20)
    run("CAD.APPEARANCE.SET", objects=["Raw"], faces=[2, 3], color="#ff0000")
    with face_values.notes_to(said):
        raw.Shape = Part.makeCylinder(8, 20)
    check("another body in its place: no face is red", painted(raw) == [], painted(raw))

    # many faces: following is not slower than the edit
    import time
    plate = doc.addObject("Part::Box", "Plate")
    plate.Length = plate.Width = 400
    plate.Height = 40
    pins = doc.addObject("Part::Compound", "Pins")
    row = []
    for i in range(400):
        pin = doc.addObject("Part::Cylinder", "Pin%d" % i)
        pin.Radius, pin.Height = 5, 60
        pin.Placement.Base = V(10 + 20 * (i % 20), 10 + 20 * (i // 20), -10)
        row.append(pin)
    pins.Links = row
    c = doc.addObject("Part::Cut", "Sieve")
    c.Base, c.Tool = plate, pins
    doc.recompute()
    run("CAD.APPEARANCE.SET", objects=["Sieve"], faces=list(range(1, len(c.Shape.Faces) + 1)), color="#ff0000")
    spent = []
    real = face_values.follow
    face_values.follow = lambda *a: (spent.append(time.perf_counter()), real(*a), spent.append(time.perf_counter()))
    change(to(row[3], 1000, 0))
    face_values.follow = real
    check("a plate of 400 holes loses one: all its faces are still red, in under 2 s",
          len(painted(c)) == len(c.Shape.Faces) == 405 and spent[1] - spent[0] < 2,
          "%d of %d, %.2f s" % (len(painted(c)), len(c.Shape.Faces), spent[1] - spent[0]))

    for name, label, x in (("S1", "Öl", 0), ("S2", "Äl", 100)):
        o = doc.addObject("Part::Box", name)
        o.Label = label
        o.Placement.Base = V(x, 0, 0)
    doc.recompute()
    r = run("DOC.EXPORT.STL", path=os.path.join(tempfile.mkdtemp(prefix="p38-stl-"), "two.stl"), objects=["S1", "S2"])
    got = next(a.payload["patches"] for a in r.artifacts if a.kind == "export")
    check("bodies labelled Öl and Äl are two patches in the STL file", sorted(got.values()) == [12, 12], got)


try:
    main()
except Exception:
    check("runs to its end", False, traceback.format_exc()[-700:])
bad = sum(line.startswith("[FAIL]") for line in LINES)
sys.__stdout__.write("\n=====OUT\n%s\nP38 FACE VALUES: %d pass, %d fail\n=====END\n"
                     % ("\n".join(LINES), len(LINES) - bad, bad))
sys.__stdout__.flush()
os._exit(1 if bad else 0)
