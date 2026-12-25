# SPDX-License-Identifier: LGPL-2.1-or-later
"""New Project asks no question (PLAN-032 D6): the document gets FoamCAD's default name, its own comes with the first
save."""
import ast
import contextlib
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _module_stubs import patch_modules  # noqa: E402


class ProjectNameTests(unittest.TestCase):
    def test_new_project_makes_the_document_without_a_question(self):
        path = Path(__file__).resolve().parents[1] / 'Gui' / 'commands_document.py'
        syntax = ast.parse(path.read_text(encoding='utf-8'))
        cls = next(node for node in syntax.body if isinstance(node, ast.ClassDef) and node.name == 'DocCreate')
        callback = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == 'Activated')
        calls = []
        app = types.SimpleNamespace(
            newDocument=lambda: (calls.append('create') or types.SimpleNamespace(Name='Design_00', Label='Design_00')),
            setActiveDocument=lambda name: calls.append(('activate', name)))
        placed = []
        file_tab = types.SimpleNamespace(place_in_project=placed.append)  # owner 2026-12-12: the design folder
        scope = {'FoamApp': app, '__name__': 'Gui.commands_document', '__package__': 'Gui',  # no Qt: a question fails
                 'invoke_then': lambda operation, then, **params: (
                     calls.append(('invoke', operation, params)), then(None))}
        exec(compile(ast.Module(body=[callback], type_ignores=[]), str(path), 'exec'), scope)
        untouched = types.SimpleNamespace(own_step=lambda name: contextlib.nullcontext())  # BUG-5113
        with patch_modules({'Gui.file_tab': file_tab, 'Gui.untouched': untouched}):
            import Gui
            had = getattr(Gui, 'file_tab', None)
            Gui.file_tab = file_tab
            try:
                scope['Activated'](types.SimpleNamespace(operation_id='DOC.CREATE'))
            finally:
                if had is None:
                    del Gui.file_tab
                else:
                    Gui.file_tab = had
        self.assertEqual([doc.Name for doc in placed], ['Design_00'])
        self.assertEqual(calls, ['create', ('activate', 'Design_00'), ('invoke', 'DOC.CREATE', {'name': 'Design_00'})])


if __name__ == '__main__':
    unittest.main()
