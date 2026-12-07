"""BUG-4488: a stepped open must not inflate Document.xml to count objects on the GUI thread."""
import ast
from pathlib import Path
import types
import unittest

path = Path(__file__).resolve().parents[1] / 'Gui' / 'commands_assembly_scale.py'
tree = ast.parse(path.read_text(encoding='utf-8'))
module = ast.Module(body=[n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == '_OpenProgress'],
                    type_ignores=[])
scans = []
ns = dict(__name__='staged_4488', _OPEN_SESSIONS={}, _CHECKED=set(), LARGE_OPEN_OBJECTS=500,
          announced_objects=lambda p: scans.append(p) or 0)
exec(compile(module, str(path), 'exec'), ns)


def _doc(stepped):
    doc = types.SimpleNamespace(Name='Air', Restoring=True, FileName='air.FCStd')
    if stepped is not None:
        doc.isRestoringStepped = lambda: stepped
    return types.SimpleNamespace(Document=doc)


class SteppedOpenNoScan(unittest.TestCase):
    def setUp(self):
        scans.clear()
        ns['_CHECKED'].clear()

    def test_stepped_open_skips_scan(self):
        ns['_OpenProgress']().slotCreatedObject(_doc(True))
        self.assertEqual(scans, [])

    def test_synchronous_open_still_scans(self):
        ns['_OpenProgress']().slotCreatedObject(_doc(False))
        self.assertEqual(scans, ['air.FCStd'])

    def test_old_core_without_stepped_api_still_scans(self):
        ns['_OpenProgress']().slotCreatedObject(_doc(None))
        self.assertEqual(scans, ['air.FCStd'])


if __name__ == '__main__':
    unittest.main()
