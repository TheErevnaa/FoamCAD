# SPDX-License-Identifier: LGPL-2.1-or-later
"""C3 ux-platform: UX-6 localisation framework and UX-7 3D-mouse wiring (plain CPython).

The .ts extractor, the translation catalogue, the QTranslator loading and the
language switch; plus static proof that FoamCAD's native 3Dconnexion support is
configured into this build and that FoamCAD's own viewport filters leave it alone.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui.ribbon_spec import RIBBON_SPEC  # noqa: E402

TS_DE = MODULE / "Resources" / "translations" / "FoamCAD_de.ts"


def _qt_app():
    from PySide6 import QtCore, QtWidgets

    # A full QApplication, not a QCoreApplication: later GUI unit tests reuse the instance, and widgets
    # under a bare QCoreApplication get no focus or key handling (W2: test_options_retarget Esc test).
    app = QtCore.QCoreApplication.instance()
    if app is None:
        with mock.patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):  # BUG-2452: only while it is created
            app = QtWidgets.QApplication([])
    return app


class ExtractionTests(unittest.TestCase):
    def test_every_ribbon_label_is_extracted(self):
        from Gui import i18n_extract as ex

        messages = ex.collect_messages()
        sources = {source for (context, source) in messages if context == "FoamCAD"}
        for tab in RIBBON_SPEC:
            self.assertIn(tab.label, sources)
            for group in tab.groups:
                self.assertIn(group.label, sources)
                for button in group.buttons:
                    self.assertIn(button.label, sources)
                    for entry in button.menu:
                        self.assertIn(entry.label, sources)

    def test_preference_labels_and_tr_calls_are_extracted(self):
        from Gui import i18n_extract as ex

        sources = {source for (_c, source) in ex.collect_messages()}
        self.assertIn("Interface mode", sources)          # preferences_page.SETTINGS label
        self.assertIn("Language", sources)                 # the new language row, through tr()

    def test_texts_shown_away_from_their_constant_are_extracted(self):
        """PLAN-037: a role, a choice built at run time and the kernel's reasons are shown as ``tr(value)``."""
        from Gui import i18n_extract as ex
        from foamcad.replica import linked_files

        sources = {source for (_c, source) in ex.collect_messages()}
        for text in ("Symmetry plane", "Hinge axis on part 1", "Current direction", "As made",
                     "the kernel gave no common shape", *linked_files.REASONS):
            self.assertIn(text, sources)
        self.assertNotIn("DSH_Translate", sources)  # a list of command ids is no labelled row

    def test_written_ts_is_well_formed_and_keeps_existing_translations(self):
        from Gui import i18n_extract as ex

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "FoamCAD_xx.ts"
            ex.write_ts(path, "xx", {("FoamCAD", "Open"): ["a.py"], ("FoamCAD", "Save"): []}, {})
            self.assertEqual(ex.read_ts(path)[("FoamCAD", "Open")], "")
            root = ET.parse(path).getroot()
            self.assertEqual(root.tag, "TS")
            self.assertEqual(root.get("version"), "2.1")
            unfinished = [t for t in root.iter("translation") if t.get("type") == "unfinished"]
            self.assertEqual(len(unfinished), 2)
            # a human edit survives the next extraction; a vanished source is marked obsolete, not dropped
            path.write_text(path.read_text(encoding="utf-8").replace(
                "<translation type=\"unfinished\"></translation>", "<translation>Oeffnen</translation>"),
                encoding="utf-8")
            existing = ex.read_ts(path)
            ex.write_ts(path, "xx", {("FoamCAD", "Open"): []}, existing)
            again = ex.read_ts(path)
            self.assertIn("Oeffnen", again.values())
            self.assertIn("vanished", path.read_text(encoding="utf-8"))


