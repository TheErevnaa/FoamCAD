# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane A, systemic item 5 (RW): refusals reach the user in plain words.

The corpus is the texts PLAN-026 saw on screen (BUG-3554, 3580, 3596, 3683, 3782, 3829, 3884, 3928, 3941,
3948, 3973, 3976, 3978, ...). Every one must come out of ``user_text`` with no operation id, recompute state
list, Python error text, kernel class name, API parameter or bug number (``messages.leaks``).
"""
import ast
import os
import re
import unittest

from foamcad.facade import messages

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

CORPUS = (
    "Pull: Not applied: DIRECT.OFFSET.FACE: 'Base.Vector' object has no attribute 'Name'",
    "DIRECT.OFFSET.FACE / DIRECT.PULL.CYLINDRICAL: 'tuple' object has no attribute 'Name'",
    "ROLLED_BACK: CAD.PATTERN.LINEAR: 'Part.Compound' object has no attribute 'CenterOfMass'",
    "ROLLED_BACK: DIRECT.PULL.PLANAR: Pull must produce one valid solid; select a connected region or target",
    "CAD.REVOLVE: Body001 has no solid to cut; pass base=",
    "CAD.REVOLVE: the parameters could not be used (ValueError: Body: object is not allowed); check each value's "
    "type against the operation's input schema",
    "DIRECT.MOVE.FACE: K07 fails the inside/outside test at Face3 (BUG-2351); re-import from STEP",
    "Not applied: DIRECT.OFFSET.FACE: Pull requires exactly one solid base",
    "DIRECT.SPLIT.FACE: tool_face must cross the face",
    "CAD.BATCH failed at step 's1' (DIRECT.FILL.FACE_SET): 'tuple' object has no attribute 'Name'",
    "Not applied: DIRECT.FILL.FACE_SET: the faces belong to two bodies",
    "CAD.PATTERN.LINEAR: LinearPattern failed to recompute (state: ['Touched', 'Invalid']) -- LinearPattern: "
    "the copies could not be fused into one valid solid. The previous revision is preserved.",
    "PolarPattern001 failed to recompute (state: ['Touched', 'Invalid'])",
    "CAD.MIRROR: Mirror failed to recompute (state: ['Touched', 'Invalid']) -- Mirror plane face must be planar",
    "CAD.CHAMFER: Chamfer failed to recompute (state: ['Touched', 'Invalid']) -- BRep_API: command not done",
    "ROLLED_BACK: DIRECT.SHELL: Shell001 failed to recompute -- BRep_API: command not done",
    "no object named 'Chamfer' in document 'FoamCADPreview'",
    "refused: Target face must be Object.FaceN",
    "DIRECT.PULL.CYLINDRICAL would break protected relation(s): Coaxial: Face2 (r 9)",
    "Merge: PREP.FIX_INEXACT_EDGES could not bring the tolerance below 0.641 mm",
    "Shell failed to recompute (Touched, Invalid)",
)


class TestUserText(unittest.TestCase):
    def test_corpus_has_no_internal_words(self):
        for text in CORPUS:
            with self.subTest(text=text):
                shown = messages.user_text(text)
                self.assertTrue(shown, text)
                self.assertEqual(messages.leaks(shown), [], shown)

    def test_corpus_leaks_before(self):
        # the lint itself catches each of these texts as it was shown (it fails on the pre-fix wording)
        for text in CORPUS:
            with self.subTest(text=text):
                self.assertTrue(messages.leaks(text), text)

    def test_python_error_reads_as_internal_failure(self):
        shown = messages.user_text("DIRECT.PULL.PLANAR: 'Base.Vector' object has no attribute 'Name'")
        self.assertIn("internal error", shown)
        self.assertIn("did not apply", shown)

    def test_base_parameter_in_words(self):
        shown = messages.user_text("CAD.REVOLVE: Body001 has no solid to cut; pass base=")
        self.assertIn("select the body as well", shown)
        self.assertIn("Body001 has no solid to cut", shown)

    def test_plain_text_is_kept(self):
        self.assertEqual(messages.user_text("CAD.FILLET: the radius is too large for this edge"),
                         "The radius is too large for this edge")
        self.assertEqual(messages.user_text("Neutral face: Face1 is also a face to draft"),
                         "Neutral face: Face1 is also a face to draft")

    def test_empty_message_takes_the_code_wording(self):
        self.assertEqual(messages.user_text("", "FILLET_RADIUS_TOO_LARGE"),
                         "The radius is too large for the selected edges and their faces. Use a smaller radius.")
        self.assertEqual(messages.user_text("DIRECT.PULL.PLANAR:", "INVALID_INPUT"),
                         "A value or selection was not accepted. Check the values and the selection, then retry.")

    def test_every_code_has_wording_and_next_step(self):
        from foamcad.agent.errors import DOMAIN_CODES  # noqa: PLC0415
        for code, (wording, step) in messages.MESSAGES.items():
            self.assertIn(code, DOMAIN_CODES)
            self.assertTrue(wording and step)
            self.assertEqual(messages.leaks(wording + step), [])


class TestNextStepTexts(unittest.TestCase):
    """BUG-3580/3683/3734: the refusal names the route that works, not a bug number or a missing menu."""

    def source(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as handle:
            return handle.read()

    def test_invalid_pull_result_offers_new_body(self):
        self.assertIn("select a connected region or target, or choose '\n                         'Result New body'",
                      self.source("foamcad/direct/pull_result.py"))

    def test_unsound_body_offers_new_body_without_bug_number(self):
        text = self.source("foamcad/direct/stack.py")
        start = text.index('f"the body\'s own inside/outside test fails at')
        message = text[start:text.index("PLAN-027 RW (BUG-3683)", start)]
        self.assertIn("Choose Result New body", message)
        self.assertNotIn("BUG-", message)

    def test_delete_face_points_to_fill(self):
        text = self.source("foamcad/cad/surface_rework.py")
        self.assertIn("Design > Fill (Variant", text)
        self.assertNotIn("Direct > Delete Face", text)


class TestRelationRefusal(unittest.TestCase):
    """BUG-3639/3736: a protected-relation refusal says how to go on in the panel's words."""

    def test_refusal_names_the_panel_switch(self):
        from types import SimpleNamespace  # noqa: PLC0415
        from foamcad.direct import relations as rel  # noqa: PLC0415
        relation = SimpleNamespace(id="R1", label="Coaxial: Face1 (r 20), Face2 (cone 45 deg)")
        report = rel.Report(outcomes=[rel.Outcome(relation, rel.LOST, "its faces were not found in the result",
                                                  True)])
        raw = report.refusal("DIRECT.PULL.PLANAR")
        self.assertIn("maintain_relations=false", raw)  # scripts keep their route
        shown = messages.user_text(raw)
        self.assertEqual(messages.leaks(shown), [], shown)
        self.assertIn("turn off Keep relations", shown)
        self.assertTrue(shown.endswith("apply again."), shown)


