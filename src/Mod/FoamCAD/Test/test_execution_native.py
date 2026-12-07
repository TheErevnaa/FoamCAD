"""Durable receipts, lost replies, interruption and human recipe branches."""
import json
import sys
from pathlib import Path
from unittest.mock import patch
import unittest
import subprocess
from pathlib import Path as _P
import sys as _sys
_sys.path.insert(0, str(_P(__file__).resolve().parent))
# Not a bare `import FoamApp`: a stub left in sys.modules by another test
# module satisfies that and defeats the skip below. See _native.py.
from _native import native_foamcad, native_python, native_reason
FoamApp = native_foamcad()
# Purge only a foamcad imported from elsewhere (e.g. build/release under
# FoamCADCmd). Purging this tree's own copy mid-collection left modules
# loaded earlier holding the old classes while later imports got new ones
# (BUG-132: `QueryStatus.ANSWERED is not QueryStatus.ANSWERED`).
_loaded = sys.modules.get('foamcad')
if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
    for name in tuple(sys.modules):
        if name == 'foamcad' or name.startswith('foamcad.'):
            del sys.modules[name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree (the build, under FoamCADCmd) is loaded
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_workflow_native import NativeWorkflowTests as _NativeWorkflowTests, recipe
from foamcad.agent.execution import Execution


class DurableExecutionTests(_NativeWorkflowTests):
    # Inherit fixture only; keep this suite's count independent.
    test_subtract_preview_checkpoint_reopen_edit_replay = None
    test_real_mcp_client_creates_native_model = None
    test_model_corpus = None
    test_prompt_launcher_protocol_stdout = None

    def begin(self):
        revision = str(self.service.facade.head)
        self.service.put('car', [s.to_dict() for s in recipe()], revision)
        execution = Execution(self.service)
        execution.begin('car', revision)
        return execution

    def test_lost_reply_resume_deduplicates_and_rejects_changed_request(self):
        execution = self.begin()
        revision = str(self.service.facade.head)
        first = execution.step('one', revision)
        execution.resume()
        self.assertEqual(execution.step('one', revision), first)
        self.assertEqual(len(self.service.facade.document.Objects), 1)
        with self.assertRaisesRegex(ValueError, 'different inputs'):
            execution.step('one', first['revision'])
        execution.step('two', first['revision'])
        final = execution.step('three', str(self.service.facade.head))
        self.assertEqual(final['status'], 'completed')
        self.assertAlmostEqual(self.service.facade.document.FluidDomain.Shape.Volume, 184000, places=5)
        self.assertEqual(len(self.service.facade.journal), 3)

    def test_checkpoint_publish_failure_recovers_last_good_model(self):
        execution = self.begin()
        revision = str(self.service.facade.head)
        with patch('foamcad.agent.execution.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                execution.step('one', revision)
        self.assertEqual(len(self.service.facade.document.Objects), 0)
        self.assertEqual(str(self.service.facade.head), revision)
        self.assertEqual(execution.step('one', revision)['result']['committed'], 1)

    def test_pause_cancel_and_corrupted_checkpoint(self):
        execution = self.begin()
        execution.control('pause')
        with self.assertRaisesRegex(ValueError, 'not ready'):
            execution.step('one', str(self.service.facade.head))
        execution.control('continue')
        execution.step('one', str(self.service.facade.head))
        execution.control('cancel')
        execution.resume()
        self.assertEqual(execution.state()['status'], 'cancelled')
        head = json.loads((execution.root / 'head.json').read_text())
        (execution.root / head['file']).write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            execution.resume()

    def test_edit_completed_recipe_preserves_original_and_rebuilds_on_base(self):
        revision = str(self.service.facade.head)
        self.service.put('car', [s.to_dict() for s in recipe()], revision)
        self.assertTrue(self.service.run('car', revision)['ok'])
        original = self.service.facade.document
        self.service.edit('car', [s.to_dict() for s in recipe(10)], str(self.service.facade.head))
        self.assertIsNot(self.service.facade.document, original)
        self.assertEqual(len(self.service.facade.document.Objects), 0)
        self.assertTrue(self.service.run('car', str(self.service.facade.head))['ok'])
        self.assertAlmostEqual(self.service.facade.document.FluidDomain.Shape.Volume, 192000, places=5)
        self.assertAlmostEqual(original.FluidDomain.Shape.Volume, 184000, places=5)

    def test_suppression_preserves_versions_and_rejects_dangling_consumers(self):
        revision = str(self.service.facade.head)
        self.service.put('car', [s.to_dict() for s in recipe()], revision)
        with self.assertRaisesRegex(ValueError, 'Missing or forward'):
            self.service.suppress('car', 'car', revision)
        self.assertEqual(len(self.service.recipes['car']['steps']), 3)
        self.service.suppress('car', 'fluid', revision)
        self.assertEqual(len(self.service.recipes['car']['steps']), 2)
        self.assertEqual(len(self.service.recipes['car']['versions'][0]['steps']), 3)

    def test_checkpoint_integrity_and_single_mcp_writer(self):
        from foamcad.agent.execution import acquire_host_lock
        saved = self.service.checkpoint('Original')
        path = Path(self.temp.name) / (saved['id'] + '.foamcad')
        path.write_bytes(b'corrupt native model')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            self.service.restore_checkpoint(saved['id'])
        owner = acquire_host_lock(self.temp.name)
        try:
            with self.assertRaisesRegex(ValueError, 'Another MCP host'):
                acquire_host_lock(self.temp.name)
        finally:
            owner.close()
        successor = acquire_host_lock(self.temp.name)
        successor.close()

    def test_mcp_process_restart_and_lost_reply(self):
        module = Path(__file__).resolve().parents[1]
        bootstrap = ("import sys,runpy,FoamApp; "
            "[sys.modules.pop(n,None) for n in list(sys.modules) if n=='foamcad' or n.startswith('foamcad.')]; "
            f"sys.path.insert(0,{str(module)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        process = None
        counter = 0
        def start(crash_on_publish=False):
            nonlocal process
            program = bootstrap
            if crash_on_publish:
                program = program.replace("runpy.run_module(", "import os; os.replace=lambda *args: os._exit(27); runpy.run_module(")
            python, environment = native_python()  # BUG-239: not FoamCADCmd.exe under FoamCADCmd
            process = subprocess.Popen([python, '-c', program, '--checkpoints', self.temp.name],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                env=environment)
            call('initialize', {})
        def call(method, params):
            nonlocal counter
            counter += 1
            process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': counter, 'method': method, 'params': params})+'\n')
            process.stdin.flush()
            reply = json.loads(process.stdout.readline())
            self.assertNotIn('error', reply)
            return reply['result']
        def tool(tool_name, **arguments):
            result = call('tools/call', {'name': tool_name, 'arguments': arguments})
            self.assertFalse(result.get('isError'), result)
            return result['structuredContent']
        def stop():
            process.stdin.close()
            process.wait(timeout=20)
            process.stdout.close()
        try:
            start()
            capabilities = tool('capabilities')
            self.assertTrue(any(o['operation_id'] == 'CAD.PRIMITIVE.CREATE' and o['available']
                                for o in capabilities['operations']))
            revision = tool('workflow_state')['revision']
            tool('workflow_put', name='car', steps=[s.to_dict() for s in recipe()], expected_revision=revision)
            tool('execution_begin', name='car', expected_revision=revision)
            first = tool('execution_step', request_id='request-one', expected_revision=revision)
            stop()
            start(crash_on_publish=True)
            tool('execution_resume')
            process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': 999, 'method': 'tools/call',
                'params': {'name': 'execution_step', 'arguments': {'request_id': 'request-two',
                    'expected_revision': first['revision']}}})+'\n')
            process.stdin.flush()
            self.assertEqual(process.stdout.readline(), '')
            process.wait(timeout=20)
            self.assertEqual(process.returncode, 27)
            process.stdin.close()
            process.stdout.close()
            start()
            tool('execution_resume')
            self.assertEqual(tool('execution_step', request_id='request-one', expected_revision=revision), first)
            second = tool('execution_step', request_id='request-two', expected_revision=first['revision'])
            final = tool('execution_step', request_id='request-three', expected_revision=second['revision'])
            self.assertEqual(final['status'], 'completed')
            objects = tool('document_inspect')['objects']
            self.assertEqual(len(objects), 3)
            self.assertAlmostEqual(next(o['volume_mm3'] for o in objects if o['id']=='FluidDomain'), 184000, places=5)
        finally:
            if process is not None and process.poll() is None:
                stop()


if __name__ == '__main__':
    del _NativeWorkflowTests
    unittest.main()
