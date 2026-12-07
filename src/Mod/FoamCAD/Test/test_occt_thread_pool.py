# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-250 / BUG-2461: parallel OCCT booleans and checks run on a bounded thread pool, sized once before the first
boolean or check, whichever entry point runs first (element Boolean, either Part::Boolean constructor, isValid).

Source-level guard (the timing itself is the native benchmark named in the register row)."""
import re
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[3] / "Mod" / "Part" / "App"


def _read(name):
    return (APP / name).read_text(encoding="utf-8", errors="replace")


class OcctThreadPoolTests(unittest.TestCase):
    def setUp(self):
        self.helper = _read("FCBRepAlgoAPI_BooleanOperation.cpp")
        self.expansion = _read("TopoShapeExpansion.cpp")

    def _body(self, signature):
        body = self.helper[self.helper.index(signature):]
        return body[:body.index("\n}\n") + 2]

    def test_the_pool_is_bounded_before_occt_threads_are_enabled(self):
        body = self._body("void FCBRepAlgoAPIHelper::boundThreadPool()")
        self.assertLess(body.index("OSD_ThreadPool::DefaultPool(threads)"),
                        body.index("OSD_Parallel::SetUseOcctThreads(Standard_True)"))
        self.assertNotIn("SetUseOcctThreads", self.expansion)  # nobody enables OCCT threads around the bound

    def test_the_bound_is_sized_once_with_an_override_and_a_cap(self):
        body = self._body("void FCBRepAlgoAPIHelper::boundThreadPool()")
        self.assertIn("std::call_once", body)
        self.assertIn("FOAMCAD_OCCT_THREADS", body)
        self.assertRegex(body, r"std::min\([^;]*,\s*8\)")
        self.assertIsNotNone(re.search(r"#include <OSD_ThreadPool.hxx>", self.helper))

    def test_every_entry_point_bounds_the_pool_first(self):
        element = self.expansion[self.expansion.index("mk->SetRunParallel(Standard_True);"):]
        self.assertLess(element.index("FCBRepAlgoAPIHelper::boundThreadPool();"), element.index("mk->Build"))
        default = self._body("FCBRepAlgoAPI_BooleanOperation::FCBRepAlgoAPI_BooleanOperation()\n")
        operands = self._body("FCBRepAlgoAPI_BooleanOperation::FCBRepAlgoAPI_BooleanOperation(\n")
        check = self._body("bool FCBRepAlgoAPIHelper::isValid(const TopoDS_Shape& shape)\n")
        for name, body in (("default constructor", default), ("2-arg constructor (BUG-2461)", operands),
                           ("isValid", check)):
            self.assertIn("boundThreadPool();", body, name)


if __name__ == "__main__":
    unittest.main()
