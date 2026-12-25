# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2459 (A): a translated control shows ``tr(label)`` and carries the untranslated value.

Each pattern is run with a translator that changes every string (``"x"`` -> ``"«x»"``): what is shown
changes, the value that reaches the facade does not. A static check then holds every reader of a
translated combo in Gui/ to the value (``currentData()`` / ``itemData()``), never the shown text.
Runs in plain CPython with PySide6 (offscreen); FoamApp / FoamGui are stubbed.
"""
from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import commands_assembly_mates, preferences_page, ribbon_spec, surface_params
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def changed(text):
    """The change-every-string translator."""
    return "«%s»" % text


def _qt():
    from PySide6 import QtCore, QtWidgets

    if QtCore.QCoreApplication.instance() is None:
        with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
            QtWidgets.QApplication([])
    return QtWidgets


class ValueCarrierTests(unittest.TestCase):
    def test_combo_shows_translation_and_carries_the_value(self):
        """Pattern 1, ``addItem(tr(label), value)`` read with ``currentData()`` (assembly mates, rules
        normal axis, update modes, re-import policy)."""
        QtWidgets = _qt()
        with mock.patch.object(commands_assembly_mates, "tr", changed):
            box = commands_assembly_mates._combo(QtWidgets, None, "Kind", [("Rigid", "rigid"), "Revolute"])
        self.assertEqual([box.itemText(i) for i in range(box.count())], ["«Rigid»", "«Revolute»"])
        box.setCurrentIndex(box.findData("Revolute"))
        self.assertEqual(box.currentData(), "Revolute")
        self.assertEqual(commands_assembly_mates._combo(QtWidgets, None, "Occ", ["Body001"], translate=False)
                         .itemText(0), "Body001")

    def test_choice_setting_is_stored_by_index(self):
        """Pattern 2, an index-read choice (Preferences): the stored value is the code at the index."""
        QtWidgets = _qt()
        pyside = types.ModuleType("PySide")  # FoamCAD's PySide shim, as the running app provides it
        pyside.QtWidgets = QtWidgets
        with mock.patch.object(preferences_page, "tr", changed), patch_modules({"PySide": pyside}):
            widget = preferences_page._widget(None, preferences_page.MODES, "Interface mode", None)
        self.assertIsInstance(widget, QtWidgets.QComboBox)
        self.assertEqual(widget.itemText(1), "«Advanced»")
        widget.setCurrentIndex(1)
        self.assertEqual(preferences_page.MODES[widget.currentIndex()], "advanced")

    def test_word_table_translates_the_words_not_the_codes(self):
        """Pattern 3, ``tr(TABLE.get(code, code))``: the reason is translated, the decision uses the codes."""
        with mock.patch.object(surface_params, "tr", changed):
            with self.assertRaises(ValueError) as caught:
                surface_params.blend_surface({"second": [{"ref": "Box.Edge1"}]}, {})
        self.assertIn("«first»", str(caught.exception))
        # ribbon_spec is pure data: the decision is in codes, ribbon.py words it through tr()
        self.assertEqual(ribbon_spec.draft_selection_problem("Draft_Split", [frozenset({"shape"})]),
                         ("mismatch", ("wire",)))
        self.assertIsNone(ribbon_spec.draft_selection_problem("Draft_Split", [frozenset({"wire"})]))
        self.assertFalse(hasattr(ribbon_spec, "tr"))

    def test_raised_message_is_translated_and_the_payload_is_not(self):
        """Pattern 4, a refusal message: translated; the parameters sent to the facade keep their codes."""
        rows = {"start_face": [{"ref": "Box.Face1"}]}
        values = {"start": "Tangent", "start_weight": 1.0}
        with mock.patch.object(surface_params, "tr", changed):
            spec = surface_params._condition(rows, values, "start")
            with self.assertRaises(ValueError) as caught:
                surface_params._condition({}, values, "start")
        self.assertEqual(spec, {"condition": "tangent", "weight": 1.0, "face": "Box.Face1"})
        self.assertIn("«start»", str(caught.exception))

    def test_fixed_facade_text_is_translated_where_shown(self):
        """Pattern 6, a fixed facade / worker text (the repair warning, a cancelled job's reason): the facade
        keeps it English; the panel shows it translated, its numbers kept; any other text is shown as it is."""
        from Gui import result_text  # noqa: PLC0415
        warning = ("DIRECT.PULL.PLANAR: Body's tolerances were repaired: max 3.618 mm -> 0.02445 mm, volume change "
                   "1.2e-07 (relative), 4 vertex(es) moved onto their edges")
        with mock.patch.object(result_text, "tr", changed):
            shown = result_text.plain_message(warning)
            self.assertEqual(result_text.facade_text("cancelled while running"), "«cancelled while running»")
            self.assertEqual(result_text.facade_text("a worker said something new"), "a worker said something new")
        self.assertTrue(shown.startswith("«Pull planar»: «Body's tolerances were repaired: max 3.618 mm -> 0.0244"),
                        shown)
        self.assertIn("4 vertex(es)", shown)
        self.assertEqual(result_text.plain_message(warning), warning.replace("DIRECT.PULL.PLANAR", "Pull planar"))


    def test_revolve_crossing_refusal_is_translated_after_its_code(self):
        """BUG-2480's crossing refusal reaches the panel as ``CAD.REVOLVE: the profile ...``: the code stays,
        the fixed wording is translated with its names and coordinates kept."""
        from Gui import result_text  # noqa: PLC0415
        refusal = ("CAD.REVOLVE: the profile Sketch crosses its revolve axis (the Z axis through (0, 0, 0) mm) from "
                   "(1, 0, 0) to (-2, 0, 3.5) mm. A revolved profile must lie on one side of its axis (it may touch "
                   "it): move the axis (axis_base) or the profile")
        with mock.patch.object(result_text, "tr", changed):
            shown = result_text.facade_text(refusal)
        self.assertTrue(shown.startswith("CAD.REVOLVE: «the profile Sketch crosses"), shown)
        self.assertIn("(-2, 0, 3.5) mm", shown)
        self.assertEqual(result_text.facade_text(refusal), refusal)

    def test_choice_values_are_in_the_catalogue(self):
        """choice_combo draws ``tr(value)``: the catalogue collects an OptionField's choices (through a module
        constant) and the literal items added to a choice combo, so neither stays English under translation."""
        from Gui import i18n_extract  # noqa: PLC0415
        sources = {source for _context, source in i18n_extract.collect_messages()}
        for value in ("Up To Face", "Two Sides", "Picked edge", "Blocked", "Abandoned", "World"):
            self.assertIn(value, sources)

    def test_region_role_is_drawn_translated_and_kept_as_its_code(self):
        """A region role (SemanticRole code): the row and the facade request keep the code; the region table, the
        Classify menu, the readouts and the merge refusal draw ``role_text(code)``. Every code has a word, and the
        words (and the joined Keep-structure help, looked up whole) are in the catalogue."""
        from Gui import i18n_extract, panel, result_text  # noqa: PLC0415
        from foamcad.semantic.region import SemanticRole  # noqa: PLC0415
        self.assertEqual(set(result_text.ROLE_WORDS) - {"unassigned face"}, {role.value for role in SemanticRole})
        wall = {"sem_id": "surfreg_1", "role": "wall"}
        inlet = {"sem_id": "surfreg_2", "role": "inlet"}
        with mock.patch.object(result_text, "tr", changed):
            self.assertEqual(result_text.role_text("wall"), "«wall»")
            self.assertEqual(result_text.role_text("unassigned face"), "«unassigned face»")
            self.assertEqual(result_text.role_text("made_up"), "made_up")
            with self.assertRaises(ValueError) as caught:
                panel.merge_request(wall, [wall, inlet])
        self.assertIn("«inlet», «wall»", str(caught.exception))
        self.assertEqual(panel.merge_request(wall, [wall, dict(inlet, role="wall")]),
                         ("SEM.SURFACE.MERGE", {"into": "surfreg_1", "regions": ["surfreg_2"]}))
        self.assertEqual((wall["role"], inlet["role"]), ("wall", "inlet"))
        sources = {source for _context, source in i18n_extract.collect_messages()}
        self.assertLessEqual(set(result_text.ROLE_WORDS.values()), sources)
        self.assertTrue(any(s.startswith("Group the bodies") and s.endswith("no assembly to keep.") for s in sources))

def _pyside(QtWidgets):
    """FoamCAD's PySide shim, as the running app provides it."""
    from PySide6 import QtCore, QtGui

    shim = types.ModuleType("PySide")
    shim.QtCore, shim.QtGui, shim.QtWidgets = QtCore, QtGui, QtWidgets
    return shim