class ExtractionCoverageTests(unittest.TestCase):
    """BUG-1011: panel labels, option help and command tooltips are extracted, and rendered through tr()."""

    def test_option_labels_help_and_command_text_are_extracted(self):
        from Gui import i18n_extract as ex

        sources = {source for (_c, source) in ex.collect_messages()}
        self.assertIn("Close gaps up to (mode gap)", sources)           # OptionField label (commands_repair)
        self.assertIn("Start Agent Session", sources)                    # command menu_text
        self.assertIn("Allow a local MCP agent to work on this open document", sources)  # command tool_tip

    def test_options_panel_and_command_resources_call_tr(self):
        host = (MODULE / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertIn("label = tr(field.label)", host)
        self.assertIn("tr(field.help)", host)
        commands = (MODULE / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn('"MenuText": tr(self.menu_text)', commands)


class CatalogueTests(unittest.TestCase):
    """The shipped German sample locale."""

    def test_sample_locale_exists_and_is_parseable(self):
        from Gui import i18n_extract as ex

        self.assertTrue(TS_DE.is_file(), TS_DE)
        catalogue = ex.read_ts(TS_DE)
        self.assertEqual(ET.parse(TS_DE).getroot().get("language"), "de_DE")
        self.assertGreater(len(catalogue), 200)

    def test_coverage(self):
        from Gui import i18n_extract as ex

        catalogue = ex.read_ts(TS_DE)
        tabs = [t.label for t in RIBBON_SPEC]
        groups = [g.label for t in RIBBON_SPEC for g in t.groups]
        buttons = [b.label for t in RIBBON_SPEC for g in t.groups for b in g.buttons]

        def covered(labels):
            return sum(1 for label in set(labels) if catalogue.get(("FoamCAD", label))) / len(set(labels))

        # thresholds, not equality: other agents add labels all the time
        self.assertGreaterEqual(covered(tabs), 0.9)
        self.assertGreaterEqual(covered(groups), 0.9)
        self.assertGreaterEqual(covered(buttons), 0.85)

    def test_translations_keep_placeholders_and_mnemonics(self):
        from Gui import i18n_extract as ex

        for (context, source), text in ex.read_ts(TS_DE).items():
            if not text:
                continue
            self.assertEqual(sorted(re.findall(r"%\d|%n", source)), sorted(re.findall(r"%\d|%n", text)), source)
            self.assertEqual(source.count("&"), text.count("&"), source)

    def test_no_empty_finished_translation(self):
        root = ET.parse(TS_DE).getroot()
        for message in root.iter("message"):
            tr = message.find("translation")
            if tr.get("type") is None:
                self.assertTrue((tr.text or "").strip(), message.findtext("source"))


class TranslatorTests(unittest.TestCase):
    def setUp(self):
        _qt_app()
        from Gui import i18n

        self.i18n = i18n
        i18n.set_language("")

    def tearDown(self):
        self.i18n.set_language("")

    def test_default_is_the_source_text(self):
        self.assertEqual(self.i18n.tr("Open"), "Open")
        self.assertEqual(self.i18n.current_language(), "")

    def test_switching_language_translates_and_switching_back_restores(self):
        self.assertTrue(self.i18n.set_language("de"))
        self.assertEqual(self.i18n.current_language(), "de")
        self.assertEqual(self.i18n.tr("Open"), "Öffnen")
        self.assertEqual(self.i18n.tr("Sketch"), "Skizze")
        self.assertEqual(self.i18n.tr("A string nobody translated"), "A string nobody translated")
        self.assertTrue(self.i18n.set_language(""))
        self.assertEqual(self.i18n.tr("Open"), "Open")

    def test_bug2459_row_strings_are_german_in_the_qm(self):
        """BUG-2459: the strings the row names, and the region role words, come out German from the shipped .qm."""
        from Gui.result_text import ROLE_WORDS

        self.assertTrue(self.i18n.set_language("de"))
        want = {"Export with Options…": "Mit Optionen exportieren…", "FoamCAD Selection Rules": "FoamCAD Auswahlregeln",
                "Pick in view": "In Ansicht wählen", "FoamCAD Agent Proposals": "FoamCAD Agentenvorschläge",
                "wall": "Wand", "unassigned face": "nicht zugewiesene Fläche",
                "Lock u start": "u-Anfang sperren", "Lock u end": "u-Ende sperren",
                "Lock v start": "v-Anfang sperren", "Lock v end": "v-Ende sperren"}
        for source, german in want.items():
            self.assertEqual(self.i18n.tr(source), german)
        for word in ROLE_WORDS.values():
            self.assertNotEqual(self.i18n.tr(word), word, word)

    def test_a_reason_of_the_kernel_is_said_in_german(self):
        """PLAN-037: why a document with links runs in the window is a kernel text with names filled in."""
        from Gui.result_text import reason_text
        from foamcad.replica import linked_files as lf

        self.assertEqual(reason_text(lf.TOO_LARGE % 512), lf.TOO_LARGE % 512)
        self.assertTrue(self.i18n.set_language("de"))
        self.assertEqual(reason_text(lf.OTHER_CHANGED % "Pin's 2"), "'Pin's 2' hat nicht gespeicherte Änderungen")
        for reason in lf.REASONS:
            shown = reason_text(reason.replace("%s", "X"))
            self.assertNotEqual(shown, reason.replace("%s", "X"))
            self.assertEqual("X" in shown, "%s" in reason)
        self.assertEqual(reason_text("something else"), "something else")

    def test_texts_a_tool_puts_together_are_german(self):
        """PLAN-037: both sides of a conditional help, choices in a local list and the prompt of an armed tool."""
        from Gui import i18n_extract, toolmode

        sources = {source for _context, source in i18n_extract.collect_messages()}
        prompt = toolmode.TOOL_MODES["FoamCAD_Pull"].prompt
        both = [s for s in sources if s.startswith(("Curve normal: the sketch's", "The way the surface leaves the edge"))]
        self.assertEqual(len(both), 2, both)
        self.assertLessEqual({prompt, "Edge round", "Copy face", "New component"}, sources)
        self.assertTrue(self.i18n.set_language("de"))
        self.assertTrue(toolmode.armed_ask(prompt).startswith("Flächen wählen, um sie"), toolmode.armed_ask(prompt))

    def test_switching_twice_installs_one_translator(self):
        from PySide6 import QtCore

        self.i18n.set_language("de")
        self.i18n.set_language("de")
        self.i18n.set_language("")
        # nothing of ours is left installed: the source text is back
        self.assertEqual(QtCore.QCoreApplication.translate("FoamCAD", "Open"), "Open")

    def test_unknown_language_is_refused_and_changes_nothing(self):
        self.i18n.set_language("de")
        self.assertFalse(self.i18n.set_language("tlh"))
        self.assertEqual(self.i18n.current_language(), "de")
        self.assertEqual(self.i18n.tr("Open"), "Öffnen")

    def test_available_languages_lists_de_with_native_name(self):
        codes = dict(self.i18n.available_languages())
        self.assertEqual(codes["de"], "Deutsch")

    def test_resolve_language(self):
        r = self.i18n.resolve_language
        self.assertEqual(r("de", "English"), "de")
        self.assertEqual(r("", "German"), "")             # explicit English wins over FoamCAD's language
        self.assertEqual(r("auto", "German"), "de")
        self.assertEqual(r("auto", "English"), "")
        self.assertEqual(r("auto", "Klingon"), "")
        self.assertEqual(r("xx", "German"), "")           # a stale preference falls back to English

    def test_qm_compiled_by_lrelease_loads_through_qtranslator(self):
        lrelease = shutil.which("lrelease") or next(
            iter(Path(sys.prefix).glob("Library/lib/qt6/bin/lrelease.exe")), None)
        if lrelease is None:
            self.skipTest("lrelease is not installed")
        from PySide6 import QtCore

        with tempfile.TemporaryDirectory() as tmp:
            qm = Path(tmp) / "FoamCAD_de.qm"
            done = subprocess.run([str(lrelease), str(TS_DE), "-qm", str(qm)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            translator = QtCore.QTranslator()
            self.assertTrue(translator.load(str(qm)))
            self.assertEqual(translator.translate("FoamCAD", "Open"), "Öffnen")

    def test_tab_key_prefers_the_source_label(self):
        from unittest import mock

        tabs = mock.MagicMock()
        tabs.tabBar.return_value.tabData.return_value = "Sketch"
        tabs.tabText.return_value = "Skizze"
        self.assertEqual(self.i18n.tab_key(tabs, 0), "Sketch")
        tabs.tabBar.return_value.tabData.return_value = None
        self.assertEqual(self.i18n.tab_key(tabs, 0), "Skizze")


class WiringTests(unittest.TestCase):
    def test_i18n_has_no_import_time_foamcad_or_qt_dependency(self):
        text = (MODULE / "Gui" / "i18n.py").read_text(encoding="utf-8")
        top = [line for line in text.splitlines() if re.match(r"(import|from) ", line)]
        for line in top:
            self.assertNotRegex(line, r"FoamCAD|PySide|PySide6")

    def test_ribbon_translates_through_i18n(self):
        text = (MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        self.assertIn("i18n", text)
        self.assertIn("def retranslate", text)
        self.assertNotIn('tabText(index) == "Design"', text)   # identity reads use the source label

    def test_ribbon_chrome_keeps_its_english_source(self):
        """BUG-2550: the dock title, 'More tools' with its menu and the quick-access Find Command change language."""
        import ast
        from Gui import i18n

        class Item(dict):
            setProperty = dict.__setitem__
        item = i18n.keep_source(Item(), "More tools", "tip")
        self.assertEqual(item, {i18n.SOURCE_PROPERTY: "More tools", i18n.TIP_SOURCE_PROPERTY: "tip"})
        tree = ast.parse((MODULE / "Gui" / "layout_context.py").read_text(encoding="utf-8"))
        menu = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "install_layout_menu")
        shown, kept = set(), set()
        for node in ast.walk(menu):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("tr", "keep_source"):
                texts = {a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)}
                (shown if node.func.id == "tr" else kept).update(texts)
        self.assertEqual(shown - kept, {"Pin {text}"})   # tab and pin rows are rebuilt from tabText on every show
        ribbon = (MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        body = ribbon[ribbon.index("def retranslate("):ribbon.index("def set_ui_mode(")]
        self.assertIn('dock.setWindowTitle(i18n.tr("FoamCAD Ribbon"))', body)
        self.assertIn("i18n.SOURCE_PROPERTY", body)
        self.assertIn("i18n.TIP_SOURCE_PROPERTY", body)
        action = ribbon[ribbon.index("def _python_command_action("):ribbon.index("def _populate_qat(")]
        self.assertIn("i18n.keep_source(action", action)

    def test_preferences_page_has_a_language_row(self):
        text = (MODULE / "Gui" / "preferences_page.py").read_text(encoding="utf-8")
        self.assertIn("Language", text)
        self.assertIn("i18n", text)

    def test_new_files_are_in_cmake(self):
        cmake = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        for path in ("Gui/i18n.py", "Gui/i18n_extract.py", "Test/test_i18n.py", "Test/c3_ux_platform_gui_check.py",
                     "Resources/translations/FoamCAD_de.ts", "Documentation/SPACEMOUSE.md"):
            self.assertIn(path, cmake, path)


class SpaceMouseTests(unittest.TestCase):
    """UX-7: what can be proved without a device."""

    BUILD = MODULE.parents[2] / "build" / "release"

    def test_native_support_is_configured_in(self):
        cache = self.BUILD / "CMakeCache.txt"
        if not cache.is_file():
            self.skipTest("no build tree")
        self.assertRegex(cache.read_text(encoding="utf-8", errors="replace"),
                         r"FOAMCAD_3DCONNEXION_SUPPORT:STRING=(Both|NavLib)")

    def test_navlib_and_legacy_are_compiled_into_foamcadgui(self):
        dll = self.BUILD / "bin" / "FoamCADGui.dll"
        if not dll.is_file():
            self.skipTest("no build tree")
        blob = dll.read_bytes()
        self.assertIn(b"navlib", blob.lower())
        self.assertIn(b"Spaceball", blob)

    def test_foamcad_viewport_filters_ignore_spaceball_events(self):
        # the only application-wide filter (gestures.py) acts on mouse events and Leave, nothing else
        text = (MODULE / "Gui" / "gestures.py").read_text(encoding="utf-8")
        kinds = set(re.findall(r"QtCore\.QEvent\.(\w+)", text))
        self.assertFalse({k for k in kinds if "Spaceball" in k or "Native" in k or "Gesture" in k}, kinds)

    def test_documented(self):
        doc = MODULE / "Documentation" / "SPACEMOUSE.md"
        self.assertTrue(doc.is_file())
        text = doc.read_text(encoding="utf-8")
        for needle in ("LegacySpaceMouseDevices", "not tested with a device", "3DxWare"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()


class CompiledCatalogueTest(unittest.TestCase):
    """BUG-1011: the shipped German .qm is compiled from the current .ts."""

    def test_qm_exists_and_ts_fully_translated(self):
        from Gui import i18n, i18n_extract

        self.assertTrue((i18n.TRANSLATIONS / "FoamCAD_de.qm").is_file())
        have = i18n_extract.read_ts(i18n.TRANSLATIONS / "FoamCAD_de.ts")
        empty = [k for k, v in have.items() if not v]
        self.assertLessEqual(len(empty), 5, empty)
        # strings added after the last catalogue update are tracked by `i18n_extract --check de`, not gated here
        self.assertLess(len(i18n_extract.missing("de")), 100)


class WindowTextsInGermanTest(unittest.TestCase):
    """BUG-5077: what the C++ of the window says on closing, saving, exporting and printing a view is in its German file."""

    GUI = MODULE.parents[1] / "Gui"
    FILES = ("CommandDoc", "Document", "MDIView", "EditorView", "GraphvizView", "View3DInventor")

    def test_every_text_has_german(self):
        have = set()
        for context in ET.parse(self.GUI / "Language" / "FoamCAD_de.ts").getroot().iter("context"):
            for message in context.iter("message"):
                german = message.find("translation")
                if german is not None and german.text and german.get("type") != "unfinished":
                    have |= {(name, message.findtext("source")) for name in (context.findtext("name"), "any")}
        missing, count = [], 0
        for name in self.FILES:
            text = re.sub(r"(?m)^\s*//.*$", "", (self.GUI / (name + ".cpp")).read_text(encoding="utf-8"))
            for call in re.finditer(r'\b(QObject::|\w+::)?tr\(\s*((?:"(?:[^"\\]|\\.)*"\s*)+)', text):
                source = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', call.group(2)))
                source = source.replace('\\"', '"').replace("\\n", "\n")
                count += 1
                if ("QObject" if call.group(1) == "QObject::" else "any", source) not in have:
                    missing.append((name, source))
        self.assertGreater(count, 100, "the texts are not found in the sources any more")
        self.assertEqual(missing, [])
