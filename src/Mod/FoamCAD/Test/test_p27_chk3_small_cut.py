# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 CHK3: a cut that removes less than 1e-4 of a large body is a cut, not "does not overlap" (BUG-4001).

offload_heal_pavilion_check: CAD.BOOLEAN.CUT of a 400 mm box at a corner of the vents50 pavilion shell was refused
"Tool does not overlap", since the BUG-3725 rule judged the removed volume against 1e-4 of the whole body. Plain
stand-ins; runs without FoamCAD.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from foamcad.cad import handlers as cad_handlers  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _topology(faces, edges):
    return SimpleNamespace(Faces=[1] * faces, Edges=[1] * edges)


class SmallCut4001(unittest.TestCase):
    BODY = 1.0e9  # mm3, a large shell

    def test_small_real_cut_passes(self):
        removed = self.BODY - 4.0e4  # 4e-5 of the body: inside the 1e-4 volume slack
        self.assertEqual(cad_handlers.cut_removed_nothing("CAD.BOOLEAN.CUT", "Part::Cut", self.BODY, removed,
                                                          _topology(2000, 5000), _topology(2004, 5012)), "")

    def test_disjoint_cut_still_refused(self):
        self.assertEqual(cad_handlers.cut_removed_nothing("CAD.BOOLEAN.CUT", "Part::Cut", self.BODY, self.BODY,
                                                          _topology(2000, 5000), _topology(2000, 5000)),
                         "does not overlap")
        self.assertEqual(cad_handlers.cut_removed_nothing("DIRECT.COMBINE.SUBTRACT", "Part::Cut", 24000.0, 24000.0),
                         "does not overlap")

    def test_boolean_passes_the_shapes(self):
        src = (_MODULE / "foamcad" / "cad" / "handlers.py").read_text(encoding="utf-8")
        self.assertIn("lambda: _volume_of(obj.Shape), base.Shape, obj.Shape)", src)  # BUG-4560: measured lazily


if __name__ == "__main__":
    unittest.main()
