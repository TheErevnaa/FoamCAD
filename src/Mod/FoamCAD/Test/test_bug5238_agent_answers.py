# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5238 / 5239 / 5241 / 5242: what an agent that builds a model is told. Plain CPython.

* a save's answer carries the result of the check that the save stores for FoamMesh (5238);
* a length given as text works inside `margins` / `padding`, and a wrong key is named first (5239);
* an untouched start document is not "another client's work", and in Erevnaa.AI the note names its tabs (5241);
* the taper texts say which way a positive angle goes (5242).
"""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.agent.app_endpoint import AppEndpoint, shared_window_note  # noqa: E402
from foamcad.facade import params  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402
from test_app_endpoint import _Host  # noqa: E402


class Endpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.host = _Host(self.tmp.name)
        self.endpoint = AppEndpoint(self.host, endpoint_id="app-test")

    def call(self, method, **args):
        return self.endpoint.handle_message({"type": "app", "method": method, "args": args})["result"]

    def save(self, findings, suffix=".foamcad"):
        section = Path(self.tmp.name, "FoamMeshSection")
        section.mkdir(exist_ok=True)
        (section / "handoff.json").write_text(json.dumps({"validation": {"findings": findings}}), encoding="utf-8")
        document = types.SimpleNamespace(TransientDir=self.tmp.name)
        self.host.app = types.SimpleNamespace(getDocument=lambda name: document)
        return self.call("save", document="A", path=os.path.join(self.tmp.name, "house" + suffix))

    def test_save_reports_blocking_findings(self):
        answer = self.save([{"code": "UNNAMED_FACES", "severity": "blocking", "message": "55 face(s) of body 'Fluid'"},
                            {"code": "X", "severity": "warning", "message": "only a warning"}])
        self.assertTrue(answer["saved"])
        self.assertEqual(answer["foammesh_check"]["blocking"], 1)
        text, = answer["foammesh_check"]["findings"]
        self.assertIn("55 face(s) of body 'Fluid'", text)
        self.assertIn("SEM.SURFACE.CREATE", text)

    def test_clean_save_says_zero(self):
        self.assertEqual(self.save([])["foammesh_check"], {"blocking": 0, "findings": []})

    def test_a_format_without_the_section_has_no_check(self):
        self.assertNotIn("foammesh_check", self.save([], ".FCStd"))

    def test_untouched_start_document_is_not_counted(self):
        with mock.patch.object(_Host, "untouched_documents", lambda host: ["A"], create=True):
            self.assertNotIn("shared_window", self.call("create"))
            self.host.docs["B"] = ""
            note = self.call("create", name="C")["shared_window"]
        self.assertIn("also holds B", note.replace("Unnamed1, ", ""))
        self.assertNotIn(" A", note)

    def test_hosted_note_names_erevnaa_tabs(self):
        with mock.patch.dict(os.environ, {"EREVNAA_HOSTED": "Erevnaa.AI"}):
            note = shared_window_note(["B"], 1)
        self.assertIn("or ask Erevnaa.AI to open another FoamCAD tab.", note)
        self.assertNotIn("-NewInstance", note)


class TextQuantities(unittest.TestCase):
    KEYS = ("upstream", "downstream", "side", "top", "bottom")

    def check(self, **given):
        given = {"around": ["House"], **given}
        params.check("CFD.ENCLOSURE.BOX", given)
        return given

    def test_margins_and_padding_as_text(self):
        for form in ("30 m", {"value": 30, "unit": "m"}, Quantity(30, "m")):
            with self.subTest(form=form):
                margins = self.check(margins=dict.fromkeys(self.KEYS, form))["margins"]
                self.assertEqual({(q.value, q.unit) for q in margins.values()}, {(30, "m")})
                padding = self.check(padding={"-x": form})["padding"]
                self.assertEqual((padding["-x"].value, padding["-x"].unit), (30, "m"))

    def test_the_callers_object_is_not_changed(self):
        margins = {"side": "30 m"}
        self.check(margins=margins)
        self.assertEqual(margins, {"side": "30 m"})

    def test_a_bare_number_is_refused_naming_the_key(self):
        with self.assertRaises(ValueError) as caught:
            self.check(margins={"upstream": 30, "side": "30 m"})
        text = str(caught.exception)
        self.assertTrue(text.startswith("CFD.ENCLOSURE.BOX: margins.upstream must be"), text)
        self.assertNotIn("an object (dict)", text)

    def test_other_refusals_of_an_object_stay(self):
        with self.assertRaisesRegex(ValueError, "margins must be an object.*unknown key x"):
            self.check(margins={"x": "30 m"})
        with self.assertRaisesRegex(ValueError, "margins must be an object"):
            self.check(margins="30 m")


class TaperTexts(unittest.TestCase):
    def test_each_says_which_way_positive_goes(self):
        for operation in ("CAD.PAD", "CAD.POCKET", "DIRECT.PULL.SKETCH_REGION", "DIRECT.PULL.CONICAL"):
            text = SPEC[operation]["taper"].description
            self.assertIn("positive", text, operation)
            self.assertIn("negative", text, operation)


if __name__ == "__main__":
    unittest.main()
