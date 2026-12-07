"""BUG-3773: Revolve could not take a cylinder's axis: the Axis edge box took only straight edges and datum lines.

A round face (cylinder or cone) picked in the Axis edge box now revolves about its axis, as a Direction through a
point on it; any other face is refused beside the box.
"""
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                               PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import commands  # noqa: E402
    from Gui.options_host import FieldError  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Cylinder:
    Center = (10.0, 0.0, 5.0)
    Axis = (0.0, 0.0, 1.0)


class Plane:
    pass


class RevolveRoundFace(unittest.TestCase):
    def test_cylinder_face_gives_its_axis(self):
        self.assertEqual(commands.round_face_axis(SimpleNamespace(Surface=Cylinder())),
                         ((10.0, 0.0, 5.0), (0.0, 0.0, 1.0)))
        self.assertIsNone(commands.round_face_axis(SimpleNamespace(Surface=Plane())))

    def test_round_face_becomes_a_direction_through_its_axis(self):
        values = {"axis": commands.PICKED_AXIS, "axis_ref": "Rod.Face1"}
        commands.revolve_face_axis(values, SimpleNamespace(Surface=Cylinder()), lambda p, d: (p, d))
        self.assertEqual(values["axis"], commands.AXIS_DIRECTION)
        commands.revolve_axis_choice(values)
        self.assertEqual(values["axis"], [0.0, 0.0, 1.0])
        self.assertEqual([q.value for q in values["axis_base"]], [10.0, 0.0, 5.0])

    def test_flat_face_is_refused_beside_the_box(self):
        with self.assertRaises(FieldError) as caught:
            commands.revolve_face_axis({}, SimpleNamespace(Surface=Plane()), lambda p, d: (p, d))
        self.assertEqual(caught.exception.field, "axis_ref")


if __name__ == "__main__":
    unittest.main()
