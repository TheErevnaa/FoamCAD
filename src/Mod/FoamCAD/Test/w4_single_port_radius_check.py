# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2160: one selected bore must not cut another port across an internal cavity.

Oracle: a 120 mm cube minus a radius-15 spherical plenum and radius-4 ports
of lengths 60, 60, 60, 40. Grow only the +X port to radius 5. Closed-form
port/sphere intersection volume is independent of the editing code.
Route: STEP round-trip fixture setup, then headless facade and native read-back.
"""
import math
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, finish, mm
import FoamApp
import Part


def port(radius, length):
    return math.pi * radius ** 2 * length - 2 * math.pi / 3 * (15 ** 3 - (15 ** 2 - radius ** 2) ** 1.5)


env = Env('SinglePortRadius')
env.doc.UndoMode = 1
shape = Part.makeBox(120, 120, 120, V(-60, -60, -60)).cut(Part.makeSphere(15))
for axis, length in ((V(1, 0, 0), 60), (V(-1, 0, 0), 60), (V(0, 1, 0), 60), (V(0, 0, 1), 40)):
    shape = shape.cut(Part.makeCylinder(4, length, V(0, 0, 0), axis))
with tempfile.TemporaryDirectory() as temporary:
    path = str(Path(temporary) / 'manifold.step')
    Part.Shape.exportStep(shape.removeSplitter(), path)
    base = env.doc.addObject('Part::Feature', 'Manifold')
    base.Shape = Part.read(path)
env.doc.recompute()
before = base.Shape.copy()
expected_before = 120 ** 3 - 4 * math.pi * 15 ** 3 / 3 - sum(port(4, l) for l in (60, 60, 60, 40))
expected = expected_before - (port(5, 60) - port(4, 60))
check(abs(before.Volume - expected_before) < 0.02, f'imported fixture volume {before.Volume:.6f} == {expected_before:.6f}')
index = next(i for i, face in enumerate(before.Faces, 1)
             if type(face.Surface).__name__ == 'Cylinder' and abs(face.Surface.Radius - 4) < 1e-6
             and abs(abs(face.Surface.Axis.x) - 1) < 1e-9 and face.BoundBox.XMax > 59)
undo = env.doc.UndoCount
result = env.run('DIRECT.PULL.CYLINDRICAL', base=base.Name, faces=[index], distance=mm(1), maintain_relations=False)
check(result.succeeded, 'single-port radius edit commits: ' + result.message)
if result.succeeded:
    edited = env.last(result)
    changed = edited.Shape
    check(changed.isValid() and len(changed.Solids) == 1, 'one valid solid')
    check(abs(changed.Volume - expected) < 0.03, f'single-port closed form: {changed.Volume:.6f} == {expected:.6f}')
    cylinders = [f for f in changed.Faces if type(f.Surface).__name__ == 'Cylinder']
    radii = sorted(round(f.Surface.Radius, 6) for f in cylinders)
    check(radii == [4.0, 4.0, 4.0, 5.0], f'only the picked port changes: radii {radii}')
    check(all(f.BoundBox.XMin > 0 for f in cylinders if abs(f.Surface.Radius - 5) < 1e-6),
          'no radius-5 segment on the unselected negative-X port')
    check(env.doc.UndoCount == undo + 1, 'one undo step')
    name = edited.Name
    env.doc.undo()
    check(env.doc.getObject(name) is None and abs(base.Shape.Volume - before.Volume) < 1e-6,
          'undo removes edit and preserves original geometry')
    env.doc.redo()
    check(abs(env.doc.getObject(name).Shape.Volume - expected) < 0.03, 'redo restores the single-port closed form')
FoamApp.closeDocument(env.doc.Name)
finish('w4_single_port_radius')
