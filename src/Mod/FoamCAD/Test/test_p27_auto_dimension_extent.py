"""BUG-3638: Auto Dimension measured the overall size between vertices only. A turned part has vertices on its seam
only, so a 120 mm flange was labelled 115 and a 30 mm shaft 18."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.drawing import model_ext as X  # noqa: E402


def circle(name, diameter, centre, half):
    return {"name": name, "diameter": diameter, "centre": centre, "half": half}


class OverallSize(unittest.TestCase):
    #: a flange O120 with a O115 hub, seen from the front: seam vertices on the right only
    SEAM = [("V1", 60.0, 0.0), ("V2", 60.0, 12.0), ("V3", -55.0, 12.0)]
    RIMS = [circle("E1", 120.0, (0.0, 0.0), (60.0, 0.0)), circle("E2", 120.0, (0.0, 12.0), (60.0, 0.0)),
            circle("E3", 115.0, (0.0, 12.0), (57.5, 0.0))]

    def test_a_turned_part_takes_the_diameter_of_its_rim(self):
        pick = X.auto_pick(self.SEAM, [], profiles=self.RIMS)
        self.assertIsNone(pick["horizontal"])
        self.assertEqual(pick["diameters"], {"horizontal": "E1"})
        self.assertEqual(pick["vertical"], ("V1", "V3"))   # V3 is as high as V2 and further left
        self.assertEqual(pick["short"], [])

    def test_a_face_on_disc_is_not_left_with_a_seam_pair(self):
        pick = X.auto_pick([("V1", 60.0, 0.0), ("V2", -55.0, 10.0)], [("E1", 120.0)],
                           profiles=[circle("E1", 120.0, (0.0, 0.0), (60.0, 60.0))])
        self.assertEqual(pick["diameters"], {"horizontal": "E1", "vertical": "E1"})

    def test_a_curve_that_reaches_past_the_vertices_is_named_not_mislabelled(self):
        pick = X.auto_pick([("a", 0, 0), ("b", 10, 0), ("c", 10, 5), ("d", 0, 5)], [],
                           profiles=[circle("E5", None, (11.0, 2.5), (1.5, 2.5))])
        self.assertIsNone(pick["horizontal"])
        self.assertEqual(pick["short"], [("horizontal", 12.5)])
        self.assertEqual(pick["vertical"], ("a", "d"))

    def test_holes_inside_the_outline_change_nothing(self):
        pick = X.auto_pick([("a", 0, 0), ("b", 10, 0), ("c", 10, 5), ("d", 0, 5)], [],
                           profiles=[circle("E5", 2.0, (5.0, 2.5), (1.0, 1.0))])
        self.assertEqual(pick["horizontal"], ("a", "b"))
        self.assertEqual(pick["diameters"], {})


if __name__ == "__main__":
    unittest.main()
