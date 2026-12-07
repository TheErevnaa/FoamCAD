# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-G: absolute-path refusal (BUG-2910) and headless document_* (BUG-2826). Plain CPython; the
end-to-end server run is Test/p24_w4g_documents_mcp_check.py."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.facade import value_types  # noqa: E402

ABSOLUTE = os.path.abspath(os.sep + "folder")


class PathValueTests(unittest.TestCase):
    def test_absolute_accepted_relative_refused_with_the_reason(self):
        path = value_types.PATH
        self.assertTrue(path.accepts(os.path.join(ABSOLUTE, "a.stl")))
        self.assertFalse(path.accepts("a.stl"))
        self.assertEqual(path.reason("sub/a.stl"), value_types.RELATIVE_PATH)
        self.assertIn("absolute", path.text)

    def test_path_problem_words(self):
        self.assertIsNone(value_types.path_problem("tool", "path", os.path.join(ABSOLUTE, "a.stl")))
        problem = value_types.path_problem("tool", "path", "a.stl")
        self.assertEqual(problem, f"tool: path must be {value_types.PATH.text}; got str 'a.stl' "
                                  f"({value_types.RELATIVE_PATH})")


class RefuseRelativePathTests(unittest.TestCase):
    def test_every_path_tool_refuses_the_same_way(self):
        for tool, keys in mcp.PATH_ARGUMENTS.items():
            for key in keys:
                holder, _dot, leaf = key.rpartition(".")
                args = {holder: {leaf: "rel"}} if holder else {leaf: "rel"}
                with self.assertRaises(CadApiError, msg=tool) as caught:
                    mcp.refuse_relative_paths(tool, args)
                self.assertIn(value_types.RELATIVE_PATH, str(caught.exception))
                self.assertIn(f"{tool}: {key} must be", str(caught.exception))

    def test_absolute_and_missing_paths_pass(self):
        mcp.refuse_relative_paths("document_save", {"path": os.path.join(ABSOLUTE, "a.foamcad")})
        mcp.refuse_relative_paths("document_save", {})
        mcp.refuse_relative_paths("model_rebuild", {"export": {"format": "stl"}})
        mcp.refuse_relative_paths("workflow_state", {"path": "rel"})  # not a path-taking tool


class FakeFacade:
    def __init__(self, document):
        self.document, self.head, self.commands = document, "r1", []

    def execute(self, command):
        self.commands.append((command.command_id, dict(command.params)))
        if command.command_id == "DOC.SAVE_AS":
            self.document.FileName = command.params["path"]
        return SimpleNamespace(succeeded=True, message="", status=SimpleNamespace(value="COMMITTED"))


class HeadlessDocumentTests(unittest.TestCase):
    def server(self, file_name=""):
        facade = FakeFacade(SimpleNamespace(Name="Doc", Label="My doc", FileName=file_name))
        server = mcp.Server(SimpleNamespace(facade=facade))
        return server, facade

    def code(self, call):
        with self.assertRaises(CadApiError) as caught:
            call()
        return caught.exception.code.value, str(caught.exception)

    def test_save_without_path_is_a_plain_save(self):
        server, facade = self.server("C:/m/Doc.FCStd")
        result = server.headless_document("save", {})
        self.assertEqual(facade.commands, [("DOC.SAVE", {})])
        self.assertTrue(result["saved"])

    def test_save_to_a_path_and_by_label(self):
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "x.foamcad")
            server, facade = self.server()
            result = server.headless_document("save", {"path": target, "document": "My doc"})
            self.assertEqual(facade.commands, [("DOC.SAVE_AS", {"path": target, "overwrite": True})])
            self.assertEqual(result["file_path"], target)

    def test_refusals(self):
        server, _facade = self.server()
        self.assertIn("never been saved", self.code(lambda: server.headless_document("save", {}))[1])
        self.assertEqual(self.code(lambda: server.headless_document("save", {"document": "Other"}))[0],
                         "MISSING_REFERENCE")
        self.assertEqual(self.code(lambda: server.headless_document("save", {"path": ABSOLUTE + ".step"}))[0],
                         "INVALID_INPUT")
        code, text = self.code(lambda: server.headless_document("close", {}))
        self.assertEqual(code, "UNSUPPORTED_OPERATION")
        self.assertIn("cannot close", text)
        for method in ("create", "open"):
            code, text = self.code(lambda: server.headless_document(method, {}))
            self.assertEqual(code, "UNSUPPORTED_OPERATION")
            self.assertIn("no window", text)


if __name__ == "__main__":
    unittest.main()
