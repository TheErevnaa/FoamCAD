# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4325 (R12-A, R12-A3): K11_circpat is one object holding four separate cylinder solids. Its Face1 picked for
Move with Relations opened the form (Bolt circle 4 x boss r6, PCD 50), and only Enter refused "Not applied: Move
face requires exactly one solid base" (the relations edit fills and fuses one solid). It is now refused at the pick,
naming Move Body and Split Body, and no form opens. EditWithRelations.Activated runs as the armed pick calls it.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import commands_direct  # noqa: E402
    from foamcad.direct import handlers  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _body(solids):
    shape = types.SimpleNamespace(Solids=[object()] * solids, Faces=[])
    return types.SimpleNamespace(Name="K11_circpat", Label="K11_circpat", Shape=shape)


class SeveralSolidsRefusedAtThePick(unittest.TestCase):
    def run_pick(self, obj):
        said = []
        command = commands_direct.EditWithRelations()
        with patch.object(commands_direct.EditWithRelations, "_require_faces", lambda _self: (obj, [1])), \
                patch.object(commands_direct, "user_error", said.append), \
                patch.object(handlers, "whole_body_wall", lambda *_a: False), \
                patch("foamcad.direct.relations.model_of_shape", side_effect=AssertionError("form opened")):
            command.Activated()
        return said

    def test_a_pattern_of_four_solids_is_refused_naming_move_body_and_split(self):
        said = self.run_pick(_body(4))
        self.assertEqual(len(said), 1)
        self.assertIn("Move with Relations", said[0])
        self.assertIn("Face1 is on K11_circpat, which holds 4 separate solids", said[0])
        self.assertIn("Use Move Body to move K11_circpat", said[0])
        self.assertIn("Split Body", said[0])

    def test_one_solid_goes_on_to_the_relations(self):
        with self.assertRaisesRegex(AssertionError, "form opened"):
            self.run_pick(_body(1))


if __name__ == "__main__":
    unittest.main()
