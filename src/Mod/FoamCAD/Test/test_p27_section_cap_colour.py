"""BUG-3653: the section cap took the body's own colour, so on the default light grey body it was almost the
light background colour. The cap is now a darker shade of a light body colour, a lighter shade of a dark one."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import section_cap  # noqa: E402


def _luma(rgb):
    r, g, b = rgb
    return 0.299 * r + 0.587 * g + 0.114 * b


class SectionCapColour(unittest.TestCase):
    def test_default_grey_body_gets_a_clearly_darker_cap(self):
        cap = section_cap.cap_colour((0.8, 0.8, 0.8))
        self.assertLess(_luma(cap), 0.55)
        self.assertGreater(_luma((0.8, 0.8, 0.8)) - _luma(cap), 0.25)

    def test_dark_body_gets_a_lighter_cap(self):
        cap = section_cap.cap_colour((0.1, 0.1, 0.2))
        self.assertGreater(_luma(cap), _luma((0.1, 0.1, 0.2)) + 0.25)

    def test_hue_is_kept_and_alpha_ignored(self):
        cap = section_cap.cap_colour((0.9, 0.6, 0.3, 0.0))
        self.assertEqual(len(cap), 3)
        self.assertGreater(cap[0], cap[1])
        self.assertGreater(cap[1], cap[2])

    def test_both_cap_paths_use_it(self):
        source = (Path(section_cap.__file__).parent / "panel.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("section_cap.cap_colour("), 2)


if __name__ == "__main__":
    unittest.main()
