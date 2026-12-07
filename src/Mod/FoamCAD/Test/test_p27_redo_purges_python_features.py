# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3632: a redo of Pull / Direct Edit steps on a 409-face import froze the window 25-45 s per press, because the
history purge never accepts a Python feature, so every restored Pull and Direct Edit node was rebuilt. A Python
feature whose proxy class declares STATE_IN_PROPERTIES (PullResult, DirectEdit) is now purged like a native one; any
other proxy still recomputes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from foamcad.facade import history  # noqa: E402
from test_history_purge import FObj, _cut_document  # noqa: E402


class _Pure:
    STATE_IN_PROPERTIES = True


class _Opaque:
    pass


def _redo(document, name, proxy):
    gone = next(o for o in document.Objects if o.Name == name)
    document.Objects.remove(gone)
    back = FObj(document, name, gone.props, inputs=gone.OutList, builds=gone.builds, proxy=proxy)
    back.Shape = gone.Shape
    document.Objects.append(back)
    return back


class PythonFeaturePurge(unittest.TestCase):
    def setUp(self):
        history._STATES.clear()

    def _redone(self, proxy):
        document, _base, _tool, cut = _cut_document()
        cut.Proxy = proxy
        history.record_consistent_state(document)
        back = _redo(document, "Cut", proxy)
        history._recompute_touched(document)
        return document, back

    def test_a_pure_python_feature_is_not_rebuilt_on_redo(self):
        document, back = self._redone(_Pure())
        self.assertEqual(document.recomputes, 0)
        self.assertEqual(back.purged, 1)

    def test_another_python_feature_still_recomputes(self):
        document, back = self._redone(_Opaque())
        self.assertEqual(document.recomputes, 1)
        self.assertEqual(back.purged, 0)

    def test_pull_and_direct_edit_declare_it(self):
        from foamcad.direct.pull_result import PullResult
        from foamcad.direct.stack import DirectEdit
        self.assertTrue(PullResult.STATE_IN_PROPERTIES)
        self.assertTrue(DirectEdit.STATE_IN_PROPERTIES)


if __name__ == "__main__":
    unittest.main()