class TestFacadeBoundary(unittest.TestCase):
    """A Python defect escaping a handler is INTERNAL_FAILURE with a plain message; its text is in the detail."""

    def test_attribute_error_is_wrapped(self):
        from foamcad.facade import params  # noqa: PLC0415
        exc = AttributeError("'tuple' object has no attribute 'Name'")
        code, message = params.classify_failure("DIRECT.PULL.CYLINDRICAL", {}, exc)
        self.assertEqual(code, "INTERNAL_FAILURE")
        self.assertNotIn("tuple", message)
        self.assertEqual(messages.leaks(messages.user_text(message)), [])
        self.assertEqual(params.failure_detail(exc)["internal"], "AttributeError: 'tuple' object has no attribute 'Name'")

    def test_worded_attribute_refusal_is_kept(self):
        from foamcad.facade import params  # noqa: PLC0415
        code, message = params.classify_failure("CAD.FEATURE.SET", {}, AttributeError("Box has no property Length"))
        self.assertNotEqual(code, "INTERNAL_FAILURE")
        self.assertIn("Box has no property Length", message)


class TestPanelSinks(unittest.TestCase):
    """The options status and a refused Done show the reason in words under one prefix (BUG-3928, BUG-3782)."""

    def test_refusal_reason_drops_status_and_operation_id(self):
        from Gui import toolmode  # noqa: PLC0415
        self.assertEqual(toolmode.refusal_reason("Not applied: DIRECT.FILL.FACE_SET: the faces belong to two bodies"),
                         "the faces belong to two bodies")
        self.assertEqual(toolmode.refusal_reason("ROLLED_BACK: DIRECT.SHELL: Shell001 failed to recompute"),
                         "Shell001 could not be built.")  # BUG-4171

    def test_refusal_advice_names_the_panel_labels(self):
        """M7 D-B042-2: a refusal's advice names the fields as the panel labels them."""
        text = messages.user_text("CAD.SURFACE.FLATTEN: the face is not developable within 1 %; raise max_distortion "
                                  "to flatten it anyway, or cut seams (seams, auto_seams) so it can open")
        self.assertIn("raise Max distortion to flatten", text)
        self.assertIn("(Seams, Auto seams)", text)
        self.assertIn("above Max deformation 0.001 mm",
                      messages.user_text("the match moves the surface 0.2 mm, above max_deformation 0.001 mm"))

    def test_plain_message_has_no_python_text(self):
        from Gui import result_text  # noqa: PLC0415
        shown = result_text.plain_message("DIRECT.PULL.PLANAR: 'Base.Vector' object has no attribute 'Name'")
        self.assertTrue(shown.startswith("Pull planar: "), shown)
        self.assertEqual(messages.leaks(shown), [], shown)

    def test_options_result_text_uses_one_prefix(self):
        import sys  # noqa: PLC0415
        import types  # noqa: PLC0415
        sys.path.insert(0, HERE)
        from _module_stubs import ModuleStubs  # noqa: PLC0415
        app = types.ModuleType("FoamApp")
        app.ActiveDocument = None
        app.Console = types.SimpleNamespace(**{n: (lambda *a, **k: None) for n in
                                               ("PrintMessage", "PrintWarning", "PrintError", "PrintLog")})
        app.Version = lambda: ("1", "0", "0")
        app.addDocumentObserver = lambda *a, **k: None
        gui = types.ModuleType("FoamGui")
        gui.getMainWindow = lambda: None
        gui.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda: [])
        with ModuleStubs({"FoamApp": app, "FoamGui": gui}):
            from Gui import options_host  # noqa: PLC0415
        status = types.SimpleNamespace(value="ROLLED_BACK")
        result = types.SimpleNamespace(status=status, artifacts=(), error_code="",
                                       message="CAD.MIRROR: Mirror failed to recompute (state: ['Touched', "
                                               "'Invalid']) -- Mirror plane face must be planar")
        shown = options_host._result_text(result)
        self.assertTrue(shown.startswith("Not applied: "), shown)
        self.assertNotIn("ROLLED_BACK", shown)
        self.assertEqual(messages.leaks(shown), [], shown)
        self.assertIn("must be planar", shown)
        # D-B033-1: a step kept for review shows its warnings under the review line
        review = types.SimpleNamespace(status=types.SimpleNamespace(value="REQUIRES_REVIEW"), artifacts=(),
                                       message="1 blocking finding(s); revision requires review",
                                       warnings=["'Inlet_Walls': the periodic match check failed: the sides "
                                                 "have 1 and 4 faces"])
        shown = options_host._result_text(review)
        self.assertIn("review required before publication", shown)
        self.assertIn("periodic match check failed", shown)


