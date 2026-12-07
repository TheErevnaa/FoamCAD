# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3592 (and the DOF readout of BUG-3620/3785): a closing line with a typed length/angle lost its corner ties.

finish() adds the typed-value constraints first, then diagnoses the automatic coincidences against them. Headless
(build e6aba94bbe, a closing line with typed length + angle, then both end coincidences) the solver blames the typed
Distance, which is already in the sketch, so stock threw and added no automatic constraint at all: both corners of the
closing line stayed untied and a later dimension edit opened the outline. removeRedundantAutoConstraints() now drops
the blamed typed value of this finish() (it only repeats what the connections fix) and keeps the connections; when a
connection itself is blamed, the typed values are tried first. Source guard: the handler is Sketcher C++, not
reachable from plain CPython.
"""
import re
import unittest
from pathlib import Path

_SOURCE = Path(__file__).resolve().parents[2] / "Sketcher" / "Gui" / "DrawSketchDefaultHandler.h"


class TypedClosingLineKeepsTies(unittest.TestCase):
    def setUp(self):
        self.text = _SOURCE.read_text(encoding="utf-8")
        self.body = self.text.split("void removeRedundantAutoConstraints()", 1)[1].split(
            "void diagnoseWithAutoConstraints()", 1)[0]

    def test_typed_values_are_marked_before_widget_constraints(self):
        finish = self.text.split("bool finish()", 1)[1].split("return handleContinuousMode();", 1)[0]
        mark = finish.index("typedConstraintsStart = getSketchObject()->Constraints.getSize();")
        self.assertLess(mark, finish.index("beforeCreateAutoConstraints();"))
        self.assertGreaterEqual(finish.count("typedConstraintsStart = -1;"), 2)  # cleared on success and on error

    def test_blamed_typed_value_is_dropped_not_the_connections(self):
        self.assertRegex(self.body, r"if \(blamedSketch >= 0 && isTypedConstraint\(blamedSketch\)\)\s*\{\s*"
                                    r"dropTypedConstraint\(blamedSketch\);")

    def test_only_an_older_constraint_still_stops_the_auto_constraints(self):
        older = self.body.split("else if (blamedSketch >= 0) {", 1)[1].split("else if (blamedAuto >= 0)", 1)[0]
        self.assertIn("The sketch already has a redundant constraint", older)

    def test_blamed_connection_tries_typed_values_first(self):
        self.assertIn("isConnection(*AutoConstraints[blamedAuto])", self.body)
        self.assertIn("dropTypedConstraintForConnection(blamedAuto, diagnose)", self.body)
        helper = self.text.split("bool dropTypedConstraintForConnection(", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("sketchobject->addConstraint(std::move(copy));", helper)  # put back when it did not help

    def test_one_blame_at_a_time_with_a_fresh_diagnose(self):
        self.assertTrue(re.search(r"for \(int guard = 0; sketchobject->getLastHasRedundancies\(\) && guard < 64;",
                                  self.body))
        loop = self.body.split("for (int guard = 0;", 1)[1].split("// This can happen if OVP", 1)[0]
        self.assertTrue(loop.rstrip().endswith("diagnose();\n        }") or "diagnose();\n        }" in loop)

    def test_connection_types(self):
        helper = self.text.split("static bool isConnection(", 1)[1].split("}", 1)[0]
        self.assertIn("Sketcher::Coincident", helper)
        self.assertIn("Sketcher::PointOnObject", helper)

    def test_file_keeps_crlf(self):
        raw = _SOURCE.read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))


if __name__ == "__main__":
    unittest.main()
