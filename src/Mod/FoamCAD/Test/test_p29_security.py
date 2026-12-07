# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 W0-a: hostile input on the Python side (plain CPython).

* foamcad.cad.layout_model.read_fcstd() reads Document.xml of a saved document without opening it.
  A hostile file whose DTD (external subset or parameter entity) declares an entity must not get
  that entity resolved into the values it returns.
* The Draft tools that took user text through eval() (3d697aca94) must not call eval() again.

The C++ readers (Base/Reader.cpp, PropertyFileIncluded, VRMLObject, loadFile) are covered by the
FoamCADCmd check p29_security_check.py.
"""

from __future__ import annotations

import ast
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import layout_model  # noqa: E402

SRC = Path(__file__).resolve().parents[3]
SECRET = "P29_ENTITY_RESOLVED"


class LayoutReaderEntities(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p29_sec_"))
        self.dtd = self.tmp / "leak.dtd"
        self.dtd.write_text(f'<!ENTITY p29leak "{SECRET}">\n', encoding="utf-8")

    def tearDown(self):
        for path in sorted(self.tmp.rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        self.tmp.rmdir()

    def _fcstd(self, doctype):
        path = self.tmp / "hostile.FCStd"
        xml = ("<?xml version='1.0' encoding='utf-8'?>\n" + doctype + "\n"
               '<Document SchemaVersion="4"><Properties Count="1">'
               '<Property name="Uid" type="App::PropertyUUID"><Uuid value="&p29leak;"/></Property>'
               "</Properties></Document>")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Document.xml", xml)
        return path

    def _assert_not_resolved(self, doctype):
        out = layout_model.read_fcstd(self._fcstd(doctype))
        self.assertTrue(out is None or SECRET not in out["uid"], out)

    def test_external_dtd_is_not_loaded(self):
        self._assert_not_resolved(f'<!DOCTYPE Document SYSTEM "{self.dtd.as_uri()}">')

    def test_external_parameter_entity_is_not_resolved(self):
        self._assert_not_resolved(
            f'<!DOCTYPE Document [<!ENTITY % ext SYSTEM "{self.dtd.as_uri()}"> %ext;]>')


class DraftNoEval(unittest.TestCase):
    FILES = ("Mod/Draft/draftguitools/gui_ellipses.py", "Mod/Draft/draftguitools/gui_layers.py")

    def test_user_text_is_not_evaluated(self):
        for rel in self.FILES:
            path = SRC / rel
            if not path.exists():
                self.skipTest(f"{rel} is not in this tree")
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            calls = [node.lineno for node in ast.walk(tree)
                     if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                     and node.func.id in ("eval", "exec")]
            self.assertEqual(calls, [], f"{rel} calls eval/exec on lines {calls}")


if __name__ == "__main__":
    unittest.main()
