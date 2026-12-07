# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4097: a style-sheet polish reads no stock image from disk, and the BIM IFC schema is not parsed at import.

1. Qt re-reads every ``image: url()`` of a style sheet on each polish (``QCss::ValueExtractor::extractImage`` ->
   ``QImageReader::size``, no cache); a ``qss:`` url also probes every search path. The stock images are compiled
   into FoamCADGui under ``:/stylesheets`` and ``Application::replaceVariablesInQss`` points a ``qss:`` url whose
   file is the stock one at that resource. Source guard here; the live check
   ``Test/p27_ai_stylesheet_images_gui_check.py`` measures the polish and compares the pixels.
2. ``ArchIFCSchema`` parsed ~400 kB of JSON at import (through ``ArchIFC``, at BIM command registration) on the
   GUI thread during start-up. It now reads each schema file on first use. Plain CPython, stubbed host modules.
"""
import importlib.util
import json
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path

MODS = Path(__file__).resolve().parents[2]  # src/Mod
GUI = MODS.parent / "Gui"


@unittest.skipUnless((GUI / "CMakeLists.txt").exists() and (GUI / "Application.cpp").exists(),
                     "source guard: src/Gui (CMakeLists.txt, Application.cpp, Stylesheets) is not in this copy, as in a "
                     "build-only tree (BUG-4351); run it from a source checkout")
class StylesheetImagesFromResourceGuard(unittest.TestCase):
    def test_stock_images_are_compiled_into_the_gui_resources(self):
        cmake = (GUI / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn('qresource prefix=\\"/stylesheets\\"', cmake)
        self.assertIn("Stylesheets/images_dark-light/*.svg", cmake)
        self.assertIn("Stylesheets/images_classic/*.svg", cmake)
        block = re.search(r"set\(Gui_RES_SRCS(.*?)\)", cmake, re.S).group(1)
        self.assertIn("${Stylesheet_Images_QRC}", block)

    def test_every_stock_qss_image_url_has_a_compiled_copy(self):
        sheets = GUI / "Stylesheets"
        text = (sheets / "FreeCAD.qss").read_text(encoding="utf-8") + (
            sheets / "overlay" / "Freecad Overlay.qss").read_text(encoding="utf-8")
        urls = set(re.findall(r"url\(qss:@IconsLocationFolderName/([^)]+)\)", text))
        self.assertTrue(urls)
        names = set(os.listdir(sheets / "images_classic"))  # exact case: a resource path is case-sensitive
        for name in urls:  # the stock themes use images_classic, colours white (dark) and black (light)
            for colour in ("white", "black"):
                file = name.replace("@StylesheetIconsColor", colour)
                self.assertTrue(file.endswith(".svg"), file)  # the *.svg globs compile every one in
                self.assertIn(file, names)

    def test_qss_urls_are_rewritten_at_load(self):
        cpp = (GUI / "Application.cpp").read_text(encoding="utf-8")
        body = cpp[cpp.index("QString Application::replaceVariablesInQss"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("stockImagesFromResource(", body)
        helper = cpp[cpp.index("QString stockImagesFromResource"):]
        helper = helper[:helper.index("\n}\n")]
        self.assertIn(':/stylesheets/', helper)
        self.assertIn('QDir::searchPaths(QStringLiteral("qss"))', helper)  # a user/pack override keeps qss:
        self.assertIn('"Gui/Stylesheets"', helper)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class IfcSchemaLazy(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.saved = {k: sys.modules.get(k) for k in ("FoamApp", "draftutils", "draftutils.params",
                                                      "ArchIFCSchema", "ArchIFC")}
        app = types.ModuleType("FoamApp")
        app.getResourceDir = lambda: self.root
        app.GuiUp = False
        params = types.ModuleType("draftutils.params")
        params.get_param_arch = lambda name: 0
        package = types.ModuleType("draftutils")
        package.params = params
        sys.modules.update({"FoamApp": app, "draftutils": package, "draftutils.params": params})

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = value

    def _presets(self):
        presets = Path(self.root, "Mod", "BIM", "Presets")
        presets.mkdir(parents=True)
        (presets / "ifc_contexts_IFC4.json").write_text(json.dumps({"IfcProject": {}}))
        (presets / "ifc_products_IFC4.json").write_text(json.dumps({"IfcBuildingElementProxy": {}, "IfcWall": {}}))
        (presets / "ifc_types_IFC4.json").write_text(json.dumps({"IfcLabel": {"property": "String"}}))
        return presets

    def test_import_reads_no_schema_file(self):
        # No Presets folder at all: the old module raised FileNotFoundError at import.
        schema = _load("ArchIFCSchema", MODS / "BIM" / "ArchIFCSchema.py")
        ifc = _load("ArchIFC", MODS / "BIM" / "ArchIFC.py")
        self.assertNotIn("IfcProducts", vars(schema))
        self.assertNotIn("IfcTypes", vars(ifc))

    def test_first_use_loads_and_keeps_the_data(self):
        presets = self._presets()
        schema = _load("ArchIFCSchema", MODS / "BIM" / "ArchIFCSchema.py")
        ifc = _load("ArchIFC", MODS / "BIM" / "ArchIFC.py")
        self.assertEqual(ifc.IfcTypes, ["Building Element Proxy", "Wall"])
        from ArchIFC import IfcTypes  # the form ArchEquipment/ArchPipe use
        self.assertIs(IfcTypes, ifc.IfcTypes)
        self.assertEqual(schema.IfcTypes["IfcLabel"]["property"], "String")
        self.assertEqual(list(schema.IfcContexts), ["IfcProject"])
        for name in os.listdir(presets):
            os.remove(presets / name)
        self.assertIn("IfcWall", schema.IfcProducts)  # read once, kept
        with self.assertRaises(AttributeError):
            schema.NotASchema  # noqa: B018


if __name__ == "__main__":
    unittest.main()
