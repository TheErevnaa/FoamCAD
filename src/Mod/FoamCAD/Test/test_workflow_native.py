"""Native model, dependent preview, edited replay and MCP client evidence."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path as _P
import sys as _sys
_sys.path.insert(0, str(_P(__file__).resolve().parent))
# Not a bare `import FoamApp`: a stub left in sys.modules by another test
# module satisfies that and defeats the skip below. See _native.py.
from _native import native_foamcad, native_python, native_reason
FoamApp = native_foamcad()
MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
if __name__ == '__main__':
    for name in tuple(sys.modules):
        if name == 'foamcad' or name.startswith('foamcad.'):
            del sys.modules[name]
from foamcad.agent.job import JobStep
from foamcad.agent.codec import OutputRef
from foamcad.agent.workflow import WorkflowService
from foamcad.agent.persistence import load_from_document
from foamcad.facade import Facade, Quantity
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.capability import CapabilityRegistry
from foamcad.cad import register_all


def recipe(height=20):
    return [
        JobStep('CAD.PRIMITIVE.CREATE', {'kind': 'box', 'name': 'Enclosure', 'length': Quantity(100, 'mm'), 'width': Quantity(50, 'mm'), 'height': Quantity(40, 'mm')}, step_id='outer'),
        JobStep('CAD.PRIMITIVE.CREATE', {'kind': 'box', 'name': 'Car', 'length': Quantity(40, 'mm'), 'width': Quantity(20, 'mm'), 'height': Quantity(height, 'mm'), 'position': [Quantity(20, 'mm'), Quantity(15, 'mm'), Quantity(10, 'mm')]}, step_id='car'),
        JobStep('CAD.BOOLEAN.CUT', {'base': OutputRef('outer'), 'tool': OutputRef('car'), 'name': 'FluidDomain'}, step_id='fluid'),
    ]


@unittest.skipIf(FoamApp is None, 'requires native FoamCAD')
class NativeWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.initial = set(FoamApp.listDocuments())
        self.temp = tempfile.TemporaryDirectory()
        doc = FoamApp.newDocument('WorkflowTest')
        doc.UndoMode = 1
        facade = Facade(graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(), document=doc)
        register_all(facade)
        self.service = WorkflowService(facade, self.temp.name)

    def tearDown(self):
        for name in set(FoamApp.listDocuments()) - self.initial:
            FoamApp.closeDocument(name)
        self.temp.cleanup()

    def test_subtract_preview_checkpoint_reopen_edit_replay(self):
        service = self.service
        base = str(service.facade.head)
        checkpoint = service.checkpoint('Before model')
        service.put('car-domain', [s.to_dict() for s in recipe()], base)
        preview = service.run('car-domain', base, preview=True)
        self.assertTrue(preview['result']['ok'], preview)
        self.assertEqual(len(service.facade.document.Objects), 0)
        self.assertEqual(str(service.facade.head), base)
        result = service.run('car-domain', base)
        self.assertTrue(result['ok'], result)
        doc = service.facade.document
        self.assertAlmostEqual(doc.FluidDomain.Shape.Volume, 184000, places=5)
        self.assertEqual(doc.FluidDomain.Tool.Name, 'Car')
        completed = service.checkpoint('Car cavity')
        old_name = doc.Name
        restored = service.restore_checkpoint(completed['id'])
        self.assertIn(old_name, FoamApp.listDocuments())
        self.assertAlmostEqual(service.facade.document.FluidDomain.Shape.Volume, 184000, places=5)
        self.assertEqual(len(service.facade.journal), 3)
        branch_name = service.facade.document.Name
        service.facade.document.Car.Height = 5
        service.facade.document.recompute()
        service.restore_checkpoint(completed['id'])
        self.assertNotEqual(service.facade.document.Name, branch_name)
        self.assertAlmostEqual(service.facade.document.Car.Height.Value, 20, places=6)
        bundle = Path(self.temp.name) / 'portable'
        service.export_bundle(bundle)
        manifest = json.loads((bundle / 'manifest.json').read_text())
        self.assertIn('model.foamcad', manifest['sha256'])
        self.assertIn('workflow.json', manifest['sha256'])
        service.open_bundle(bundle)
        self.assertAlmostEqual(service.facade.document.FluidDomain.Shape.Volume, 184000, places=5)
        with (bundle / 'workflow.json').open('a', encoding='utf-8') as damaged:
            damaged.write(' ')
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            service.open_bundle(bundle)
        service.restore_checkpoint(checkpoint['id'])
        service.put('car-domain', [s.to_dict() for s in recipe(10)], str(service.facade.head))
        edited = service.run('car-domain', str(service.facade.head))
        self.assertTrue(edited['ok'], edited)
        self.assertAlmostEqual(service.facade.document.FluidDomain.Shape.Volume, 192000, places=5)

    def test_batch_stages_in_preview(self):
        # BUG-175: a CAD.BATCH step previews on the disposable copy.
        service = self.service
        base = str(service.facade.head)
        mm = lambda v: Quantity(v, 'mm')
        children = [
            {'id': 'a', 'operation': 'CAD.PRIMITIVE.CREATE', 'params': {'kind': 'box', 'name': 'BatchA', 'length': mm(20), 'width': mm(10), 'height': mm(10)}},
            {'id': 'b', 'operation': 'CAD.PRIMITIVE.CREATE', 'params': {'kind': 'box', 'name': 'BatchB', 'length': mm(10), 'width': mm(10), 'height': mm(20)}},
            {'id': 'fuse', 'operation': 'CAD.BOOLEAN.FUSE', 'params': {'base': OutputRef('a'), 'tool': OutputRef('b'), 'name': 'BatchL'}},
        ]
        service.put('batch', [JobStep('CAD.BATCH', {'steps': children}, step_id='Batch').to_dict()], base)
        preview = service.run('batch', base, preview=True)
        self.assertTrue(preview['result']['ok'], preview)
        self.assertEqual(len(service.facade.document.Objects), 0)
        self.assertEqual(str(service.facade.head), base)

    def test_real_mcp_client_creates_native_model(self):
        bootstrap = "import os,sys,runpy; import FoamApp; " + "[sys.modules.pop(n,None) for n in list(sys.modules) if n=='foamcad' or n.startswith('foamcad.')]; " + f"sys.path.insert(0,{str(MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')"
        python, environment = native_python()  # BUG-239: not FoamCADCmd.exe under FoamCADCmd
        process = subprocess.Popen([python, '-c', bootstrap, '--checkpoints', self.temp.name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
        def call(i, method, params=None):
            process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': i, 'method': method, 'params': params or {}}) + '\n')
            process.stdin.flush()
            line = process.stdout.readline()
            self.assertTrue(line, 'MCP server ended before reply')
            return json.loads(line)
        try:
            call(1, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'native-test', 'version': '1'}})
            state = call(2, 'tools/call', {'name': 'workflow_state'})['result']['structuredContent']
            put = call(3, 'tools/call', {'name': 'workflow_put', 'arguments': {'name': 'cavity', 'steps': [s.to_dict() for s in recipe()], 'expected_revision': state['revision']}})
            self.assertFalse(put['result']['isError'], put)
            run = call(4, 'tools/call', {'name': 'workflow_run', 'arguments': {'name': 'cavity', 'expected_revision': state['revision']}})
            self.assertTrue(run['result']['structuredContent']['ok'], run)
            history = call(6, 'tools/call', {'name': 'workflow_state'})
            self.assertFalse(history['result']['isError'], history)
            self.assertEqual(len(history['result']['structuredContent']['history']), 3)
            saved = call(5, 'tools/call', {'name': 'workflow_checkpoint', 'arguments': {'label': 'MCP cavity'}})['result']['structuredContent']
            path = Path(self.temp.name) / (saved['id'] + '.foamcad')
            # SM-05: the reply names the file and folder, so a client need not search for it.
            self.assertEqual(Path(saved['path']), path.resolve())
            self.assertEqual(Path(saved['folder']), Path(self.temp.name).resolve())
            doc = FoamApp.openDocument(str(path))
            self.assertAlmostEqual(doc.FluidDomain.Shape.Volume, 184000, places=5)
            graph, journal = load_from_document(doc)
            self.assertEqual(len(journal), 3)
        finally:
            process.stdin.close()
            process.wait(timeout=15)
            process.stdout.close()
            process.stderr.close()

    def test_model_corpus(self):
        import math
        from foamcad.agent.examples import corpus
        expected = {'House': 255000 + math.pi * 25 * 20,
                    'Airplane fluid domain': 2880000 - 19820,
                    'Straight pipe': math.pi * 36 * 60}
        for name, steps in corpus().items():
            with self.subTest(model=name):
                doc = FoamApp.newDocument('Corpus')
                model = Facade(graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(), document=doc)
                register_all(model)
                service = WorkflowService(model, self.temp.name)
                revision = str(model.head)
                service.put(name, [s.to_dict() for s in steps], revision)
                result = service.run(name, revision)
                self.assertTrue(result['ok'], result)
                created = result['steps'][-1]['created'][-1]['identifier']
                shape = doc.getObject(created).Shape
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                if name in expected:
                    self.assertAlmostEqual(shape.Volume, expected[name], places=5)

    def test_pitched_house_is_one_closed_solid_and_so_is_the_air_around_it(self):
        import math
        from foamcad.agent.discovery import register_families
        from foamcad.agent.examples import corpus
        doc = FoamApp.newDocument('PitchedHouse')
        model = Facade(graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(), document=doc)
        register_families(model)
        service = WorkflowService(model, self.temp.name)
        far = {side: Quantity(20 if side != '-z' else 0, 'm') for side in ('-x', '+x', '-y', '+y', '-z', '+z')}
        steps = corpus()['House with pitched roof'] + [JobStep('CFD.ENCLOSURE.BOX', {
            'around': [OutputRef('PitchedHouse')], 'padding': far, 'subtract_obstacles': True}, step_id='air')]
        revision = str(model.head)
        service.put('House', [s.to_dict() for s in steps], revision)
        result = service.run('House', revision)
        self.assertTrue(result['ok'], result)
        house = doc.PitchedHouse.Shape
        rise = 3500 * math.tan(math.radians(30))
        walls_and_attic = 10000 * 7000 * 3000 + 7000 * rise * (3 * 10000 - 7000) / 6
        slab = 10800 * 7800 * 200 / math.cos(math.radians(30))
        self.assertAlmostEqual(house.Volume / (walls_and_attic + slab), 1, places=9)
        # ground, 4 walls, 4 soffits, 4 eaves, 4 roof planes: no sliver or leftover face
        self.assertEqual((len(house.Faces), len(house.Edges)), (17, 33))
        self.assertGreater(min(e.Length for e in house.Edges), 200)
        air = doc.getObject(result['steps'][-1]['created'][-1]['identifier']).Shape
        for shape in (house, air):
            self.assertEqual((len(shape.Solids), len(shape.Shells)), (1, 1))
            self.assertTrue(shape.isValid())
            self.assertTrue(shape.Solids[0].isClosed())
        self.assertAlmostEqual((air.Volume + house.Volume) / (50800 * 47800 * air.BoundBox.ZLength), 1, places=9)

    def test_prompt_launcher_protocol_stdout(self):
        launcher = MODULE.parents[2] / 'Launch-FoamCAD-MCP.ps1'
        # BUG-2592: a frozen copy of the tests has no runtime; the running build's source root owns it.
        built = Path(FoamApp.getHomePath()).parents[1] / 'Launch-FoamCAD-MCP.ps1'
        if (built.parent / '.pixi').is_dir() and built.is_file():
            launcher = built
        if not launcher.is_file():
            self.skipTest('repository prompt launcher unavailable')
        if not (launcher.parent / '.pixi').is_dir():
            # P24-W4H-001: the launcher serves from its own folder's pixi env; a git worktree has none
            self.skipTest('the prompt launcher folder has no .pixi env (a git worktree): %s' % launcher.parent)
        messages = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'launcher-test', 'version': '1'}}},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'workflow_checkpoint', 'arguments': {'label': 'Prompt launched native model'}}},
        ]
        # BUG-239: the launcher serves from the build running this test, wherever it is.
        environment = dict(os.environ, FOAMCAD_BUILD_DIR=FoamApp.getHomePath())
        process = subprocess.run(['powershell.exe', '-NoProfile', '-File', str(launcher), '-Checkpoints', self.temp.name], input='\n'.join(json.dumps(m) for m in messages) + '\n', capture_output=True, text=True, timeout=30, env=environment)
        self.assertEqual(process.returncode, 0, process.stderr)
        replies = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual(len(replies), 2, process.stdout)
        saved = replies[1]['result']['structuredContent']
        self.assertTrue((Path(self.temp.name) / (saved['id'] + '.foamcad')).is_file())


    def test_closing_a_document_drops_its_recipe_store(self):
        # BUG-1481: the store held the Facade (graph, journal) of every closed document.
        import gc
        import weakref
        from foamcad.agent import workflow
        doc = FoamApp.newDocument('WorkflowStoreClose')
        facade = Facade(graph=RevisionGraph(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(), document=doc)
        key = id(doc)
        workflow.recipe_store(facade)
        self.assertIn(key, workflow._STORES)
        graph = weakref.ref(facade._graph)
        FoamApp.closeDocument(doc.Name)
        del doc, facade
        gc.collect()
        self.assertNotIn(key, workflow._STORES)
        if graph is not None:
            self.assertIsNone(graph(), 'the revision graph of the closed document is still alive')


if __name__ == '__main__':
    unittest.main()
