# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2254: document-level property writes of a worker command reach the master document on adopt."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from foamcad.replica import header  # noqa: E402


class FakeDoc:
    def __init__(self, props=None):
        self._p = {}
        self._status = {}
        for k, v in (props or {}).items():
            self._p[k] = ("App::PropertyString", "Meta", v)

    @property
    def PropertiesList(self):
        return list(self._p)

    def getTypeIdOfProperty(self, n):
        return self._p[n][0]

    def getGroupOfProperty(self, n):
        return self._p[n][1]

    def getPropertyByName(self, n):
        return self._p[n][2]

    def getPropertyStatus(self, n):
        return self._status.get(n, [])

    def addProperty(self, type_id, name, group):
        self._p[name] = (type_id, group, "")

    def setPropertyStatus(self, name, status):
        self._status[name] = [status]

    def __setattr__(self, name, value):
        if name.startswith("_") or name == "PropertiesList":
            return object.__setattr__(self, name, value)
        type_id, group, _ = self._p[name]
        self._p[name] = (type_id, group, value)


class DocPropsLane(unittest.TestCase):
    def test_changed_is_new_or_different_only(self):
        worker = FakeDoc({"Label": "A", "Keep": "x"})
        before = header.collect(worker)
        worker.addProperty("App::PropertyString", "FoamCADQualityReports", "Hidden")
        worker.FoamCADQualityReports = "[1]"
        worker.Label = "B"
        delta = header.changed(before, header.collect(worker))
        self.assertEqual(set(delta), {"FoamCADQualityReports", "Label"})

    def test_adopt_sets_them_on_the_master(self):
        master = FakeDoc({"Label": "A"})
        done = header.adopt_changed(master, {
            "FoamCADQualityReports": {"sha": "s", "type": "App::PropertyString", "group": "Meta",
                                      "hidden": True, "value": "[1]"}})
        self.assertEqual(done, ["FoamCADQualityReports"])
        self.assertEqual(master.getPropertyByName("FoamCADQualityReports"), "[1]")
        self.assertEqual(master.getPropertyStatus("FoamCADQualityReports"), ["Hidden"])

    def test_empty_delta_is_a_noop(self):
        self.assertEqual(header.adopt_changed(FakeDoc(), {}), [])

    def test_adopt_wires_the_lane(self):
        text = (Path(__file__).resolve().parent.parent / "foamcad" / "sched" / "adopt.py").read_text(encoding="utf-8")
        self.assertIn("adopt_changed(facade._document", text)
        worker = (Path(__file__).resolve().parent.parent / "foamcad" / "sched" / "worker_facade.py").read_text(encoding="utf-8")
        self.assertIn('outcome["doc_props"]', worker)


if __name__ == "__main__":
    unittest.main()
