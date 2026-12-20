# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-29 (M6): diagnostics -- refusal next actions, per-command help, the local support bundle.

Plain CPython (no FoamCAD). The refusal samples are the handler wordings seen in the headless sample
(Test/w4_diag_sample_check.py); the bundle fixture carries a user-profile path in both slash styles,
a project path, an e-mail, a secret, a crash dump and a model file.
"""
import os
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.facade import params  # noqa: E402
from foamcad.release import support_bundle as bundle  # noqa: E402

BS = chr(92)
_ACTION = re.compile(r"(--|\bpick\b|\bcheck\b|\bchoose\b|\bgive\b|\bpass\b|\buse\b|\bcreate\b|\bselect\b|\bretry\b|"
                     r"\bmust be\b|\bone of\b)", re.I)


class ValueErrorLike(ValueError):
    pass


class TestRefusalNextAction(unittest.TestCase):
    """The fourth part of the rule: every sampled handler wording ends with what to do next."""

    SAMPLES = (
        ("CAD.FILLET", "CAD.FILLET: no object named 'Nope' in document 'D'", "model tree"),
        ("CAD.SHELL", "CAD.SHELL: face 99 does not exist; Block has 6 faces (1-based)", "1 to 6"),
        ("CAD.FILLET", "CAD.FILLET: edge 99 does not exist; Block has 12 edges (1-based)", "1 to 12"),
        ("DIRECT.PULL.PLANAR", "DIRECT.PULL.PLANAR: seed face 42 does not exist; Block has 6 faces", "1 to 6"),
        ("CAD.SHELL", "CAD.SHELL: face 1 does not exist; Line1 has 0 faces (1-based)", "nothing of that kind"),
        ("CAD.FEATURE.SET", "Block has no property Length", "property list"),
        ("CAD.HOLE", "CAD.HOLE: Block has no face 'Face99'", "Face1 to FaceN"),
        ("CAD.HOLE", "CAD.HOLE: the result has no solids; the hole may be larger than the body", "smaller diameter"),
        ("DOC.IMPORT.STEP", "DOC.IMPORT.STEP: no such file: C:" + BS + "x" + BS + "a.step", "choose the file again"),
        ("DIRECT.PULL.PLANAR", "DIRECT.PULL.PLANAR: pass faces=[n, ...] or seed=n with an optional intent",
         "no face was given"),
        ("CAD.APPEARANCE.SET", "CAD.APPEARANCE.SET: give color, transparency or both", "nothing to change"),
        ("DIRECT.PULL.PLANAR", "DIRECT.PULL.PLANAR: Face1 is a Cylinder, not a plane. DIRECT.PULL.PLANAR is certified "
                               "for planar faces only (artifact 1: geometry_class=analytic_solid).", "pick a planar face"),
        ("CFD.SUBTRACT_OBSTACLE", "CFD.SUBTRACT_OBSTACLE: the enclosure and the obstacle are the same object (Block); "
                                  "the result would be empty", "different obstacle"),
        ("CAD.FILLET", "CAD.FILLET: Fillet failed to recompute (state: ['Touched']) -- Fillet: BRep_API: command not done. "
                       "The previous revision is preserved.", "reduce the size"),
    )

    def classify(self, op, message):
        return params.classify_failure(op, {}, ValueErrorLike(message))

    def test_every_sample_gains_a_next_action_and_keeps_its_text(self):
        for op, message, expect in self.SAMPLES:
            with self.subTest(message=message):
                _, out = self.classify(op, message)
                self.assertIn(expect, out)
                self.assertIn(message[:20], out)                          # the original wording stays
                self.assertRegex(out, _ACTION)

    def test_a_message_that_already_says_what_to_do_is_not_decorated_twice(self):
        for op, message, _ in self.SAMPLES:
            with self.subTest(message=message):
                once = params.add_next_action(message)
                self.assertEqual(params.add_next_action(once), once)

    def test_error_codes_are_unchanged_by_the_hint(self):
        for op, message, _ in self.SAMPLES:
            with self.subTest(message=message):
                self.assertEqual(self.classify(op, message)[0], params._classify(op, {}, ValueErrorLike(message))[0])

    def test_a_bare_helper_message_gains_the_operation_name(self):
        _, out = self.classify("CAD.FEATURE.SET", "Block has no property Length")
        self.assertTrue(out.startswith("CAD.FEATURE.SET: Block has no property Length"), out)
        _, out = self.classify("CAD.FILLET", "CAD.FILLET: edge 1 is fine")
        self.assertEqual(out.count("CAD.FILLET"), 1)

    def test_a_geometry_failure_without_a_recompute_phrase_is_untouched(self):
        message = "CAD.SHELL: wall thickness leaves a self-intersecting solid"
        self.assertEqual(params.add_next_action(message), message)

    def test_parameter_contract_messages_carry_the_action_in_their_own_text(self):
        with self.assertRaises(params.InvalidParameter) as ctx:
            params.check("CAD.FILLET", {"base": "B", "radius": float("nan")})
        self.assertIn("give a finite value", str(ctx.exception))
        with self.assertRaises(params.InvalidParameter) as ctx:
            params.check("CAD.BOOLEAN.CUT", {"base": "B", "tool": "B"})
        self.assertIn("pick a different object for tool", str(ctx.exception))


class TestCommandHelp(unittest.TestCase):
    def test_help_shows_every_accepted_parameter_and_the_options_panel_items(self):
        from Gui import command_help as ch
        from Gui.ribbon_spec import TOOL_SCHEMAS, iter_buttons
        from foamcad.facade.param_spec import SPEC

        hidden, no_options = [], []
        for _tab, _group, button in iter_buttons():
            entry = ch.help_for(button.action)
            text = ch.format_text(entry)
            for name in (SPEC.get(button.facade) or {}):
                if name + ":" not in text and name not in text:
                    hidden.append((button.action, name))
            for item in TOOL_SCHEMAS.get(button.label, ()):
                if item not in text:
                    no_options.append((button.action, item))
        self.assertEqual(hidden, [], "parameters the operation accepts but the help never names")
        self.assertEqual(no_options, [], "option-panel items missing from the help")

    def test_pull_help_lists_its_panel_options(self):
        from Gui import command_help as ch
        text = ch.format_text(ch.help_for("FoamCAD_Pull"))
        self.assertIn("Options panel:", text)
        self.assertIn("Promote to parameter", text)

    def test_f1_in_an_options_panel_finds_its_tool(self):
        # A6-29: a panel's tool id is a command name or the ribbon label it was opened from.
        from Gui import command_help as ch
        from Gui.ribbon_spec import iter_buttons
        _tab, _group, button = next(iter(iter_buttons()))
        self.assertEqual(ch.action_for_tool(button.action), button.action)
        self.assertEqual(ch.action_for_tool("Pull"), "FoamCAD_Pull")
        self.assertIsNone(ch.action_for_tool(""))
        self.assertIsNone(ch.action_for_tool("No Such Tool"))


class TestSupportBundle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.diag = self.tmp / "Diagnostics"
        self.diag.mkdir()
        user = "C:" + BS + "Users" + BS + "alice" + BS + "Documents" + BS + "ClientX" + BS + "wing.FCStd"
        project = "D:" + BS + "Projects" + BS + "AcmeJet" + BS + "bay.step"
        (self.diag / "fault.log").write_text(
            f"crash at {user}; also C:/Users/alice/Desktop/notes.txt and {project}; mail alice@example.com; "
            f"password=hunter2; login alice ok\n", encoding="utf-8")
        (self.diag / "crash-1.dmp").write_bytes(b"MDMP" + b"geometry-bytes" * 8)
        (self.diag / "model.FCStd").write_bytes(b"PK\x03\x04model")
        self.report = f"opened {project}\nstep Pull done\n"

    def make(self, **kwargs):
        stage = self.tmp / "stage"
        inputs, info = bundle.stage_local_inputs(self.diag, self.report, "FoamCAD 1.1.1", stage,
                                                 ids={"build_revision": "abc123", "session": "S-1"},
                                                 user_names=("alice",), **kwargs)
        out = self.tmp / "out" / "support.zip"
        manifest = bundle.assemble(stage, out, inputs, candidate_id="local", support_case_id="FCSB-test")
        return out, manifest, info

    def test_no_user_name_no_user_folders_no_secret_no_geometry(self):
        out, manifest, _ = self.make()
        self.assertEqual(bundle.verify(out), ())
        with zipfile.ZipFile(out) as archive:
            names = archive.namelist()
            blob = b"\n".join(archive.read(name) for name in names)
        text = blob.decode("utf-8", "replace")
        for forbidden in ("alice", "ClientX", "AcmeJet", "Documents", "Desktop", "hunter2", "example.com",
                          "geometry-bytes", "C:" + BS + "Users", "D:" + BS + "Projects"):
            self.assertNotIn(forbidden, text, forbidden)
        self.assertIn("wing.FCStd", text)                       # the file name stays: it is what support asks about
        self.assertFalse([n for n in names if Path(n).suffix.lower() in bundle.GEOMETRY_SUFFIXES])
        self.assertNotIn(b"PK\x03\x04model", blob)
        self.assertEqual({e["path"] for e in manifest["entries"]},
                         {"fault.log", "report-view.txt", "system.txt", "crash-dumps.txt"})

    def test_ids_are_included(self):
        out, _, _ = self.make()
        with zipfile.ZipFile(out) as archive:
            system = archive.read("system.txt").decode()
        self.assertIn("build_revision: abc123", system)
        self.assertIn("session: S-1", system)

    def test_the_dump_is_listed_by_name_only(self):
        out, _, info = self.make()
        with zipfile.ZipFile(out) as archive:
            self.assertNotIn("crash-1.dmp", archive.namelist())
            self.assertIn("crash-1.dmp", archive.read("crash-dumps.txt").decode())
        self.assertEqual(info["dumps"], 1)

    def test_a_geometry_file_cannot_be_added_by_name_or_by_content(self):
        stage = self.tmp / "g"
        stage.mkdir()
        (stage / "log.txt").write_bytes(b"ISO-10303-21;\nHEADER;")
        with self.assertRaises(bundle.SupportBundleError):
            bundle.DiagnosticInput("wing.step", "wing.step", "text/plain")
        with self.assertRaises(bundle.SupportBundleError):
            bundle.DiagnosticInput("a.txt", "model.FCStd", "text/plain")
        with self.assertRaises(bundle.SupportBundleError):        # a renamed model still stops at assembly
            bundle.assemble(stage, self.tmp / "g.zip", [bundle.DiagnosticInput("log.txt", "log.txt", "text/plain")],
                            candidate_id="local", support_case_id="x")

    def test_the_preview_lists_every_file_before_anything_is_saved(self):
        _, manifest, info = self.make()
        text = bundle.preview_text(manifest, info)
        for name in ("fault.log", "report-view.txt", "system.txt", "crash-dumps.txt"):
            self.assertIn(name, text)
        self.assertIn("Model geometry: none included.", text)
        self.assertIn("Crash dumps: 1 listed by name, none copied.", text)
        self.assertIn("FCSB-test", text)
        self.assertNotIn("alice", text)

    def test_the_manifest_counts_the_path_folders_removed(self):
        """M7 D-B028-7: fault.log listed "redactions": [] although its paths were cut."""
        _, manifest, info = self.make()
        counted = sum(item["count"] for entry in manifest["entries"] for item in entry["redactions"]
                      if item["code"] in ("PATH-FOLDERS", "USER-NAME"))
        self.assertGreater(info["path_redactions"], 0)
        self.assertEqual(counted, info["path_redactions"])

    def test_the_preview_names_the_manifest_and_paths_lose_their_folders(self):
        """M7 D-B028-5 (the fifth file was not listed) and D-B028-6 (a repr()'d argv path kept its folders)."""
        _, manifest, info = self.make()
        self.assertIn("support-manifest.json", bundle.preview_text(manifest, info))
        logged = rb"argv=['C:\\N\\FoamCAD\\build\\bin\\FoamCAD.exe', '--write-log'] and D:\work\a.txt"
        result, count = bundle.redact_paths(logged)
        self.assertEqual(result, rb"argv=['[PATH]\FoamCAD.exe', '--write-log'] and [PATH]\a.txt")
        self.assertEqual(count, 2)


if __name__ == "__main__":
    unittest.main()
