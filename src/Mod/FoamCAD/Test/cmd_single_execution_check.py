# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCADCmd runs a .py script once, and its exit code is the script's verdict.

App::Application::processFiles loaded a .py as a module and, on ANY Python exception, ran the file
again from the top under __main__ -- meant for a file that cannot be imported by name, but taken
for every exception the script itself raised. Checks that raised were run twice in one pid, and
FoamCADCmd still exited 0.

Each case is a tiny script that appends one line to a log, then passes, raises or calls
sys.exit(3). Expected: exactly one line each time; exit 0 / non-zero / 3.

Runs under plain CPython (the driver) or under FoamCADCmd (run_checks.py); either way the cases run
in fresh FoamCADCmd processes:

    python Test/cmd_single_execution_check.py [path\\to\\FoamCADCmd.exe]
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

CASES = (
    # file name, body after the log line, expected exit code (None: any non-zero)
    ("se_passes.py", "", 0),
    ("se_raises.py", "raise RuntimeError('raised by the script')\n", None),
    ("se_exits.py", "import sys\nsys.exit(3)\n", 3),
    ("se.dotted.passes.py", "", 0),  # not importable by name: the run-the-file route, still once
)


def foamcadcmd():
    if len(sys.argv) > 1 and sys.argv[1].lower().endswith(".exe"):
        return Path(sys.argv[1])
    try:
        import FoamApp
        return Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
    except ImportError:
        return Path(__file__).resolve().parents[4] / "build" / "release" / "bin" / "FoamCADCmd.exe"


def main():
    cmd = foamcadcmd()
    passed = failed = 0

    def check(label, ok):
        nonlocal passed, failed
        passed += int(bool(ok))
        failed += int(not ok)
        print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)

    with tempfile.TemporaryDirectory(prefix="cmd-single-") as folder:
        for name, body, expected in CASES:
            log = Path(folder) / (name + ".log")
            script = Path(folder) / name
            script.write_text("from pathlib import Path\n"
                              "with open(%r, 'a', encoding='utf-8') as f:\n"
                              "    f.write('ran as ' + __name__ + '\\n')\n" % str(log) + body, encoding="utf-8")
            try:
                proc = subprocess.run([str(cmd), str(script)], stdin=subprocess.DEVNULL, capture_output=True,
                                      text=True, errors="replace", timeout=180)
                rc, out = proc.returncode, proc.stdout + proc.stderr
            except subprocess.TimeoutExpired:
                rc, out = "timeout", ""
            lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
            check("%s: ran exactly once (%d run(s): %s)" % (name, len(lines), lines), len(lines) == 1)
            if expected is None:
                ok = isinstance(rc, int) and rc != 0
            else:
                ok = rc == expected
            check("%s: exit code %s (expected %s)" % (name, rc, "non-zero" if expected is None else expected), ok)
            if not ok or len(lines) != 1:
                tail = [l for l in out.splitlines() if l.strip()][-6:]
                print("    output tail: %s" % tail, flush=True)
    print("cmd_single_execution: %d passed, %d failed" % (passed, failed), flush=True)
    return failed


failures = main()
if failures:
    sys.exit(1)
