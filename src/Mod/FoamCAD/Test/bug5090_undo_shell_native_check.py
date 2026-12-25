# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5090: Undo and Redo of a shell edit bring back the shapes the step holds; nothing is computed again.

The body is a fuse of two boxes, shelled through the boolean tree and the opening (`OperandFuse`, `ShellOpening`) as
the P911 body is: the whole-body methods, which would do for boxes, are made to fail. The document's states are
recorded after every command, as the window's history observer does at each commit. The other half: whatever an undo
marked up to date still follows a later edit of what it is built from, and equals a model built from scratch.

Run:  foamcadcmd Test/bug5090_undo_shell_native_check.py
"""
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.cad import closed_shell, features  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade, history  # noqa: E402
from foamcad.revision import OperationJournal  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

BUILT = []  # names of the shell's Python features, each time one is computed


def counted(cls):
    execute = cls.execute

    def run(self, obj):
        BUILT.append(obj.Name)
        return execute(self, obj)
    cls.execute = run


counted(closed_shell.OperandFuse)
counted(closed_shell.ShellOpening)


@contextmanager
def tree_only():
    """The whole-body thickness and offset fail, as they do on the P911 body."""
    real, attempt = features._recompute, closed_shell._attempt

    def recompute(ctx, obj, *args, **kwargs):
        if obj.TypeId == "Part::Thickness":
            raise GeometryError("made to fail")
        return real(ctx, obj, *args, **kwargs)
    with mock.patch.object(features, "_recompute", recompute), \
            mock.patch.object(closed_shell, "_attempt", lambda obj, run: "made to fail" if (
                obj.TypeId == "Part::Offset" and obj.Source.Name == "Bar") else attempt(obj, run)):
        yield


class Model(Env):
    def __init__(self, name):
        super().__init__(name)
        self.doc.UndoMode = 1
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)

    def run(self, command_id, **params):
        result = super().run(command_id, **params)
        history.record_consistent_state(self.doc)
        return result

    def state(self):
        return {o.Name: (o.Shape, o.Visibility) for o in self.doc.Objects if hasattr(o, "Shape")}


def model(name, length=21.0, thickness=2.0):
    env = Model(name)
    env.box("A", 10, 20, 20)
    env.box("B", length, 20, 20, at=(9, 0, 0))
    env.run("CAD.BOOLEAN.FUSE", base="A", tools=["B"], name="Bar")
    bar = env.doc.getObject("Bar")
    top = next(i for i, f in enumerate(bar.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.999)
    with tree_only():
        result = env.run("CAD.SHELL", base="Bar", faces=[top], thickness=mm(thickness), name="Shell")
    check(result.succeeded and env.doc.getObject("Shell_Opening") is not None
          and any(isinstance(getattr(o, "Proxy", None), closed_shell.OperandFuse) for o in env.doc.Objects),
          f"{name}: the shell is made by the boolean tree and the opening")
    return env


def same(now, then):
    """Names whose shape is not the very same one (TShape, place), or whose visibility differs."""
    return sorted(n for n in set(now) | set(then) if n not in now or n not in then
                  or not now[n][0].isEqual(then[n][0]) or now[n][1] != then[n][1])


def step(env, command, then, label):
    BUILT.clear()
    result = env.run(command)
    touched = [o.Name for o in env.doc.Objects if "Touched" in o.State]
    check(result.succeeded and not BUILT, f"{label}: nothing of the shell is computed again ({sorted(set(BUILT))})")
    check(not same(env.state(), then) and not touched,
          f"{label}: every shape and visibility is the one the step holds ({same(env.state(), then)}, touched {touched})")


def thickness(env, value):
    result = env.run("CAD.FEATURE.SET", object="Shell", property="ShellThickness", value=mm(value))
    check(result.succeeded, f"ShellThickness {value:g} mm")
    return env.state()


print("[1] one edit, Undo and Redo")
env = model("Undo5090")
at2 = env.state()
at3 = thickness(env, 3)
undo = len(env.doc.UndoNames)
step(env, "DOC.HISTORY.UNDO", at2, "Undo")
check(len(env.doc.UndoNames) == undo - 1 and len(env.doc.RedoNames) == 1, "Undo takes one step off the undo list")
step(env, "DOC.HISTORY.REDO", at3, "Redo")
step(env, "DOC.HISTORY.UNDO", at2, "Undo again")

print("[2] an edit upstream after Undo rebuilds everything built from it")
BUILT.clear()
before = env.state()
check(env.run("CAD.FEATURE.SET", object="B", property="Length", value=mm(31)).succeeded, "box B 21 -> 31 mm")
kept = [n for n, (shape, _v) in env.state().items() if n not in ("A",) and shape.isEqual(before[n][0])]
twin = model("Twin5090", length=31.0)
for obj in twin.doc.Objects:
    if hasattr(obj, "Shape") and obj.Shape.Solids:
        mine = env.doc.getObject(obj.Name).Shape
        check(mine.isValid() and close(mine.Volume, obj.Shape.Volume, 1e-9) and len(mine.Faces) == len(obj.Shape.Faces),
              f"{obj.Name}: {mine.Volume:.6f} mm3, {len(mine.Faces)} faces, as built from scratch ({obj.Shape.Volume:.6f})")
print("    unchanged shapes: %s" % kept)
check("Shell_Opening" in BUILT and any("Inner" in n for n in BUILT), "the shell's fuse and opening were computed")

print("[3] more edits than the four states kept before, all undone and redone")
env = model("Many5090")
states = [env.state()] + [thickness(env, 2 + 0.25 * k) for k in range(1, 8)]
for k in range(6, -1, -1):
    step(env, "DOC.HISTORY.UNDO", states[k], f"Undo to {2 + 0.25 * k:g} mm")
for k in range(1, 8):
    step(env, "DOC.HISTORY.REDO", states[k], f"Redo to {2 + 0.25 * k:g} mm")

print("[4] the fused body, which the fuse of its offsets reads through a hidden link")
env = model("Hidden5090")
inner = next(o for o in env.doc.Objects if isinstance(getattr(o, "Proxy", None), closed_shell.OperandFuse))
check(env.doc.getObject("Bar") not in inner.OutList, "the link is not in OutList")
env.doc.Bar.Placement = FoamApp.Placement(V(5, 0, 0), FoamApp.Rotation())
env.doc.Bar.purgeTouched()
inner.touch()
left = history.purge_consistent_touched(env.doc)["left"]
check(inner.Name in left, f"it is not taken for up to date once that body moved (left: {left})")

finish("BUG-5090 UNDO SHELL CHECK")
