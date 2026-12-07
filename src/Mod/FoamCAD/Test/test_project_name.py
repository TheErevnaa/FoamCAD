# SPDX-License-Identifier: LGPL-2.1-or-later
"""Exercise the dialog callback with a kernel-style sanitized internal name."""
import ast
import types
import unittest
from pathlib import Path


class ProjectNameTests(unittest.TestCase):
    def run_dialog(self, answer, accepted):
        path = Path(__file__).resolve().parents[1] / 'Gui' / 'commands_document.py'
        syntax = ast.parse(path.read_text(encoding='utf-8'))
        cls = next(node for node in syntax.body if isinstance(node, ast.ClassDef) and node.name == 'DocCreate')
        callback = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == 'Activated')
        document = types.SimpleNamespace(Name='Internal001', Label='Internal001')
        calls = []
        app = types.SimpleNamespace(newDocument=lambda name: (calls.append(('create', name)) or document),
                                    setActiveDocument=lambda name: calls.append(('activate', name)))
        qt = types.SimpleNamespace(QInputDialog=types.SimpleNamespace(getText=lambda *_: (answer, accepted)))
        scope = {'FoamApp': app, 'FoamGui': types.SimpleNamespace(getMainWindow=lambda: None), 'tr': str,
                 '_qt': lambda: (None, qt),
                 'invoke_then': lambda operation, then, **params: (
                     calls.append(('invoke', operation, params)), then(None))}
        exec(compile(ast.Module(body=[callback], type_ignores=[]), str(path), 'exec'), scope)
        scope['Activated'](types.SimpleNamespace(operation_id='DOC.CREATE'))
        return document, calls

    def test_human_label_is_not_sanitized_internal_identifier(self):
        document, calls = self.run_dialog('  Car inlet α  ', True)
        self.assertEqual(document.Label, 'Car inlet α')
        self.assertIn(('invoke', 'DOC.CREATE', {'name': 'Car inlet α'}), calls)
        self.assertIn(('activate', 'Internal001'), calls)

    def test_cancel_creates_nothing(self):
        _, calls = self.run_dialog('Should not exist', False)
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
