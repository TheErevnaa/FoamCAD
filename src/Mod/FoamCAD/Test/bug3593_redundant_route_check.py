# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3593 native check (FoamCADCmd): drawing with auto-constraints in a sketch that already holds a redundancy
showed "Redundant constraint is not an autoconstraint ... Please report!".

Replay R708 could not build the redundant sketch (the facade rolls a redundant constraint back, the GUI tool removes
it). This check shows the state is still reachable (a script's addConstraint, a stock constraint command with
auto-remove-redundant off), and that the Sketcher GUI module that throws on it now carries the plain message and no
developer text.
Run:  FoamCADCmd Test/bug3593_redundant_route_check.py
"""
import glob
import os

import FoamApp
import Part
import Sketcher
from _bugfix_env import check, finish  # noqa: E402,I001


def main():
    V = FoamApp.Vector
    doc = FoamApp.newDocument("bug3593")
    sk = doc.addObject("Sketcher::SketchObject", "Sketch")
    sk.addGeometry(Part.LineSegment(V(0, 0, 0), V(10, 1, 0)), False)
    sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 0))  # what a stock command adds with auto-remove off
    doc.recompute()
    sk.solve()
    check(len(sk.Constraints) == 2, "a sketch can still hold two horizontal constraints on one line")
    check(bool(sk.RedundantConstraints), f"and the solver calls one redundant ({list(sk.RedundantConstraints)})")
    FoamApp.closeDocument(doc.Name)

    found = glob.glob(os.path.join(FoamApp.getHomePath(), "Mod", "Sketcher", "SketcherGui*.pyd")) + glob.glob(
        os.path.join(FoamApp.getHomePath(), "Mod", "Sketcher", "SketcherGui*.so"))
    check(bool(found), f"the Sketcher GUI module is in the build ({found})")
    if found:
        data = open(found[0], "rb").read()
        check(b"not an autoconstraint" not in data and b"Please report" not in data,
              "the module has no 'not an autoconstraint ... Please report!' text")
        check(b"The sketch already has a redundant constraint" in data,
              "it carries the plain message for drawing in a sketch that already has a redundancy")
    finish("BUG3593")


main()
