# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4496: each repaint of the stepped open's progress bar painted the model tree, whose state overlay rebuilt the
feature tree of the half-read document (every created object moves the cache key): 25-97 ms per open slice on BP4.
The overlay draws no held states while the document is being read. Plain CPython, FoamCAD faked."""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)
with _STUBS:
    from Gui import native_tree_states as nts  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Doc:
    def __init__(self, restoring=False, stepped=False, closed=False):
        self.Restoring = restoring
        self._stepped = stepped
        self._closed = closed

    def isRestoringStepped(self):  # noqa: N802 - FoamCAD API
        if self._closed:
            raise RuntimeError("document deleted")
        return self._stepped


class RestoringDocument(unittest.TestCase):
    def test_a_stepped_or_synchronous_read_counts(self):
        self.assertTrue(nts.restoring(_Doc(stepped=True)))
        self.assertTrue(nts.restoring(_Doc(restoring=True)))
        self.assertFalse(nts.restoring(_Doc()))
        self.assertFalse(nts.restoring(_Doc(closed=True)))
        self.assertFalse(nts.restoring(object()))

    def test_the_overlay_asks_before_it_builds(self):
        source = (MODULE / "Gui" / "native_tree_states.py").read_text(encoding="utf-8")
        body = source[source.index("def _states(self, document):"):source.index("def _overlay(self, watched):")]
        self.assertLess(body.index("if restoring(document):"), body.index("built_entry("))


if __name__ == "__main__":
    unittest.main()
