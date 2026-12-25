"""BUG-3756: an exact preview serialised every body of its scope, also those the tool does not touch (15 of 36 s on
the pavilion). A body that kept its TShape and its place is now an `unchanged` artifact: its own view stays."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade import preview  # noqa: E402


class _Shape:
    def __init__(self, tshape, orientation="Forward"):
        self.tshape, self.Orientation = tshape, orientation

    def isNull(self):  # noqa: N802 - Part API
        return False

    def isPartner(self, other):  # noqa: N802 - Part API
        return self.tshape is other.tshape


class _Obj:
    def __init__(self, name, shape, at=(0.0,), kind="Part::Feature"):
        self.Name, self.Shape, self.at, self.kind = name, shape, at, kind
        self.TypeId = kind

    def isDerivedFrom(self, kind):  # noqa: N802 - App API
        return kind == self.kind

    def getGlobalPlacement(self):  # noqa: N802 - App API
        return types.SimpleNamespace(toMatrix=lambda: types.SimpleNamespace(A=self.at))


class Untouched(unittest.TestCase):
    def setUp(self):
        self.tshape = object()
        self.body = _Obj("Body", _Shape(self.tshape))
        self.standing = preview._standing_shapes(types.SimpleNamespace(Objects=[
            self.body, _Obj("Link", _Shape(self.tshape), kind="App::Link"),
            _Obj("Group", _Shape(object()), kind="App::DocumentObjectGroup")]))

    def test_same_tshape_same_place_is_untouched(self):
        self.assertTrue(preview._untouched(self.body, _Shape(self.tshape), self.standing))

    def test_a_new_shape_a_move_or_a_flip_is_drawn(self):
        self.assertFalse(preview._untouched(self.body, _Shape(object()), self.standing))
        self.assertFalse(preview._untouched(self.body, _Shape(self.tshape, "Reversed"), self.standing))
        self.body.at = (5.0,)
        self.assertFalse(preview._untouched(self.body, _Shape(self.tshape), self.standing))

    def test_a_created_object_and_other_kinds_are_drawn(self):
        self.assertFalse(preview._untouched(_Obj("New", _Shape(self.tshape)), _Shape(self.tshape), self.standing))
        self.assertNotIn("Group", self.standing)

    def test_a_linked_copy_is_untouched_like_a_body(self):  # BUG-4997: it was drawn in the preview's colour
        link = _Obj("Link", _Shape(self.tshape), kind="App::Link")
        self.assertTrue(preview._untouched(link, _Shape(self.tshape), self.standing))
        self.assertFalse(preview._untouched(link, _Shape(object()), self.standing))

    def test_geometry_preview_uses_it_after_the_consumed_input_filter(self):
        source = Path(preview.__file__).read_text(encoding="utf-8")
        body = source[source.index("def geometry_preview("):]
        self.assertLess(body.index("standing = _standing_shapes(staged)"), body.index("clone.execute(replace(command, mode=ExecutionMode.EXECUTE"))
        consumed = body.index("for parent in obj.InList):")
        self.assertLess(consumed, body.index("if _untouched(obj, shape, standing):"))


if __name__ == "__main__":
    unittest.main()
