# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4497: the first object whose Proxy is FoamCAD's Draft array (``foamcad.cad.fused_array``, a subclass of
``draftobjects.array.Array``) imported Draft inside its restore slice: "restore BladePair" 425-531 ms on the first
open. The class must be importable when the object is restored, so the module is imported by the start-up warm-up
(BUG-369 idle slices) instead. Plain CPython."""
from __future__ import annotations

import sys
import unittest
import unittest.mock
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from Gui import import_warmup  # noqa: E402


class ProxyWarmup(unittest.TestCase):
    def test_the_draft_array_proxy_is_warmed(self):
        self.assertIn("foamcad.cad.fused_array", import_warmup.FIRST_USE_MODULES)

    def test_the_warm_up_imports_it_in_its_own_slice(self):
        imported, timers = [], []
        real_import = __import__

        def fake_import(name, *args, **kwargs):
            if name == "foamcad.cad.fused_array":
                imported.append(name)
                return None
            return real_import(name, *args, **kwargs)

        with unittest.mock.patch("builtins.__import__", fake_import):
            import_warmup.warm_first_use(("foamcad.cad.fused_array",),
                                         schedule=lambda delay, fn: timers.append((delay, fn)))
            while timers:
                timers.pop(0)[1]()
        self.assertEqual(imported, ["foamcad.cad.fused_array"])


if __name__ == "__main__":
    unittest.main()
