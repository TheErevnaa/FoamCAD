# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4306 (step 12 R12-A): after a Shell commit on K06_sweep the Shell form, kept open on the result, read
Thickness 1e-05 and its handle could not be grabbed.

The form re-opens on the result with its defaults computed afresh: Thickness is 2 mm shrunk to half the body's
shortest edge. The shelled mitered tube has four 3e-5 mm edges on the miter (probed under FoamCADCmd with
stack.compute_shell: 3.0e-05 x4, then 4.712 mm; diagonal 56.0 mm), so the default became 1e-05, and the committed
3 mm was not carried because a default that changes with the target keeps the new one (carried_values). A sliver
edge below Check's short-edge limit no longer sizes a default; the default stays 2 mm and the 3 mm carries over.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType('FoamApp')
_APP.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _APP, 'FoamGui': types.ModuleType('FoamGui')})
with _STUBS:
    from Gui import commands, commands_direct, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def shape(lengths, diagonal):
    return types.SimpleNamespace(Edges=[types.SimpleNamespace(Length=n) for n in lengths],
                                 BoundBox=types.SimpleNamespace(DiagonalLength=diagonal))


TUBE = shape([11.4606] * 4 + [24.0, 24.0, 30.0], 52.307)  # K06_sweep before the shell
SHELLED = shape([3.0e-5] * 4 + [4.7123, 5.7303, 18.0, 24.0], 56.009)  # after Shell 3 mm on its end cap


class ShellSliverDefault(unittest.TestCase):
    def test_sliver_edges_do_not_size_the_default(self):
        self.assertAlmostEqual(commands.shortest_edge(SHELLED), 4.7123)
        self.assertEqual(commands_direct.shell_thickness_default(SHELLED), 2.0)
        self.assertEqual(options_host.scaled_default(2.0, commands.shortest_edge(SHELLED), 0.5), 2.0)  # CAD Shell

    def test_kept_open_form_carries_the_committed_thickness(self):
        before = {"thickness": (commands_direct.shell_thickness_default(TUBE), "mm")}
        default = commands_direct.shell_thickness_default(SHELLED)
        fields = (options_host.OptionField("thickness", "Thickness", default=default, minimum=min(0.0001, default)),)
        now = {"thickness": (default, "mm")}
        carried = options_host.carried_values({"thickness": ("length", (3.0, "mm"))}, fields, before, now)
        self.assertEqual(carried, {"thickness": (3.0, "mm")})

    def test_picked_edges_and_an_all_sliver_part_are_read_as_they_are(self):
        self.assertEqual(commands.shortest_edge(SHELLED, [1]), 3.0e-5)  # a picked edge is the user's
        self.assertEqual(commands.shortest_edge(shape([3e-5, 4e-5], 1e-4)), 3e-5)  # nothing longer to read


if __name__ == '__main__':
    unittest.main()
