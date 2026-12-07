# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3603 native check (FoamCADCmd): a dimension value that over-constrains the sketch is refused as
"would be over-constrained", not as "Invalid constraint index: N" (replay R708: a radius typed as 18 on a circle
whose diameter is 15).

The sketch's diagnosis calls the new radius redundant (the diameter already fixes it); a value that disagrees
cannot be solved, so solve() fails and setDatum returned -1, the code for a bad index.
Run:  FoamCADCmd Test/bug3603_setdatum_overconstrained_check.py
"""
import FoamApp
import Part
import Sketcher
from _bugfix_env import check, finish  # noqa: E402,I001


def _refusal(sketch, index, value):
    try:
        sketch.setDatum(index, FoamApp.Units.Quantity(f"{value} mm"))
    except Exception as exc:  # noqa: BLE001 - the message is what is checked
        return str(exc)
    return None


def main():
    V = FoamApp.Vector
    doc = FoamApp.newDocument("bug3603")
    sk = doc.addObject("Sketcher::SketchObject", "Sketch")
    sk.addGeometry(Part.Circle(V(47.5, 0, 0), V(0, 0, 1), 7.5), False)
    sk.addConstraint(Sketcher.Constraint("DistanceX", -1, 1, 0, 3, 47.5))
    sk.addConstraint(Sketcher.Constraint("PointOnObject", 0, 3, -1))
    sk.addConstraint(Sketcher.Constraint("Diameter", 0, 15.0))
    doc.recompute()
    check(sk.solve() == 0, "the circle sketch solves (fully constrained)")

    check(_refusal(sk, 2, 16.0) is None, "a free value (diameter 16) is still accepted")
    check(_refusal(sk, 2, 15.0) is None, "and put back to 15")

    sk.addConstraint(Sketcher.Constraint("Radius", 0, 7.5))  # index 3, as in R708
    message = _refusal(sk, 3, 18.0)
    check(message is not None, f"radius 18 on the diameter-15 circle is refused ({message!r})")
    check(message is not None and "would be over-constrained" in message,
          "the refusal says the sketch would be over-constrained")
    check(message is not None and "Invalid constraint index" not in message,
          "the refusal does not call index 3 invalid")
    check(abs(sk.Constraints[3].Value - 7.5) < 1e-9, f"the radius keeps 7.5 ({sk.Constraints[3].Value})")

    message = _refusal(sk, 9, 5.0)
    check(message is not None and "Invalid constraint index: 9" in message,
          f"a constraint index that does not exist is still 'Invalid constraint index' ({message!r})")
    FoamApp.closeDocument(doc.Name)
    finish("BUG3603")


main()
