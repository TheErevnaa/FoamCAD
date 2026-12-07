# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4264 (PLAN-027 audit-8 W3e-2): Pull on an arc edge with -3.7 was refused as "Radius / setback: -3.7 is below
the smallest allowed value, 0.0001", the Hole/Fillet label on a Pull. The minimum is longstanding (an edge pull
rounds or chamfers by a size above 0 since 23329ab67d), so the refusal stays; the field is a Pull field now.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class PullEdgeSizeLabel(unittest.TestCase):
    def test_edge_refusal_uses_pull_wording(self):
        label = commands.pull_distance_label(True, None)
        self.assertEqual(label, "Pull size")
        message = "%s: %s" % (label, options_host.range_problem(-3.7, 0.0001, 1e6))
        self.assertEqual(message, "Pull size: -3.7 is below the smallest allowed value, 0.0001")
        self.assertNotIn("setback", message)

    def test_face_labels_unchanged(self):
        self.assertEqual(commands.pull_distance_label(False, 5.0), "Radius")
        self.assertEqual(commands.pull_distance_label(False, None), "Distance")


if __name__ == "__main__":
    unittest.main()
