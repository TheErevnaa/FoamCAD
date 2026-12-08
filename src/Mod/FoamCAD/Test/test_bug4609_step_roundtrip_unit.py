# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4609: DOC.EXPORT.STEP's round-trip check accepts the STEP header unit it was asked to write.

A 40 x 30 x 20 mm box exported with unit M and verify_roundtrip read back as 40 x 30 x 20 mm through both readers,
yet the verdict failed because the model's unit label (mm) differed from the file's (m). Plain CPython.
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import step_compare  # noqa: E402
from foamcad.publish import handlers  # noqa: E402

BOX = {"volume": 24000.0, "area": 5200.0, "bbox": [0, 0, 0, 40, 30, 20], "valid": True}


def _source(units):
    return {"units": units, "groups": [], "occurrences": [
        {"path": "Box", "name": "Box", "placement": [0, 0, 0, 0, 0, 0, 1], **BOX}]}


def _indep(units):
    return {"units": units, "products": ["Box"], "solids": [dict(BOX)], "layers": []}


def _xde(units):
    return {"units": units, "occurrences": [{"path": "Box", "name": "Box", "placement": [0, 0, 0, 0, 0, 0, 1],
                                             **BOX}]}


def _unit_misses(result):
    return [m for m in result["mismatches"] if m["attribute"] == "units"]


class RoundTripAcceptsTheRequestedUnit(unittest.TestCase):
    def test_a_file_written_in_metres_matches_a_metre_source(self):
        self.assertEqual(_unit_misses(step_compare.compare_snapshots(_source("m"), _xde("m"))), [])
        self.assertEqual(_unit_misses(step_compare.compare_independent(_source("m"), _indep("m"))), [])
        self.assertTrue(step_compare.compare_independent(_source("m"), _indep("m"))["ok"])

    def test_a_wrong_header_unit_is_still_a_mismatch(self):
        self.assertTrue(_unit_misses(step_compare.compare_snapshots(_source("mm"), _xde("m"))))
        self.assertTrue(_unit_misses(step_compare.compare_independent(_source("m"), _indep("inch"))))

    def test_feet_under_either_spelling_is_one_unit(self):
        self.assertEqual(_unit_misses(step_compare.compare_independent(_source("ft"), _indep("foot"))), [])

    def test_compare_roundtrip_takes_the_written_unit(self):
        with mock.patch.object(step_compare, "source_snapshot", return_value=_source("mm")), \
                mock.patch.object(step_compare, "read_xde", return_value=_xde("m")), \
                mock.patch.object(step_compare, "read_independent", return_value=_indep("m")):
            result = step_compare.compare_roundtrip([], "box.step", write=False, units="m")
        self.assertTrue(result["ok"], result)

    def test_the_step_export_passes_its_unit_to_the_check(self):
        seen = {}

        def fake_roundtrip(objects, path, **kwargs):
            seen.update(kwargs)
            empty = {"mismatches": [], "losses": [], "matched": 1, "reader": "x"}
            return {"ok": True, "lossless": True, "xde": empty, "independent": empty, "limitation": ""}

        ctx = SimpleNamespace(command=SimpleNamespace(params={"verify_roundtrip": True, "unit": "M"},
                                                      command_id="DOC.EXPORT.STEP"), warnings=[])
        with mock.patch.object(step_compare, "compare_roundtrip", fake_roundtrip):
            verdict = handlers._verify_step(ctx, [], "box.step", None, None)
        self.assertEqual(seen.get("units"), "m")
        self.assertTrue(verdict["roundtrip"]["ok"])
        self.assertEqual(ctx.warnings, [])


if __name__ == "__main__":
    unittest.main()
