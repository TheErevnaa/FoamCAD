# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5018: what the kernel says (a refusal, a warning, a note) reads in German in a German window; English stays
word for word as the kernel wrote it. BUG-5017: Curve > Project and the BIM Project are two words in German.

Runs in plain CPython with PySide6 (offscreen). The kernel under ``foamcad/`` is read as source, not imported.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import i18n, i18n_extract, kernel_texts, ribbon_spec  # noqa: E402

HOW = ("write the German into Resources/translations/FoamCAD_de.ts (new sources: python Gui/kernel_texts.py --update "
       "de <file.json with {wording: German}>, then python Gui/i18n_extract.py --update de) and compile the .qm")
OFF_FACE = ("the hole centre is 20 mm off the selected face; pick the face the centre lies on, or type a centre on "
            "this face")
OFF_FACE_DE = ("Die Bohrungsmitte liegt 20 mm neben der gewählten Fläche; wählen Sie die Fläche, auf der die Mitte "
               "liegt, oder geben Sie eine Mitte auf dieser Fläche ein")


def _qt_app():
    with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
        from PySide6 import QtWidgets

        return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class Coverage(unittest.TestCase):
    def test_a_new_refusal_needs_german(self):
        new = kernel_texts.open_wordings()
        self.assertFalse(new, "kernel texts without German; %s:\n%s" % (HOW, "\n".join(
            "%s:%d %s" % (*place[:2], wording) for wording, place in new.items())))

    def test_the_check_sees_a_new_refusal(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "cad" / "hole.py"
            source.parent.mkdir()
            source.write_text('def check(gap, name):\n'
                              '    if gap:\n'
                              '        raise ValueError(f"CAD.HOLE: the drill {name} misses the part by {gap:g} mm")\n',
                              encoding="utf-8")
            self.assertEqual(list(kernel_texts.open_wordings(folder)), ["the drill {1} misses the part by {2} mm"])

    def test_texts_no_window_can_bring_up_need_no_german(self):
        def said(line, name="cad/hole.py"):
            with tempfile.TemporaryDirectory() as folder:
                source = Path(folder, name)
                source.parent.mkdir(parents=True)
                source.write_text("def check(gap, name):\n    %s\n" % line, encoding="utf-8")
                return list(kernel_texts.open_wordings(folder))

        for line in ('if not isinstance(name, (list, tuple)):\n        raise ValueError("the holes must be a list")',
                     'if not all(isinstance(n, str) for n in name):\n        raise ValueError("each hole is a name")',
                     'if isinstance(gap, bool):\n        raise ValueError("the gap is no yes or no")',
                     'raise TypeError("the gap lost its unit")',
                     'raise ValueError("internal: the drill was not made")',
                     'raise ValueError(f"unknown keys {name} in the hole")',
                     """raise ValueError("each hole must be a {'at', 'size'} mapping")"""):
            self.assertEqual(said(line), [], line)
        self.assertEqual(said('raise ValueError("the copy is not ready")', "replica/pool.py"), [])
        for line in ('if not isinstance(gap, (int, float)):\n        raise ValueError("the gap must be a number")',
                     'if not isinstance(name, str) or not name:\n        raise ValueError("the hole has no name")',
                     'raise ValueError("the gap is too wide")',
                     'raise ValueError("wrong gap")'):
            self.assertEqual(len(said(line)), 1, line)
        self.assertEqual(len(said('raise ValueError("the copy is not ready")', "replica/task_pool.py")), 1)

    def test_every_wording_of_the_table_is_a_kernel_text_with_german(self):
        known = json.loads(kernel_texts.TABLE.read_text(encoding="utf-8"))
        table = known["wordings"]
        self.assertGreater(len(table), 5000)
        self.assertEqual(known["without_german"], {}, HOW)
        self.assertFalse(set(table) - set(kernel_texts.wordings()), "no longer in foamcad/; %s" % HOW)
        german = i18n_extract.read_ts(i18n_extract.TRANSLATIONS / "FoamCAD_de.ts")
        for wording in table:
            text = german.get(("FoamCAD", wording))
            self.assertTrue(text, wording)
            values = ["<%d>" % n for n in range(1, 25)]
            said, asked = text.format(None, *values), wording.format(None, *values)  # a wrong brace raises here
            for value in values:
                self.assertEqual(said.count(value), asked.count(value), wording)


class German(unittest.TestCase):
    def setUp(self):
        _qt_app()
        self.addCleanup(i18n.set_language, "")
        self.assertTrue(i18n.set_language("de"))

    def test_a_refusal_with_its_values(self):
        self.assertEqual(i18n.kernel_words(ValueError(OFF_FACE)), OFF_FACE_DE)

    def test_the_first_letter_may_be_a_capital(self):
        self.assertEqual(i18n.kernel_words(OFF_FACE[:1].upper() + OFF_FACE[1:]), OFF_FACE_DE)

    def test_the_code_in_front_stays(self):
        self.assertEqual(i18n.kernel_words("CAD.HOLE: " + OFF_FACE), "CAD.HOLE: " + OFF_FACE_DE)

    def test_two_sentences(self):
        self.assertEqual(
            i18n.kernel_words("height must be greater than zero. The profile is a straight line in space; it has no "
                              "plane. Sketch it on a plane, or pass a sketch"),
            "Die Höhe muss größer als null sein. Das Profil ist eine gerade Linie im Raum und hat keine Ebene. "
            "Skizzieren Sie es auf einer Ebene, oder wählen Sie eine Skizze")

    def test_two_texts_whose_first_has_a_colon(self):
        """PLAN-038 F-2-12: "Fill could not close ...: ..." with a sentence after it stayed English."""
        first = ("Fill could not close the gap left by removing Face3: the faces around it cannot be extended or "
                 "joined into a closed solid. Select the whole feature (every face of the hole, round or boss), or "
                 "remove fewer faces at a time. The body is unchanged.")
        german = i18n.kernel_words(first)
        self.assertTrue(german.startswith("Füllen konnte"), german)
        for last in ("The previous revision is preserved.", "The model is unchanged."):
            self.assertEqual(i18n.kernel_words(first + " " + last), german + " Das Modell bleibt unver\u00e4ndert.")

    def test_the_rows_of_the_relations_list(self):
        """PLAN-038 F-2-12, as ``foamcad.direct.relations`` writes them."""
        for row, want in (
                ("Symmetric planes: Face1 and Face6", "Symmetrische Ebenen: Face1 und Face6"),
                ("Symmetric: Face1 and Face6 (r 2.5)", "Symmetrisch: Face1 und Face6 (r 2.5)"),
                ("Tangent: Face1 and Face6", "Tangential: Face1 und Face6"),
                ("Equal radius: 4 x r 2.5", "Gleicher Radius: 4 x r 2.5"),
                ("Coaxial: Face3 (r 3), Face4 (r 5)", "Koaxial: Face3 (r 3), Face4 (r 5)"),
                ("Bolt circle: 4 x hole r 3 equally spaced on pitch diameter 40",
                 "Lochkreis: 4 x Bohrung r 3 gleichmäßig verteilt auf Teilkreisdurchmesser 40"),
                ("Concentric: outer wall Face3, Face4 with bolt circle",
                 "Konzentrisch: Außenwand Face3, Face4 mit Lochkreis"),
                ("Slot: Face3 and Face7 (r 3, ends 20 apart)", "Nut: Face3 und Face7 (r 3, Enden 20 auseinander)")):
            self.assertEqual(i18n.kernel_words(row), want)
            i18n.set_language("")
            self.assertEqual(i18n.kernel_words(row), row)
            i18n.set_language("de")

    def test_a_value_is_no_second_message(self):
        """"{1} has no solid" is not taken for two sentences, the first of them unknown."""
        self.assertEqual(i18n.kernel_words("The moon is made of cheese; it is so. Body has no solid"),
                         "The moon is made of cheese; it is so. Body hat keinen Volumenkörper")

    def test_what_opening_a_file_of_an_earlier_version_says(self):
        """BUG-5054: the file's name in front, the reason of a repair that did not work inside."""
        said = i18n.kernel_words(
            "[FoamCAD] Flansch 2.1: 3 shape(s) were saved by an earlier version without reliable edge names, and could "
            "not be repaired (Fusion came out different). Nothing was changed; fillets on them may be lost at the next "
            "edit.\n")
        self.assertTrue(said.startswith("[FoamCAD] Flansch 2.1: 3 Form(en) wurden"), said)
        self.assertIn("(Fusion ergab eine andere Form). Es wurde nichts geändert;", said)

    def test_a_row_of_the_list_of_what_is_out_of_date(self):
        """Its reason and what to do next are values of a dict; the publish refusal puts both into one sentence."""
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "cfd" / "derived.py"
            source.parent.mkdir()
            source.write_text('def stale(name):\n    return [{"object": name, "because": f"the lid {name} is gone"}]\n', encoding="utf-8")
            self.assertEqual(list(kernel_texts.open_wordings(folder)), ["the lid {1} is gone"])
        self.assertEqual(
            i18n.kernel_words("body Fluid is out of date: its wall Duct is gone. Next: define the zone again on Air, or delete Zone"),
            "Körper Fluid ist veraltet: seine Wand Duct gibt es nicht mehr. Als Nächstes: die Zone auf Air neu festlegen oder Zone löschen")

    def test_a_refusal_inside_a_refusal(self):
        self.assertEqual(i18n.kernel_words("Pull preview refused: height must be greater than zero"),
                         "Die Vorschau von Ziehen wurde abgelehnt: Die Höhe muss größer als null sein")

    def test_a_colon_in_brackets(self):
        """F-11-27: the finding of a body whose rebuild failed, with the error of the shape kernel."""
        said = i18n.kernel_words(
            "Round could not be rebuilt (BRep_API: command not done), so its shape is not the one the model describes. "
            "Next: undo the last change, or correct or suppress the feature, then publish again")
        self.assertTrue(said.startswith("Round konnte nicht neu berechnet werden (BRep_API: command not done); "), said)
        self.assertIn("Als Nächstes: Machen Sie", said)

    def test_a_round_whose_radius_is_too_small(self):
        """BUG-5051: the sentence the Fillet panel shows, with the radius that works."""
        said = i18n.kernel_words(
            "The round could not be built: a ball of radius 0.02 mm is too small for these loops (118.4 mm round in "
            "all): it would trace 11840 stations (limit 600, about 4 min of work); use a radius of at least 0.395 mm.")
        self.assertTrue(said.startswith("Die Verrundung"), said)
        self.assertIn("0.395 mm", said)
        self.assertNotIn("radius of at least", said)

    def test_the_kernels_word_for_a_part_of_the_shape(self):
        self.assertEqual(i18n.kernel_words("the start tangent is a zero vector; give it a direction"),
                         "Tangente (Start) ist ein Nullvektor; geben Sie eine Richtung an")
        self.assertEqual(i18n.kernel_words("start"), "start")  # a name alone, for example of a parameter

    def test_an_unknown_text_stays(self):
        for text in ("the moon is made of cheese", "Body", "", "Die Fläche ist nicht eben; wählen Sie eine andere"):
            self.assertEqual(i18n.kernel_words(text), text)

    def test_every_wording_finds_its_own_german(self):
        """No wording is taken for a more general one ("{1} is not planar") with half the text as its value."""
        for wording in json.loads(kernel_texts.TABLE.read_text(encoding="utf-8"))["wordings"]:
            values = ["%dx" % n for n in range(3, 3 + wording.count("{"))]
            self.assertEqual(kernel_texts.translated(wording.format(None, *values)),
                             i18n.tr(wording).format(None, *values))

    def test_the_card_and_the_status_line_of_a_refused_step(self):
        from foamcad.facade.envelope import CommandResult, LifecycleState
        from Gui import result_text

        result = CommandResult(status=LifecycleState.FAILED, command_id="CAD.HOLE", message="CAD.HOLE: " + OFF_FACE)
        self.assertIn(OFF_FACE_DE, result_text.report_line(result))
        self.assertEqual(result.message, "CAD.HOLE: " + OFF_FACE)  # what MCP answers is the kernel's English


class English(unittest.TestCase):
    def test_nothing_changes(self):
        i18n.set_language("")
        for text in (OFF_FACE, "CAD.HOLE: " + OFF_FACE, " a\n", "100% {x} of it"):
            self.assertEqual(i18n.kernel_words(ValueError(text)), text)
        self.assertEqual(i18n.kernel_words(None), "")


class ProjectLabel(unittest.TestCase):
    """BUG-5017."""

    def labels(self):
        buttons = [b for _tab, _group, b in ribbon_spec.iter_buttons()]
        return {b.action: i18n.tr_label(b) for b in buttons
                if b.action in ("FoamCAD_CurveProject", "FoamCAD_BimProject")}

    def test_two_words_in_german_and_one_in_english(self):
        _qt_app()
        self.addCleanup(i18n.set_language, "")
        i18n.set_language("")
        self.assertEqual(set(self.labels().values()), {"Project"})
        i18n.set_language("de")
        want = {"FoamCAD_CurveProject": "Projizieren", "FoamCAD_BimProject": "Projekt"}
        self.assertEqual(self.labels(), want)
        with tempfile.TemporaryDirectory() as folder:  # the .ts answers the same without a compiled catalogue
            name = "FoamCAD_de.ts"
            Path(folder, name).write_bytes((i18n.TRANSLATIONS / name).read_bytes())
            i18n.set_language("")
            self.assertTrue(i18n.set_language("de", Path(folder)))
            self.assertEqual(self.labels(), want)

    def test_every_meaning_names_a_ribbon_command(self):
        actions = {b.action for _tab, _group, b in ribbon_spec.iter_buttons()}
        self.assertLessEqual(set(i18n.LABEL_MEANINGS), actions)

    def test_a_catalogue_keeps_the_comment(self):
        key = i18n.message_key("Project", "the verb")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "FoamCAD_xx.ts"
            want = {("FoamCAD", key): "Projizieren", ("FoamCAD", "Project"): "Projekt"}
            i18n_extract.write_ts(path, "xx", dict.fromkeys(want, ()), want)
            self.assertEqual(i18n_extract.read_ts(path), want)
            self.assertIn("<comment>the verb</comment>", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
