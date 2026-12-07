# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, BUG-3876: Move Body of a Body holding Pull results rolled back (plain CPython).

A PullResult inside a PartDesign Body brought its world result back through the frame it was authored in. After a
Body move it re-executed with the moved world faces and the old frame, so the move was baked into the feature's
Body-local shape (the Body moved twice). The next PullResult then found no face where its signature was:
"broke 1 dependent object(s): PullResult001: Face1 cannot be relinked". Headless on M6.foamcad, the face of
PullResult went from y -32.38 to -112.38 for an 80 mm move. Fails on e6aba94bbe (the authoring frame was used).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE = Path(__file__).resolve().parents[1]
if str(_MODULE) not in sys.path:
    sys.path.insert(0, str(_MODULE))

from foamcad.direct import pull_result  # noqa: E402


class _Frame:
    def __init__(self, name):
        self.name = name

    def inverse(self):
        return _Frame(self.name + "^-1")

    def toMatrix(self):
        return self.name


class _Shape:
    def __init__(self):
        self.transforms = []

    def transformShape(self, matrix, *_args):
        self.transforms.append(matrix)


class _Obj:
    def __init__(self, in_body):
        self.in_body = in_body
        self.Source, self.Targets, self.TargetSignatures, self.TargetBody = None, [], [], None
        self.Distance = type("D", (), {"Value": 5.0})()
        self.ResultPolicy = "join"
        self.AuthoringFrame = _Frame("authored")

    def isDerivedFrom(self, type_id):
        return self.in_body and type_id == "PartDesign::Feature"

    def getGlobalPlacement(self):
        return _Frame("body-now")


class FrameOfTheResult(unittest.TestCase):
    def _run(self, in_body):
        obj, shape = _Obj(in_body), _Shape()
        proxy = pull_result.PullResult.__new__(pull_result.PullResult)
        with patch.object(pull_result, "compute", return_value=shape), \
                patch.object(pull_result.PullResult, "options", return_value={}):
            proxy.execute(obj)
        return shape.transforms

    def test_in_a_body_the_result_follows_the_body_as_it_is_now(self):
        self.assertEqual(self._run(True), ["body-now^-1"])

    def test_outside_a_body_the_authoring_frame_is_kept(self):
        self.assertEqual(self._run(False), ["authored^-1"])


if __name__ == "__main__":
    unittest.main()
