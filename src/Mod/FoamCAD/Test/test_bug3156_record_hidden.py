# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3156: the undo record object is hidden even when it is created without a view provider.

On the scheduled route the record is added off the GUI thread, so it has no ViewObject yet and the old code
never set Visibility; the object then showed in the 3D view. The record's own (App-side) Visibility is set,
which the view provider takes when it is made. Plain CPython.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_region_durability's FakeDocument

from foamcad.revision import persistence  # noqa: E402
from test_region_durability import FakeDocument  # noqa: E402


class RecordHidden(unittest.TestCase):
    def test_a_record_made_without_a_view_provider_is_hidden(self):
        doc = FakeDocument()
        doc.Name = "Bug3156"
        doc.openTransaction("a")
        persistence.write_undo_record(doc, "{\"table\": {}}")
        doc.commitTransaction()
        record = doc.getObject(persistence.UNDO_RECORD_OBJECT)
        self.assertIsNone(getattr(record, "ViewObject", None))
        self.assertIs(getattr(record, "Visibility", None), False)


if __name__ == "__main__":
    unittest.main()
