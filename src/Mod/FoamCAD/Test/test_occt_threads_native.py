"""BUG-315: the MCP server caps OCCT's parallel worker pool; the private bytes of a long Thicken session no longer
climb with the core count (lane E soak: 33 to 35 MB over the limit of 25 MB before, plateau 66 to 70 MB after).

Needs the native FoamCAD runtime (FoamCADCmd). The thread-count test runs a Boolean in a fresh process, because
the pool is created once per process.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_python, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROBE = r'''
import ctypes, os, sys
from ctypes import wintypes
sys.path.insert(0, {module!r})
import FoamApp, Part
from foamcad.cad.occt_threads import cap_occt_threads

def threads():
    class E(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("tid", wintypes.DWORD),
                    ("owner", wintypes.DWORD), ("base", wintypes.LONG), ("delta", wintypes.LONG), ("flags", wintypes.DWORD)]
    k = ctypes.WinDLL("kernel32")
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k.CreateToolhelp32Snapshot(4, 0)
    e = E(); e.size = ctypes.sizeof(E)
    n, pid = 0, os.getpid()
    ok = k.Thread32First(snap, ctypes.byref(e))
    while ok:
        n += e.owner == pid
        ok = k.Thread32Next(snap, ctypes.byref(e))
    k.CloseHandle(snap)
    return n

applied = cap_occt_threads({count})
before = threads()
big = Part.makeBox(10, 10, 10)
for i in range(6):
    big = big.cut(Part.makeSphere(2, FoamApp.Vector(i, i, i))).common(Part.makeBox(30, 30, 30))
print("RESULT", applied, threads() - before, flush=True)
'''


@unittest.skipIf(FoamApp is None or os.name != "nt", native_reason())
class OcctThreadCap(unittest.TestCase):
    def probe(self, count, env=None):
        module = str(Path(__file__).resolve().parents[1])
        python, environment = native_python()
        environment = dict(environment, **(env or {}))
        out = subprocess.run([python, "-c", PROBE.format(module=module, count=count)], env=environment,
                             capture_output=True, text=True, timeout=300).stdout
        line = [ln for ln in out.splitlines() if ln.startswith("RESULT")]
        self.assertTrue(line, out[-800:])
        return line[-1].split()[1:]

    def test_cap_limits_the_worker_threads_a_boolean_starts(self):
        applied, grown = self.probe(2)
        self.assertEqual(applied, "2")
        self.assertLessEqual(int(grown), 4, "booleans after the cap started %s extra threads" % grown)

    def test_zero_leaves_occt_alone(self):
        applied, _ = self.probe(0)
        self.assertEqual(applied, "None")

    def test_requested_threads(self):
        from foamcad.cad import occt_threads as t
        self.assertEqual(t.requested_threads(3), 3)
        self.assertEqual(t.requested_threads(-5), 0)
        from foamcad.compute import budget
        old = os.environ.pop(t.ENV, None)
        try:
            self.assertEqual(t.requested_threads(), budget.core_budget())
            os.environ[t.ENV] = "6"
            self.assertEqual(t.requested_threads(), 6)
            os.environ[t.ENV] = "x"
            self.assertEqual(t.requested_threads(), budget.core_budget())
        finally:
            os.environ.pop(t.ENV, None)
            if old is not None:
                os.environ[t.ENV] = old

    def test_the_mcp_server_caps_the_pool_when_it_opens_a_document(self):
        from foamcad.agent import mcp
        from foamcad.cad import occt_threads as t
        calls = []
        real, argv = t.cap_occt_threads, sys.argv
        t.cap_occt_threads = lambda *a: calls.append(a)
        sys.argv = ["mcp"]
        try:
            mcp._service_from_arguments()
        finally:
            t.cap_occt_threads, sys.argv = real, argv
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
