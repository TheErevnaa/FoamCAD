# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038: a wall thickness typed or driven by a formula in the property editor moves the wall (closed and open shell).

It was only shown: the wall is made by offsets that CAD.FEATURE.SET sets, and a formula or a typed value left them as
they were. Run: Distribution/run_checks.py --filter p38_shell_thickness_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p38_l25_env import Model, check, finish, is_main, mm, watchdog  # noqa: E402

import FoamApp  # noqa: E402


def wall_volume(opened, wall):
    inner = 20 - 2 * wall
    return 20 ** 3 - inner * inner * (20 - wall if opened else inner)


def scene(opened):
    model = Model("Open" if opened else "Closed")
    doc = model.doc
    doc.UndoMode = 1
    model.must("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(20), width=mm(20), height=mm(20))
    model.must("CAD.SHELL", base="Block", faces=[6] if opened else [], thickness=mm(2), name="Wall")
    if not hasattr(doc.Wall, "ShellOffsets"):  # Part::Thickness: its Value is the wall itself
        print("%s: %s has no offsets of its own" % (doc.Name, doc.Wall.TypeId))
        return
    sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
    sheet.set("A1", "3 mm")
    sheet.setAlias("A1", "wall")
    doc.recompute()
    label = "open" if opened else "closed"

    def step(name, wall, act):
        doc.openTransaction(name)
        act()
        doc.recompute()
        doc.commitTransaction()
        is_wall(name, wall)

    def is_wall(name, wall):
        found, shell = doc.getObject("Wall").Shape.Volume, doc.getObject("Wall")
        check("%s shell, %s: the wall is %g mm" % (label, name, wall), abs(found - wall_volume(opened, wall)) < 1e-3
              and abs(shell.ShellThickness.Value - wall) < 1e-9 and shell.isValid(),
              (found, wall_volume(opened, wall), str(shell.ShellThickness), shell.State))

    is_wall("control, as made", 2)
    step("typed", 2.5, lambda: setattr(doc.Wall, "ShellThickness", 2.5))
    step("a formula", 3, lambda: doc.Wall.setExpression("ShellThickness", "Sheet.wall"))
    step("its cell changed", 4, lambda: sheet.set("A1", "4 mm"))
    doc.undo()
    doc.recompute()
    is_wall("that undone", 3)
    doc.redo()
    doc.recompute()
    is_wall("and redone", 4)
    path = os.path.join(tempfile.mkdtemp(), "wall.foamcad")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    is_wall("saved and opened", 4)
    check("%s shell: opening changes nothing" % label, not [o.Name for o in doc.Objects if "Touched" in o.State])
    step("cell changed after opening", 1.5, lambda: doc.Sheet.set("A1", "1.5 mm"))
    step("formula taken off", 1.5, lambda: doc.Wall.setExpression("ShellThickness", None))
    model = Model(document=doc)
    result = model.run("CAD.FEATURE.SET", object="Wall", property="ShellThickness", value=mm(2))
    check("%s shell, control: CAD.FEATURE.SET works" % label, result.succeeded, result.message)
    is_wall("control, CAD.FEATURE.SET", 2)
    FoamApp.closeDocument(doc.Name)


def closed():
    """A closed shell."""
    scene(False)


def opened():
    """An open shell; it has offsets of its own when Part's Thickness fails, as here."""
    from foamcad.cad import features

    recompute = features._recompute

    def no_thickness(ctx, obj, *args, **kwargs):
        if obj.TypeId == "Part::Thickness":
            raise features.GeometryError("made to fail")
        return recompute(ctx, obj, *args, **kwargs)

    features._recompute = no_thickness
    try:
        scene(True)
    finally:
        features._recompute = recompute


if is_main("p38_shell_thickness_check"):
    watchdog(120)
    code = finish(closed, opened)
    sys.stdout.flush()
    os._exit(code)
