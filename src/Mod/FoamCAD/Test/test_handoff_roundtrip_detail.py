"""BUG-091: a STEP round-trip failure names the bodies that read back invalid."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.agent import handoff  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402


class _Solid:
    def __init__(self, valid=True):
        self.valid = valid

    def isValid(self):
        return self.valid


class _Body:
    def __init__(self, name):
        bb = SimpleNamespace(XMin=0, YMin=0, ZMin=0, XMax=1, YMax=1, ZMax=1)
        self.Name = self.Label = name
        self.Shape = SimpleNamespace(isNull=lambda: False, isValid=lambda: True, Solids=[_Solid()],
                                     Faces=[], Volume=1.0, BoundBox=bb)


def _fake_part(read_back):
    class Shape:
        def read(self, path):
            self.Solids = read_back

        def isValid(self):
            return all(s.isValid() for s in self.Solids)
    return SimpleNamespace(Shape=Shape)


class RoundTripDetailTests(unittest.TestCase):
    # By dotted path: other tests reload foamcad.publish.handlers, and a module
    # object bound at import time would then be a stale copy.
    def export(self, read_back):
        with tempfile.TemporaryDirectory() as out, \
                mock.patch("foamcad.publish.handlers.part_module", lambda: _fake_part(read_back)), \
                mock.patch("foamcad.publish.handlers.write_xcaf", lambda objs, path: Path(path).write_text("ISO")):
            handoff.export_step([_Body("Hub"), _Body("Skin"), _Body("Rim")], out)

    def test_names_the_invalid_bodies(self):
        with self.assertRaises(CadApiError) as cm:
            self.export([_Solid(), _Solid(False), _Solid()])
        self.assertIn("1 of 3 solids read back invalid (Skin)", str(cm.exception))

    def test_count_only_when_solids_do_not_map_to_bodies(self):
        with self.assertRaises(CadApiError) as cm:
            self.export([_Solid(False), _Solid()])
        self.assertIn("1 of 2 solids read back invalid", str(cm.exception))
        self.assertNotIn("(", str(cm.exception).split("invalid")[-1])


if __name__ == "__main__":
    unittest.main()