def _literal_texts(path):
    """Every string a ``raise X(...)`` in *path* builds, an f-string's fields read as ``X``."""
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args):
            continue
        arg = node.exc.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            yield node.lineno, arg.value
        elif isinstance(arg, ast.JoinedStr):
            parts = []
            for value in arg.values:
                if isinstance(value, ast.Constant):
                    parts.append(str(value.value))
                else:
                    parts.append("X")
            yield node.lineno, "".join(parts)


class TestRefusalLint(unittest.TestCase):
    """Every refusal the direct and CAD handlers raise reads plainly once ``user_text`` has worded it."""

    def test_handler_refusals_are_plain_after_wording(self):
        bad = []
        for folder in ("foamcad/direct", "foamcad/cad"):
            base = os.path.join(ROOT, folder)
            for name in sorted(os.listdir(base)):
                if not name.endswith(".py"):
                    continue
                for line, text in _literal_texts(os.path.join(base, name)):
                    # an f-string field naming the operation is the operation id
                    text = re.sub(r"^X:", "DIRECT.X:", text)
                    shown = messages.user_text(text)
                    found = messages.leaks(shown)
                    if found:
                        bad.append(f"{folder}/{name}:{line}: {found}: {shown[:120]}")
        self.assertEqual(bad, [], "\n".join(bad[:40]))


if __name__ == "__main__":
    unittest.main()
