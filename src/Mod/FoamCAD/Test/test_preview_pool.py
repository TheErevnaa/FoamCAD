"""Concurrency and cache guarantees without a native CAD process."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import threading
import time
import unittest
from concurrent.futures import wait
from pathlib import Path
import tempfile
from unittest.mock import patch
from Host.preview_pool import PreviewPool, ResultCache


class PreviewPoolTests(unittest.TestCase):
    def await_result(self, pool, ticket):
        # Wait for the worker itself, not a 3 s budget: that failed on a loaded machine.
        # The ceiling only stops a hung worker from hanging the suite.
        wait([ticket.future], timeout=120)
        result = pool.take(ticket)
        if result is None:
            self.fail('Preview worker did not finish')
        return result

    def test_superseded_result_never_delivered(self):
        entered, release = threading.Event(), threading.Event()
        def run(request, cancellation):
            if request == 'old':
                entered.set()
                release.wait(2)
            return {'status': 'PLANNED', 'value': request}
        pool = PreviewPool(run)
        try:
            old = pool.submit('old', 'old')
            self.assertTrue(entered.wait(120))  # a ceiling, not a budget: it returns when the worker enters
            new = pool.submit('new', 'new')
            self.assertTrue(old.cancellation.requested)
            release.set()
            self.assertIsNone(pool.take(old))
            self.assertEqual(self.await_result(pool, new)['value'], 'new')
        finally:
            release.set()
            pool.close()

    def test_cache_is_reused_and_defensively_copied(self):
        calls = []
        def run(request, cancellation):
            calls.append(request)
            return {'status': 'PLANNED', 'values': [1]}
        pool = PreviewPool(run)
        try:
            result = self.await_result(pool, pool.submit('same-revision-params', 1))
            result['values'].append(2)
            again = self.await_result(pool, pool.submit('same-revision-params', 1))
            self.assertEqual(again['values'], [1])
            self.assertEqual(len(calls), 1)
            self.await_result(pool, pool.submit('new-revision', 1))
            self.assertEqual(len(calls), 2)
        finally:
            pool.close()

    def test_cancel_and_failure_do_not_enter_success_cache(self):
        calls = []
        def run(request, cancellation):
            calls.append(request)
            raise RuntimeError('native child failure')
        pool = PreviewPool(run)
        try:
            for _ in range(2):
                result = self.await_result(pool, pool.submit('failing', 1))
                self.assertEqual(result['status'], 'FAILED')
            self.assertEqual(len(calls), 2)
            ticket = pool.submit('cancelled', 1)
            pool.cancel()
            self.assertIsNone(pool.take(ticket))
        finally:
            pool.close()

    def test_byte_budget_evicts_oldest_and_refuses_oversized_entry(self):
        cache = ResultCache(35)
        cache.put('a', {'value': '1234567890'})
        cache.put('b', {'value': '1234567890'})
        self.assertIsNone(cache.get('a'))
        self.assertIsNotNone(cache.get('b'))
        cache.put('c', {'value': 'x'*100})
        self.assertIsNone(cache.get('c'))
        self.assertLessEqual(cache.bytes, 35)

    def test_private_cleanup_refuses_root_and_outside(self):
        from Host.preview_pool import remove_private_directory
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            child = root/'worker'
            child.mkdir()
            (child/'result').write_text('data')
            for unsafe in (root, root.parent):
                with self.assertRaises(ValueError):
                    remove_private_directory(unsafe, root)
            remove_private_directory(child, root)
            self.assertFalse(child.exists())

    def test_runner_cleans_workspace_after_decode_failure(self):
        from Host.preview_pool import ContainedPreviewRunner
        from Host.supervisor import Cancellation
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'source'
            source.mkdir()
            for name in ('snapshot.foamcad', 'preview.json'):
                (source/name).write_text('{}')
            runner = ContainedPreviewRunner(root/'workers', root/'FoamCADCmd.exe', root)
            def broken_collect(supervisor, request, cancellation, capture):
                child = root/'workers'/request.workspace
                child.mkdir(parents=True)
                (child/'bad-output').write_text('{bad')
                raise ValueError('malformed worker output')
            with patch.object(runner, '_collect', side_effect=broken_collect):
                with self.assertRaisesRegex(ValueError, 'malformed'):
                    runner({'source': str(source)}, Cancellation())
                runner.close(wait=True)  # the warm spare fails the same way
            self.assertEqual(list((root/'workers').iterdir()), [])

    def test_shutdown_reaps_worker_after_cancel(self):
        entered = threading.Event()
        exited = threading.Event()
        def run(request, cancellation):
            entered.set()
            while not cancellation.requested:
                time.sleep(.005)
            exited.set()
            return {'status': 'CANCELLED'}
        pool = PreviewPool(run)
        pool.submit('shutdown', None)
        self.assertTrue(entered.wait(120))  # a ceiling, not a budget: it returns when the worker enters
        pool.close(wait=True)
        self.assertTrue(exited.is_set())
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            pool.submit('late', None)


# Stands in for Host/preview_entry.py: start, then answer each handed-over
# request until idle. 'slow' holds the child so it can be cancelled.
_FAKE_ENTRY = r'''
import json, os, shutil, sys, time
from pathlib import Path
time.sleep(0.5)  # imports
ready = time.time()
Path('tmp/ready').write_text('')
number, last = 0, time.monotonic()
while True:
    inbox = Path('tmp/request-%d' % number)
    while not inbox.is_dir():
        if time.monotonic() > last + float(os.environ['FOAMCAD_PREVIEW_IDLE_SECONDS']):
            sys.exit(0)
        time.sleep(0.002)
    request = json.loads((inbox/'preview.json').read_text())
    if request['value'] == 'slow':
        time.sleep(30)
    if request['value'] == 'die_once' and not Path(request['marker']).exists():
        Path(request['marker']).write_text('died')  # a child that ends between two requests, once
        os._exit(1)
    if request['value'] == 'die':
        Path('tmp/error.txt').write_text('Traceback: boom in the child')
        os._exit(1)
    if request['value'] == 'short':
        while not Path('tmp/release').exists():  # answers once the test has superseded it
            time.sleep(0.002)
    Path('tmp/.result').write_text('{bad' if request['value'] == 'bad' else json.dumps({
        'status': 'PLANNED', 'value': request['value'], 'pid': os.getpid(), 'ready': ready,
        'snapshot': (inbox/'snapshot.foamcad').read_text()}))
    os.replace('tmp/.result', 'tmp/result-%d.json' % number)
    shutil.rmtree(inbox)
    number, last = number + 1, time.monotonic()
'''


def _when(condition, action):
    """Run `action` on a thread once `condition()` holds: a cancellation tied to what the child is doing,
    not to a timer that a loaded machine fires early or late."""
    def watch():
        deadline = time.monotonic()+120  # a ceiling only: the call under test is then left to fail
        while not condition() and time.monotonic() < deadline:
            time.sleep(.002)
        action()
    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    return thread


class WarmRunnerTests(unittest.TestCase):
    """D-02: the next preview child is already running when a request arrives."""

    def setUp(self):
        import sys
        from Host.preview_pool import ContainedPreviewRunner
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root/'module'/'Host').mkdir(parents=True)
        (self.root/'module'/'Host'/'preview_entry.py').write_text(_FAKE_ENTRY)
        self.runner = ContainedPreviewRunner(self.root/'workers', Path(sys.executable), self.root/'module')

    def tearDown(self):
        self.runner.close(wait=True)
        self.temp.cleanup()

    def request(self, value, **extra):
        import json
        source = self.root/('source-'+value)
        source.mkdir()
        (source/'snapshot.foamcad').write_text('snapshot-'+value)
        (source/'preview.json').write_text(json.dumps({'value': value, **extra}))
        return {'source': str(source)}

    def test_a_warm_child_serves_the_next_request_at_once(self):
        from Host.supervisor import Cancellation
        first = self.runner(self.request('a'), Cancellation())
        self.assertEqual((first['status'], first['value'], first['snapshot']), ('PLANNED', 'a', 'snapshot-a'))
        handed = time.time()
        second = self.runner(self.request('b'), Cancellation())
        # No start-up: the same child, ready before the request existed (BUG-098:
        # no wall-clock bound, it fails on a loaded machine).
        self.assertLess(second['ready'], handed)
        self.assertEqual((second['value'], second['snapshot']), ('b', 'snapshot-b'))
        self.assertEqual(first['pid'], second['pid'])
        self.assertEqual(second['worker']['request'], 1)

    def test_a_primed_child_serves_the_first_request_at_once(self):
        from Host.supervisor import Cancellation
        self.runner.prime()
        self.runner.prime()  # already starting: not a second child
        self.assertEqual(len(self.runner._slots), 1)
        primed = self.runner._warm[0].token
        # The document opens and the user picks a face. Wait for the child to
        # say it is ready rather than for a fixed time (BUG-098: wall-clock
        # bounds fail on a loaded machine).
        ready = self.root/'workers'/primed/'tmp'/'ready'
        deadline = time.monotonic()+30
        while not ready.is_file() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(ready.is_file())
        handed = time.time()
        result = self.runner(self.request('a'), Cancellation())
        self.assertEqual(result['value'], 'a')
        # No cold start: the primed child answered, as its first request, and
        # had finished starting before the request existed.
        self.assertEqual((result['worker']['token'], result['worker']['request']), (primed, 0))
        self.assertLess(result['ready'], handed)
        self.assertEqual(len(self.runner._slots), 2)  # the spare starts once 'a' is answered

    def test_a_cancelled_child_is_replaced_by_the_already_started_spare(self):
        from Host.supervisor import Cancellation
        first = self.runner(self.request('a'), Cancellation())
        # The spare finishes starting while the user edits. Wait for the child to say
        # so, not for a fixed time (BUG-098: a 1 s sleep fails when the machine is loaded).
        spare = [slot for slot in self.runner._warm if slot.token != first['worker']['token']]
        self.assertEqual(len(spare), 1)
        ready = self.root/'workers'/spare[0].token/'tmp'/'ready'
        deadline = time.monotonic()+60
        while not ready.is_file() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(ready.is_file())
        cancellation = Cancellation()
        threading.Timer(0.2, cancellation.cancel).start()
        self.assertEqual(self.runner(self.request('slow'), cancellation)['status'], 'CANCELLED')
        handed = time.time()
        second = self.runner(self.request('b'), Cancellation())
        self.assertEqual(second['value'], 'b')
        self.assertNotEqual(first['pid'], second['pid'])  # the killed child is gone
        self.assertLess(second['ready'], handed)  # started before its request existed

    def test_a_preview_superseded_before_the_child_is_ready_keeps_the_child(self):
        from Host.supervisor import Cancellation
        cancellation = Cancellation()
        # Superseded before the child can be ready: the child only starts in this call and then
        # spends 0.5 s on its imports. A 0.1 s timer could fire after that on a loaded machine.
        cancellation.cancel()
        self.assertEqual(self.runner(self.request('a'), cancellation)['status'], 'CANCELLED')
        self.assertEqual(len(self.runner._slots), 1)  # still warming, not killed
        result = self.runner(self.request('b'), Cancellation())
        self.assertEqual((result['status'], result['value']), ('PLANNED', 'b'))
        self.assertEqual(len(self.runner._slots), 2)  # that child plus the next spare

    def test_a_superseded_preview_that_finishes_soon_keeps_its_child(self):
        import Host.preview_pool as preview_pool
        from Host.supervisor import Cancellation
        first = self.runner(self.request('a'), Cancellation())
        cancellation = Cancellation()
        tmp = self.root/'workers'/first['worker']['token']/'tmp'
        # Superseded while the child works on request 1, which it answers only after that. The grace
        # is the product's tuning; what is tested is that an answer inside it keeps the child, so it
        # is not left to race a loaded machine against 0.5 s.
        _when(lambda: (tmp/'request-1').is_dir(),
              lambda: (cancellation.cancel(), (tmp/'release').write_text('')))
        with patch.object(preview_pool, 'CANCEL_GRACE_SECONDS', 120):
            self.assertEqual(self.runner(self.request('short'), cancellation)['status'], 'CANCELLED')
        second = self.runner(self.request('b'), Cancellation())
        self.assertEqual((second['value'], second['pid'], second['worker']['request']), ('b', first['pid'], 2))

    def test_a_malformed_answer_retires_the_child(self):
        from Host.supervisor import Cancellation
        with self.assertRaises(ValueError):
            self.runner(self.request('bad'), Cancellation())
        result = self.runner(self.request('b'), Cancellation())
        self.assertEqual((result['value'], result['worker']['request']), ('b', 0))  # a fresh child

    def test_a_child_that_ends_without_answering_is_replaced_and_the_preview_retried(self):
        """BUG-316: a warm child that died (a failed clean-up, a killed process) made the next preview
        report 'Background preview did not complete'; the preview is idempotent, so it runs once more
        on a fresh child and the user never sees the death."""
        from Host.supervisor import Cancellation
        marker = self.root/'died-once'
        result = self.runner(self.request('die_once', marker=str(marker)), Cancellation())
        self.assertTrue(marker.is_file())  # the first child really died
        self.assertEqual((result['status'], result['value']), ('PLANNED', 'die_once'))

    def test_a_child_that_keeps_ending_reports_why_after_one_retry(self):
        from Host.supervisor import Cancellation
        result = self.runner(self.request('die'), Cancellation())
        self.assertEqual(result['status'], 'FAILED')
        self.assertIn('did not complete', result['message'])
        self.assertIn('boom in the child', result['message'])  # the child's own error, not "inspect diagnostics"
        self.assertEqual(result['worker'].get('attempts'), 2)  # one retry, not a loop

    def test_cancel_returns_at_once_and_reaps_the_child(self):
        from Host.supervisor import Cancellation
        cancellation = Cancellation()
        cancelled = []
        # Cancel once the child holds the request (it would hold it 30 s), not after a fixed second
        # that a loaded machine may spend still starting the child.
        _when(lambda: any((self.root/'workers').glob('*/tmp/request-0')),
              lambda: (cancelled.append(time.monotonic()), cancellation.cancel()))
        result = self.runner(self.request('slow'), cancellation)
        returned = time.monotonic()
        self.assertEqual(result['status'], 'CANCELLED')
        # What must be measured: the call returned without waiting for the child's 30 s answer.
        self.assertTrue(cancelled)
        self.assertLess(returned-cancelled[0], 15)
        self.runner.close(wait=True)
        self.assertEqual(list((self.root/'workers').iterdir()), [])
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            self.runner(self.request('late'), Cancellation())



class PrimeTests(unittest.TestCase):
    """D-02: opening a document big enough for background previews starts a child."""

    def setUp(self):
        import importlib.util
        import types
        self.foamcad = types.ModuleType('FoamApp')
        self.prefs = {'BackgroundPreview': True, 'BackgroundFaceThreshold': 120}
        prefs = self.prefs

        class Params:
            def GetBool(self, name, default):
                return prefs.get(name, default)
            GetInt = GetBool
        self.foamcad.ParamGet = lambda path: Params()
        with patch_modules({'FoamApp': self.foamcad}):
            spec = importlib.util.spec_from_file_location(
                'Gui._under_test_preview_jobs', Path(__file__).resolve().parents[1]/'Gui'/'preview_jobs.py')
            self.jobs = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.jobs)
        self.real_manager = self.jobs.Manager
        # PrimeTests isolation (CXX, b8 unit run): these tests are about the contained child. The lane test
        # imports Gui.job_host, which loads only when an earlier test left a FoamGui in sys.modules; then the
        # fake ParamGet answers PreviewLane True, a real JobHost was made and prime() returned before priming.
        # The lane is controlled here, not inherited.
        self.lane = []
        self.jobs._lane_serves = lambda document: document in self.lane
        self.jobs._prime_lane = lambda document: None
        self.primed, self.prepared = [], []
        primed, prepared = self.primed, self.prepared

        class Manager:
            def __init__(self):
                self.current = None
                self.prepare = prepared.append
                self.pool = types.SimpleNamespace(runner=types.SimpleNamespace(
                    prime=lambda: primed.append(True), primed=lambda: bool(primed)))
        self.jobs.Manager = Manager

    def document(self, bodies):
        import types
        shape = types.SimpleNamespace(Faces=[None]*6)
        return types.SimpleNamespace(Objects=[types.SimpleNamespace(Shape=shape) for _ in range(bodies)])

    def prime(self, document, tool=False):
        with patch_modules({'FoamApp': self.foamcad}):
            return self.jobs.prime(document, tool)

    def test_a_finished_preview_is_shown_before_its_workspace_is_removed(self):
        import types
        order = []
        done = types.SimpleNamespace(done=lambda: True)
        timer = types.SimpleNamespace(stop=lambda: order.append('stop'))
        manager = types.SimpleNamespace(last_tick=0.0, pending_sources=[(done, 'w1')], root='root',
                                        current='ready', timer=timer, events=[])

        def deliver(delay):
            order.append('deliver')
            manager.current = None
        manager._deliver = deliver
        manager._clean = lambda: self.real_manager._clean(manager)
        with patch('Host.preview_pool.remove_private_directory', lambda path, root: order.append(path)):
            self.real_manager.poll(manager)
        self.assertEqual(order, ['deliver', 'w1', 'stop'])
        self.assertEqual(manager.pending_sources, [])

    def test_a_big_document_primes_one_child(self):
        self.assertTrue(self.prime(self.document(2000)))
        self.assertEqual(self.primed, [True])
        self.assertIsNotNone(self.jobs._MANAGER)
        self.assertTrue(self.prime(self.document(2000)))  # waiting: not another
        self.assertEqual(self.primed, [True])

    def test_a_preview_in_flight_is_not_joined_by_a_new_child(self):
        self.prime(self.document(2000))
        self.primed.clear()  # the child has taken the request
        self.jobs._MANAGER.current = object()
        self.assertTrue(self.prime(self.document(2000)))
        self.assertEqual(self.primed, [])

    def test_opening_a_tool_also_does_the_first_previews_gui_work(self):
        document = self.document(2000)
        self.prime(document)
        self.assertEqual(self.prepared, [])  # not while a document opens
        self.assertTrue(self.prime(document, tool=True))
        self.assertEqual((self.primed, self.prepared), ([True], [document]))

    def test_a_small_document_or_disabled_background_starts_nothing(self):
        self.assertFalse(self.prime(self.document(3)))
        self.prefs['BackgroundPreview'] = False
        self.assertFalse(self.prime(self.document(2000)))
        self.assertEqual(self.primed, [])
        self.assertIsNone(self.jobs._MANAGER)

    def test_a_document_the_lane_serves_starts_no_child(self):  # 2D.5
        document = self.document(2000)
        self.lane.append(document)
        self.assertTrue(self.prime(document))
        self.assertEqual(self.primed, [])
        self.assertIsNone(self.jobs._MANAGER)


class SharingViolationTests(unittest.TestCase):
    """BUG-4043: the result file the child has just renamed into place can still be held by that rename for a
    moment (a full unit-suite run: PermissionError opening tmp/result-0.json). The host waits that out, only that."""

    def test_a_sharing_violation_is_waited_out(self):
        from Host.preview_pool import _when_unshared
        calls = []

        def read():
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(13, 'Permission denied')
            return 'answer'
        self.assertEqual(_when_unshared(read, seconds=5), 'answer')
        self.assertEqual(len(calls), 3)

    def test_a_lasting_refusal_is_raised_and_other_errors_at_once(self):
        from Host.preview_pool import _when_unshared
        started = time.monotonic()
        with self.assertRaises(PermissionError):
            _when_unshared(lambda: (_ for _ in ()).throw(PermissionError(13, 'denied')), seconds=0.05)
        self.assertLess(time.monotonic()-started, 5)
        calls = []

        def missing():
            calls.append(1)
            raise FileNotFoundError('gone')
        with self.assertRaises(FileNotFoundError):
            _when_unshared(missing, seconds=5)
        self.assertEqual(len(calls), 1)  # the child ended without answering: not retried

    def test_the_runner_reads_a_result_held_for_a_moment(self):
        import sys
        from Host.preview_pool import ContainedPreviewRunner
        from Host.supervisor import Cancellation
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root/'module'/'Host').mkdir(parents=True)
            (root/'module'/'Host'/'preview_entry.py').write_text(_FAKE_ENTRY)
            runner = ContainedPreviewRunner(root/'workers', Path(sys.executable), root/'module')
            real, refused = Path.read_text, []

            def held(path, *args, **kwargs):
                if path.name.startswith('result-') and len(refused) < 2:
                    refused.append(path.name)
                    raise PermissionError(13, 'Permission denied', str(path))
                return real(path, *args, **kwargs)
            try:
                source = root/'source-a'
                source.mkdir()
                (source/'snapshot.foamcad').write_text('snapshot-a')
                (source/'preview.json').write_text('{"value": "a"}')
                with patch.object(Path, 'read_text', held):
                    result = runner({'source': str(source)}, Cancellation())
            finally:
                runner.close(wait=True)
        self.assertEqual(refused, ['result-0.json', 'result-0.json'])
        self.assertEqual((result['status'], result['value']), ('PLANNED', 'a'))

if __name__ == '__main__':
    unittest.main()
