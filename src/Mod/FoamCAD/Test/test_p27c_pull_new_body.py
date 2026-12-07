# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, BUG-3581: a New body Pull does not hide the body it was given as its target.

The GUI sends the panel's Target body with every Result; a New body result stored it as TargetBody, and the
inventory counted that body as consumed (is_top_level False) although it stayed on screen. Plain CPython.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.facade.dispatch import _consumes  # noqa: E402

_SOURCE = (_MODULE / "foamcad" / "direct" / "pull_result.py").read_text(encoding="utf-8")


class _Obj:
    TypeId = "Part::FeaturePython"

    def __init__(self, name, **props):
        self.Name, self.PropertiesList, self.InList = name, [], []
        for key, value in props.items():
            setattr(self, key, value)

    def isDerivedFrom(self, _kind):
        return False


class NewBodyTargetTests(unittest.TestCase):
    def test_a_new_body_pull_does_not_consume_its_target(self):
        body = _Obj("PullResult")
        for policy in ("new_body", "new_component", "copy_face"):
            result = _Obj("PullResult001", ResultPolicy=policy, TargetBody=body, Source=None)
            self.assertFalse(_consumes(result, body), policy)

    def test_join_and_cut_still_replace_their_target(self):
        body = _Obj("Box")
        for policy in ("join", "cut"):
            self.assertTrue(_consumes(_Obj("PullResult", ResultPolicy=policy, TargetBody=body, Source=None), body))

    def test_the_target_is_stored_for_join_and_cut_only(self):
        self.assertIn("obj.TargetBody = target if policy in ('join', 'cut') else None", _SOURCE)


if __name__ == "__main__":
    unittest.main()
