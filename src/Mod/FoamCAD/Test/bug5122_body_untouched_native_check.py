# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5122: an operation that is tried, refused or made never changes the body it was given.

OCCT's offset writes tolerances and curves into the very shape it gets, also when it fails: a refused Shell left the
user's body invalid, and it was saved that way. Each row compares the body's BREP text before and after, its numbers
to nine digits: a tolerance of 1e-7 that is written again differs in the last one. Of a shape's seven flags the third
is left out: "Checked" is OCCT's own note that a Boolean has looked at the shape, it says nothing about the geometry.

Run:  foamcadcmd Test/bug5122_body_untouched_native_check.py
"""
import faulthandler
import re
import sys
from pathlib import Path

faulthandler.dump_traceback_later(240, exit=True)  # a kernel call that never returns ends this check
sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, finish, mm  # noqa: E402

import Part  # noqa: E402


def rounded():
    box = Part.makeBox(40, 30, 20)
    return box.makeFillet(3, box.Edges)


def text(shape):
    brep = re.sub(r"(?m)^([01]{2})[01]([01]{4})\s*$", r"flags \1-\2", shape.exportBrepToString())
    return re.sub(r"-?\d+\.?\d*(?:e[-+]?\d+)?", lambda n: "%.9g" % float(n.group()), brep)


def row(name, body, call):
    before, valid = text(body), body.isValid()
    try:
        call(body)
        said = "made"
    except (AttributeError, TypeError) as exc:  # the kernel was not called at all: the row would show nothing
        return check(False, f"{name}: not a call of the kernel ({exc})")
    except Exception as exc:  # noqa: BLE001 - a refusal is as good: only the body counts here
        said = "refused, " + str(exc).split("\n", 1)[0][:60]
    same = text(body) == before
    check(same and body.isValid() == valid, f"{name} ({said}): body {'as it was' if same else 'CHANGED'}, "
                                            f"valid {valid} -> {body.isValid()}")


def face(body):
    return max((f for f in body.Faces if type(f.Surface).__name__ == "Plane"), key=lambda f: f.CenterOfMass.z)


BODIES = {"rounded box": rounded, "block": lambda: Part.makeBox(40, 30, 20), "cone": lambda: Part.makeCone(20, 5, 40),
          "tube": lambda: Part.makeCylinder(20, 30).cut(Part.makeCylinder(10, 30))}

print("[the kernel's own calls]")
for value in (.5, -1):
    for n in range(26):
        row(f"rounded box: thickness {value}, Face{n + 1} open", rounded(), lambda b: b.makeThickness([b.Faces[n]], value, 1e-3))
        row(f"rounded box: offsetFaces {value}, Face{n + 1}", rounded(), lambda b: b.Solids[0].offsetFaces([b.Faces[n]], value))
for name, make in BODIES.items():
    for value in (-1, .5, -12):
        for join in (0, 2):
            row(f"{name}: thickness {value}, join {join}", make(),
                lambda b, v=value, j=join: b.makeThickness([face(b)], v, 1e-3, False, False, 0, j))
        row(f"{name}: offset {value}", make(), lambda b, v=value: b.makeOffsetShape(v, 1e-3))
        row(f"{name}: offset of one face {value}, filled", make(),
            lambda b, v=value: face(b).makeOffsetShape(v, 1e-3, fill=True))
        row(f"{name}: offsetFaces {value}", make(), lambda b, v=value: b.Solids[0].offsetFaces([face(b)], v))
        row(f"{name}: offsetFaces {value}, as a table", make(),
            lambda b, v=value: b.Solids[0].offsetFaces({face(b): float(v)}))
    for size in (.5, 14):
        row(f"{name}: fillet {size}", make(), lambda b, s=size: b.makeFillet(s, face(b).Edges))
        row(f"{name}: chamfer {size}", make(), lambda b, s=size: b.makeChamfer(s, face(b).Edges))
        row(f"{name}: offset of a face's outline {size}", make(), lambda b, s=size: face(b).makeOffset2D(s))
    for angle in (3, 80):
        row(f"{name}: draft {angle}", make(), lambda b, a=angle: b.makeDraft(
            [f for f in b.Faces if abs(f.normalAt(0, 0).z) < .5], V(0, 0, 1), a, V(0, 0, 0), V(0, 0, 1)))
    row(f"{name}: remove a face", make(), lambda b: b.defeaturing([face(b)]))
    row(f"{name}: refined", make(), lambda b: b.removeSplitter())

print("[the commands]")
COMMANDS = (("CAD.SHELL", dict(thickness=mm(.5), inward=False)), ("CAD.SHELL", dict(thickness=mm(1))),
            ("DIRECT.SHELL", dict(thickness=mm(.5), inward=False)), ("DIRECT.SHELL", dict(thickness=mm(1))),
            ("CAD.SURFACE.THICKEN", dict(thickness=mm(1))), ("DIRECT.OFFSET.FACE", dict(distance=mm(.5))),
            ("DIRECT.OFFSET.FACE", dict(distance=mm(-15))))
for command, params in COMMANDS:
    for label, pick in (("a corner", lambda s: 26), ("the top", lambda s: next(i for i, f in enumerate(s.Faces, 1) if f.isSame(face(s))))):
        env = Env("Untouched")
        base = env.doc.addObject("Part::Feature", "Base")
        base.Shape = rounded()
        env.doc.recompute()
        before = text(base.Shape)
        result = env.run(command, quiet=True, base="Base", faces=[pick(base.Shape)], **params)
        same = text(base.Shape) == before
        shown = {k: getattr(v, "value", v) for k, v in params.items()}
        check(same and base.Shape.isValid(), f"{command} {shown} on {label} ({result.status.name}): body "
                                             f"{'as it was' if same else 'CHANGED'}, valid {base.Shape.isValid()}")

faulthandler.cancel_dump_traceback_later()
finish("BUG-5122 BODY UNTOUCHED CHECK")