class ChoiceFieldTests(unittest.TestCase):
    """Pattern 5, an OptionField "choice" (BUG-2459 part 2): drawn as ``tr(value)``, read as the value by every
    reader (currentText / itemText / findText / setCurrentText), so a form commits the same facade parameters
    in any language."""

    def setUp(self):
        self.QtWidgets = _qt()
        # BUG-4911: not in a second `with _STUBS`: setUpModule holds them, and leaving the inner one took them out for
        # the rest of the module, so a later import made a second options_host next to a solid_options that stayed.
        from Gui import options_host, solid_options
        self.host, self.solid = options_host, solid_options
        patcher = patch_modules({"PySide": _pyside(self.QtWidgets)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _form(self, translator, kind="pad"):
        with mock.patch.object(self.host, "tr", translator):
            fields = [f for f in self.solid.fields(kind) if f.kind in ("choice", "bool")]  # numbers need FoamApp
            pairs = {f.name: self.host._widget_for(f, None) for f in fields}
        return fields, pairs

    def test_choice_combo_is_drawn_translated_and_read_as_the_value(self):
        fields, pairs = self._form(changed)
        end = pairs["end_condition"][0]
        drawn = self.QtWidgets.QComboBox.itemText(end, 0)
        self.assertEqual(drawn, changed(end.itemText(0)))
        end.setCurrentText("Up To Face")
        self.assertEqual(end.currentText(), "Up To Face")
        self.assertEqual(end.findText("Through All"), self.solid.END_CONDITIONS.index("Through All"))
        seen = []
        end.currentIndexChanged.connect(lambda *_: seen.append(end.currentText()))
        end.setCurrentText("Through All")
        self.assertEqual(seen, ["Through All"])
        end.clear()
        with mock.patch.object(self.host, "tr", changed):
            end.addItems(["Dimension"])  # a reader that refills the list keeps value and drawing apart
        self.assertEqual((end.currentText(), self.QtWidgets.QComboBox.itemText(end, 0)),
                         ("Dimension", changed("Dimension")))

    def test_option_card_commits_the_same_facade_parameters_under_translation(self):
        def committed(translator):
            fields, pairs = self._form(translator)
            for name, value in (("end_condition", "Through All"), ("direction", self.solid.PROFILE_NORMAL)):
                if name in pairs:
                    pairs[name][0].setCurrentText(value)
            values = {f.name: f.default for f in self.solid.fields("pad")}
            values.update({f.name: self.host._value(f, pairs[f.name]) for f in fields})
            raws = {f.name: self.host._raw(f, pairs[f.name]) for f in fields}
            return self.solid.build_params("pad", values), values, raws

        english, translated = committed(lambda text: text), committed(changed)
        self.assertEqual(translated[0], english[0])
        self.assertEqual(translated[0]["end_condition"], "through_all")
        self.assertEqual(translated[2], english[2], "the remembered values differ under translation")
        fields, pairs = self._form(changed)
        end = next(f for f in fields if f.name == "end_condition")
        self.host._set_raw(end, pairs["end_condition"], translated[2]["end_condition"])
        self.assertEqual(pairs["end_condition"][0].currentText(), "Through All")


class NoChoiceReaderListensToTheDrawnText(unittest.TestCase):
    def test_no_option_field_combo_connects_current_text_changed(self):
        """``currentTextChanged`` carries the drawn (translated) text of a choice field: readers of a form's
        field combo connect ``currentIndexChanged`` and read ``currentText()`` (the value)."""
        offenders = []
        for path in sorted((MODULE / "Gui").glob("*.py")):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "currentTextChanged" in line and ("_foamcad_fields" in line or "fields[" in line
                                                     or "dock_combo" in line):
                    offenders.append("%s:%d" % (path.name, number))
        self.assertEqual(offenders, [], "a choice field read through its drawn text:\n" + "\n".join(offenders))


# ------------------------------------------------------------------ BUG-2459 remainder: every fixed word list

#: Lists that are not words: unit symbols, axis and plane names (the same in every language).
_SYMBOLS = {"mm", "cm", "m", "in", "ft", "deg", "rad", "XY", "XZ", "YZ"}
#: Fixed lists shown untranslated on purpose, with the reason.
_EXEMPT = {"CLASS_CHOICES": "IFC schema class names (IfcWall ...) are identifiers; IFC tools show them as is"}
_CHOICE_FACTORIES = ("choice_combo", "_choice_combo")


def _is_word(text) -> bool:
    import re  # noqa: PLC0415

    return (isinstance(text, str) and text not in _SYMBOLS and re.fullmatch(r"[+-]?[XYZ]", text) is None
            and re.search(r"[A-Za-z]{2,}", text) is not None)


def _strings(node):
    if isinstance(node, (ast.Tuple, ast.List)) and node.elts:
        if all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
            return [e.value for e in node.elts]
        if all(isinstance(e, ast.Tuple) and e.elts and isinstance(e.elts[0], ast.Constant) for e in node.elts):
            return [[x.value if isinstance(x, ast.Constant) else None for x in e.elts] for e in node.elts]
    if isinstance(node, ast.Dict) and node.keys and all(isinstance(k, ast.Constant) for k in node.keys):
        return [k.value for k in node.keys]
    return None


class _Constants:
    """Module-level string lists of Gui/ and foamcad/ modules, by file, read with ast (nothing imported)."""

    def __init__(self):
        self.cache = {}

    def of(self, path):
        if path not in self.cache:
            table = {}
            if path is not None and path.is_file():
                for n in ast.parse(path.read_text(encoding="utf-8")).body:
                    if isinstance(n, ast.Assign):
                        targets = n.targets
                    elif isinstance(n, ast.AnnAssign) and n.value is not None:
                        targets = [n.target]
                    else:
                        continue
                    found = _strings(n.value)
                    for t in targets:
                        if isinstance(t, ast.Name) and found is not None:
                            table[t.id] = found
            self.cache[path] = table
        return self.cache[path]


def _module_path(name, level):
    parts = name.split(".") if name else []
    if not parts:
        return None
    if level:  # Gui-relative
        return MODULE / "Gui" / ("/".join(parts) + ".py")
    if parts[0] == "foamcad":
        base = MODULE.joinpath(*parts)
        return base.with_suffix(".py") if base.with_suffix(".py").is_file() else base / "__init__.py"
    candidate = MODULE / "Gui" / (name + ".py")
    return candidate if candidate.is_file() else None


def _fills(path, constants):
    """(line, receiver, translated, choice, exempt, words) for every addItem/addItems in a file whose text is a
    fixed list of strings: translated = the text goes through tr(), choice = the receiver came from choice_combo,
    words = the items that are words."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names, modules = dict(constants.of(path)), {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            source = _module_path(n.module or "", n.level)
            for a in n.names:
                as_module = _module_path(((n.module + ".") if n.module else "") + a.name, n.level)
                if as_module is not None and as_module.is_file():
                    modules[a.asname or a.name] = as_module
                elif source is not None and a.name in constants.of(source):
                    names[a.asname or a.name] = constants.of(source)[a.name]
        elif isinstance(n, ast.Import):
            for a in n.names:
                target = _module_path(a.name, 0)
                if target is not None:
                    modules[a.asname or a.name.split(".")[-1]] = target

    def resolve(node, loops):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("list", "tuple") and node.args:
            return resolve(node.args[0], loops)
        if isinstance(node, ast.BinOp):
            left, right = resolve(node.left, loops), resolve(node.right, loops)
            return (left or []) + (right or []) if (left or right) else None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        found = _strings(node)
        if found is not None:
            return found
        if isinstance(node, ast.Name):
            return loops.get(node.id) or names.get(node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in modules:
            return constants.of(modules[node.value.id]).get(node.attr)
        if isinstance(node, ast.ListComp) and isinstance(node.elt, ast.Name):
            gen = node.generators[0]
            values = resolve(gen.iter, loops)
            if values and isinstance(gen.target, ast.Tuple):
                index = [getattr(e, "id", None) for e in gen.target.elts].index(node.elt.id)
                return [row[index] for row in values if isinstance(row, list)]
            return values
        return None

    def translated(node):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("tr", "trn"):
            return True
        if isinstance(node, ast.ListComp):
            return translated(node.elt)
        return isinstance(node, (ast.List, ast.Tuple)) and bool(node.elts) and all(translated(e) for e in node.elts)

    def factory(call):
        if getattr(call.func, "id", "") == "named" and call.args and isinstance(call.args[0], ast.Call):
            call = call.args[0]
        return getattr(call.func, "id", getattr(call.func, "attr", "")) in _CHOICE_FACTORIES

    out = []
    for func in (n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))):
        choice, loops = set(), {}
        for n in ast.walk(func):
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and factory(n.value):
                choice.update(ast.unparse(t) for t in n.targets)
            if isinstance(n, ast.For):
                rows = resolve(n.iter, {})
                if rows and isinstance(n.target, ast.Tuple):
                    for i, e in enumerate(n.target.elts):
                        if isinstance(e, ast.Name):
                            loops[e.id] = [r[i] for r in rows if isinstance(r, list) and i < len(r)]
                elif rows and isinstance(n.target, ast.Name):
                    loops[n.target.id] = [r if isinstance(r, str) else r[0] for r in rows]
        for n in ast.walk(func):  # a name also assigned outside a loop is not that loop's value
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    loops.pop(getattr(t, "id", None), None)
        for n in ast.walk(func):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr in ("addItem", "addItems") and n.args):
                continue
            items = resolve(n.args[0], loops)
            if not items:
                continue
            items = [i if isinstance(i, str) else (i[0] if isinstance(i, list) else None) for i in items]
            arg = n.args[0]
            exempt = (arg.id if isinstance(arg, ast.Name) else arg.attr if isinstance(arg, ast.Attribute)
                      else None) in _EXEMPT
            receiver = ast.unparse(n.func.value)
            out.append((n.lineno, receiver, translated(arg), receiver in choice, exempt,
                        [i for i in items if _is_word(i)]))
    return out


def _choice_receivers(func):
    return {ast.unparse(t) for n in ast.walk(func) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
            and getattr(n.value.func, "id", getattr(n.value.func, "attr", "")) in _CHOICE_FACTORIES
            for t in n.targets}


class FixedWordListTests(unittest.TestCase):
    """BUG-2459 remainder: no combo in Gui/ draws a fixed word list untranslated, and none is read by its drawn
    text.  A fixed list (a literal, a module constant here or in the module it comes from, or a loop over one) of
    words is drawn through tr() -- by choice_combo, or tr(word) with the word as data -- unless it is a symbol list
    (units, axes, planes) or listed in _EXEMPT with its reason."""

    def test_no_fixed_word_list_is_drawn_untranslated(self):
        constants, offenders = _Constants(), []
        for path in sorted((MODULE / "Gui").glob("*.py")):
            for line, receiver, translated, choice, exempt, words in _fills(path, constants):
                if words and not (translated or choice or exempt):
                    offenders.append(f"{path.name}:{line} {receiver} draws {words[:4]} untranslated")
        self.assertEqual(offenders, [], "a fixed word list drawn untranslated:\n" + "\n".join(offenders))

    def test_no_choice_combo_is_read_by_its_drawn_text(self):
        """currentTextChanged carries what is drawn: a choice combo's readers take currentIndexChanged."""
        offenders = []
        for path in sorted((MODULE / "Gui").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for func in (n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))):
                choice = _choice_receivers(func)
                offenders += [f"{path.name}:{n.lineno} {ast.unparse(n.value)}.currentTextChanged"
                              for n in ast.walk(func) if isinstance(n, ast.Attribute)
                              and n.attr == "currentTextChanged" and ast.unparse(n.value) in choice]
        self.assertEqual(offenders, [], "a choice combo read through its drawn text:\n" + "\n".join(offenders))

    def test_a_translated_word_list_without_values_is_read_by_index(self):
        """``addItems([tr(...), ...])`` keeps no value: such a combo is read by currentIndex, never currentText."""
        offenders = []
        for path in sorted((MODULE / "Gui").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for func in (n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))):
                filled = {ast.unparse(n.func.value) for n in ast.walk(func) if isinstance(n, ast.Call)
                          and isinstance(n.func, ast.Attribute) and n.func.attr == "addItems" and n.args
                          and isinstance(n.args[0], (ast.List, ast.Tuple, ast.ListComp))
                          and any(isinstance(e, ast.Call) and getattr(e.func, "id", "") == "tr"
                                  for e in ast.walk(n.args[0]))} - _choice_receivers(func)
                offenders += [f"{path.name}:{n.lineno} {ast.unparse(n.func.value)}.currentText()"
                              for n in ast.walk(func) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                              and n.func.attr == "currentText" and ast.unparse(n.func.value) in filled]
        self.assertEqual(offenders, [], "a translated word list read by its drawn text:\n" + "\n".join(offenders))

    def test_the_scanner_sees_a_fixed_word_list(self):
        import tempfile  # noqa: PLC0415

        source = ("WORDS = ('any', 'blind')\nUNITS = ('mm', 'in')\n"
                  "def f(QtGui, tr):\n    a = QtGui.QComboBox()\n    a.addItems(WORDS)\n"
                  "    b = QtGui.QComboBox()\n    b.addItems(UNITS)\n"
                  "    c = _choice_combo(None)\n    c.addItems(WORDS)\n"
                  "    for label, value in (('Keep', 'k'), ('Drop', 'd')):\n        a.addItem(label, value)\n")
        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / "probe.py"
            probe.write_text(source, encoding="utf-8")
            rows = {line: (translated or choice or exempt, words)
                    for line, _r, translated, choice, exempt, words in _fills(probe, _Constants())}
        self.assertEqual(rows[5], (False, ["any", "blind"]))
        self.assertEqual(rows[7][1], [])
        self.assertTrue(rows[9][0])
        self.assertEqual(rows[11], (False, ["Keep", "Drop"]))


def _translated(call) -> bool:
    arg = call.args[0] if call.args else None
    return isinstance(arg, ast.Call) and getattr(arg.func, "id", "") in ("tr", "trn")


class ReaderTakesTheValueTests(unittest.TestCase):
    def test_no_translated_combo_is_read_by_its_text(self):
        """Every combo filled with ``addItem(tr(...), value)`` is read by value, not ``currentText()``."""
        offenders = []
        for path in sorted((MODULE / "Gui").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for func in (n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))):
                filled, read = set(), []
                for node in ast.walk(func):
                    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and isinstance(node.func.value, ast.Name)):
                        continue
                    name = node.func.value.id
                    if node.func.attr == "addItem" and len(node.args) == 2 and _translated(node):
                        filled.add(name)
                    elif node.func.attr == "currentText":
                        read.append((name, node.lineno))
                offenders += [f"{path.name}:{line} {name}.currentText()" for name, line in read if name in filled]
        self.assertEqual(offenders, [], "a translated combo read by its shown text:\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
