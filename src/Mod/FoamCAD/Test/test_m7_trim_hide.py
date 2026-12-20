"""MD-A0063: Trim hides a body it used whole, so its pieces do not z-fight with the source."""
import unittest
from types import SimpleNamespace

from foamcad.cad.surface_utils import _hide_used_whole


def body(n_faces):
    return SimpleNamespace(Shape=SimpleNamespace(Faces=[object()] * n_faces), Visibility=True)


class TrimHide(unittest.TestCase):
    def test_whole_object_hidden(self):
        b = body(2)
        _hide_used_whole([(b, [""])])
        self.assertFalse(b.Visibility)

    def test_every_face_named_hidden(self):
        b = body(2)
        _hide_used_whole([(b, ["Face2", "Face1"])])
        self.assertFalse(b.Visibility)

    def test_some_faces_stay_shown(self):
        b = body(3)
        _hide_used_whole([(b, ["Face1"])])
        self.assertTrue(b.Visibility)


if __name__ == "__main__":
    unittest.main()
