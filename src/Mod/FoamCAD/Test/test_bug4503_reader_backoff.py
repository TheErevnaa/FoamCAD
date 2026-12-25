"""BUG-4503: the worker-pool reader polled every pending reply each millisecond while anything was in flight, about
650 polls a second during a 2 s task, each poll a few file probes holding the GIL the GUI thread needs. It now polls
every HOT_POLL only right after a send or reply, then waits a tenth of the quiet time, at most IDLE_POLL; a send ends
the wait."""
import ast
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

from Host import worker_pool  # noqa: E402


class ReaderBackoffTests(unittest.TestCase):
    def test_delay_curve(self):
        self.assertEqual(worker_pool._poll_delay(0.0), worker_pool.HOT_POLL)
        self.assertEqual(worker_pool._poll_delay(0.019), worker_pool.HOT_POLL)
        self.assertAlmostEqual(worker_pool._poll_delay(0.05), 0.005)
        self.assertEqual(worker_pool._poll_delay(2.0), worker_pool.IDLE_POLL)

    def test_polls_during_a_two_second_task(self):
        t, polls = 0.0, 0
        while t < 2.0:
            t += worker_pool._poll_delay(t)
            polls += 1
        self.assertLess(polls, 200)  # was ~2,000 at 1 ms (650/s measured with the poll cost)
        self.assertGreater(polls, 20)

    def test_reader_uses_it_and_tracks_activity(self):
        tree = ast.parse((_HERE / 'Host' / 'worker_pool.py').read_text(encoding='utf-8'))
        loop = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_read_loop')
        text = ast.unparse(loop)
        self.assertIn('_poll_delay(time.monotonic() - self.activity)', text)
        self.assertIn('self.activity = time.monotonic()', text)
        # BUG-4732: no blind 1 ms poll. The one sleep there is follows an OS wait of up to IDLE_POLL for a changed file;
        # test_bug4732_pool_messages counts the reader's looks during a long task.
        self.assertEqual(text.count('time.sleep('), 1)
        self.assertRegex(text, r'if busy and files\.os_wait:\n\s+files\.wait\(IDLE_POLL\)\n\s+time\.sleep\(HOT_POLL\)')
        send = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'send'
                    and 'callback' in [a.arg for a in n.args.args])
        self.assertIn('self.activity = time.monotonic()', ast.unparse(send))


if __name__ == '__main__':
    unittest.main()
