# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4611: 3MF Core elements are found by namespace URI and local name (Mesh/App/Core/IO/Reader3MF.cpp).

The same gauge serialised with an explicit ns0 prefix bound to the Core namespace rolled back with "contains no
triangles": the reader parsed without namespaces and looked elements up by qualified name. The C++ is covered by
the gtest ImporterTest.Test3MFPrefixedCoreNamespace (data/tests/mesh-ns-prefix.3mf); under plain CPython this
file checks the fixture and the reader source, and with the Mesh module importable it reads the fixture.
"""

import importlib.util
import re
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[4]
READER = ROOT / "src" / "Mod" / "Mesh" / "App" / "Core" / "IO" / "Reader3MF.cpp"
FIXTURE = ROOT / "data" / "tests" / "mesh-ns-prefix.3mf"
CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"


@unittest.skipUnless(READER.is_file() and FIXTURE.is_file(), "needs the source tree")
class PrefixedCoreElementsAreRead(unittest.TestCase):
    def test_the_fixture_uses_a_prefix_bound_to_the_core_namespace(self):
        text = zipfile.ZipFile(FIXTURE).read("3D/3dmodel.model").decode("utf-8")
        self.assertIn('xmlns:ns0="%s"' % CORE, text)
        self.assertNotIn('xmlns="', text)
        root = ElementTree.fromstring(text.encode("utf-8"))
        self.assertEqual(len(root.findall(".//{%s}triangle" % CORE)), 12)

    def test_the_reader_is_namespace_aware_for_every_core_element(self):
        source = READER.read_text("utf-8")
        self.assertIn("parser->setDoNamespaces(true);", source)
        self.assertIn("getElementsByTagNameNS(", source)
        # every Core element lookup goes through coreElements; only its fallback calls getElementsByTagName
        self.assertEqual(len(re.findall(r"getElementsByTagName\(", source)), 1)
        for name in ("model", "resources", "build", "object", "item", "mesh", "components", "component",
                     "vertices", "vertex", "triangles", "triangle"):
            self.assertIn('coreElements(', source)
            self.assertRegex(source, r'coreElements\(&?\w+, "%s"\)' % name)

    @unittest.skipUnless(importlib.util.find_spec("Mesh"), "needs FoamCAD's Mesh module")
    def test_the_prefixed_gauge_reads(self):
        import Mesh
        mesh = Mesh.Mesh(str(FIXTURE))
        self.assertEqual(mesh.CountFacets, 12)
        box = mesh.BoundBox
        self.assertEqual((round(box.XLength, 6), round(box.YLength, 6), round(box.ZLength, 6)), (40, 30, 20))


if __name__ == "__main__":
    unittest.main()
