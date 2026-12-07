# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1622 (W4 H-9): the DOC.PACK_AND_GO result message and DOC.REFERENCES.QUERY name missing layout masters.

A document consumes published-interface (layout) masters through the hidden FoamCADLayoutLinks string. A missing
master used to be only a manifest row; the result warnings must say it is a *layout master* and which local name
needs it, and the reference scan must list it too. Plain CPython (synthetic .FCStd, as test_pack_and_go.py).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import layout_model, pack_and_go as pg  # noqa: E402


def make_with_layout(path: Path, master: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    store = layout_model.dumps_store({"Frame": {"source": str(master)}})
    xml = ('<?xml version="1.0" encoding="utf-8" standalone="no" ?><Document SchemaVersion="4"><Objects Count="1"/>'
           '<ObjectData Count="1"><Object name="Layout"><Properties Count="1">'
           '<Property name="FoamCADLayoutLinks" type="App::PropertyString"><String value="%s"/></Property>'
           '</Properties></Object></ObjectData></Document>' % store.replace('"', "&quot;"))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Document.xml", xml)
    return path


class MissingLayoutMaster(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="foamcad_h9_pack_"))
        self.top = make_with_layout(self.tmp / "Top.FCStd", self.tmp / "masters" / "Gone.FCStd")

    def test_pack_warning_names_the_layout_master_and_local_name(self):
        ctx = SimpleNamespace(command=SimpleNamespace(params={"source": str(self.top), "target": str(self.tmp / "out")}),
                              warnings=[], artifacts=[])
        pg.pack_and_go(ctx)
        text = " | ".join(ctx.warnings)
        self.assertIn("layout master", text)
        self.assertIn("Gone.FCStd", text)
        self.assertIn("Frame", text)

    def test_reference_scan_lists_the_missing_layout_master(self):
        rows = pg.missing_references(self.top)
        self.assertEqual([(r["owner"], r["name"], r["reason"]) for r in rows],
                         [("LayoutReferences", "Frame", "file_missing")])


if __name__ == "__main__":
    unittest.main()
