# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2252: the GUI open paths offer a FoamCAD document to the stepped open before the blocking one (source check)."""
import unittest
from pathlib import Path

GUI = Path(__file__).resolve().parents[3] / "Gui"


def _text(name):
    return (GUI / name).read_text(encoding="utf-8")


class TestOpenPathsRouting(unittest.TestCase):
    def test_application_open_tries_the_stepped_open_before_the_blocking_one(self):
        text = _text("Application.cpp")
        body = text[text.index("void Application::open("):]
        body = body[:body.index("\nvoid Application::")]
        self.assertIn("SteppedOpen::tryOpen", body)
        self.assertLess(body.index("SteppedOpen::tryOpen"), body.index("FoamApp.openDocument("))
        self.assertIn('#include "SteppedOpen.h"', text)

    def test_command_line_and_second_instance_files_are_offered_to_it(self):
        text = _text("MainWindow.cpp")
        self.assertEqual(text.count("processFiles(openSteppedFirst(files))"), 2)
        self.assertNotIn("processFiles(files)", text)
        self.assertIn("SteppedOpen::tryOpen", text[text.index("openSteppedFirst(const"):])

    def test_std_open_and_drops_still_use_it(self):
        self.assertIn("SteppedOpen::tryOpen", _text("CommandDoc.cpp"))


if __name__ == "__main__":
    unittest.main()
