"""BUG-3743: a stepped open gives newDocument the file stem as label, so a trailing digit is kept."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Gui import open_session  # noqa: E402
from test_open_session import FakeApp, FakeDoc  # noqa: E402


class OpenLabelDigit(unittest.TestCase):
    def test_label_is_the_stem(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "Prüfteil 1.foamcad")
            with open(path, "wb") as handle:
                handle.write(b"x")
            open_session._ACTIVE[0] = None
            app = FakeApp(FakeDoc("Pr_fteil_1", ["done"]))
            try:
                open_session.OpenSession(path, app=app, schedule=lambda cb: None, progress=False).start()
            finally:
                open_session._ACTIVE[0] = None
            self.assertEqual(app.labels, ["Prüfteil 1"])


if __name__ == "__main__":
    unittest.main()
