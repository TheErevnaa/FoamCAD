"""Regression guard: the GUI session cache must notice a reopened document.

`Gui.commands.session` caches a Facade per document NAME. `forget()` existed to
invalidate that cache and was never called from anywhere -- no document-close
hook was ever wired to it. So closing a document and opening another with the
same name (the default 'Unnamed' makes that ordinary) left every command
failing with "Cannot access attribute 'openTransaction' of deleted object",
because the cached Facade still held the destroyed document.

Needs a real GUI session because `Gui.commands` imports FoamGui at module
scope. Run:  python Distribution/gui_evidence.py --script Test/session_cache_gui_evidence.py
"""
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "Gui"))

import FoamApp  # noqa: E402
import commands  # noqa: E402

NAME = "SessionProbe"
results = []


def check(condition, description):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description), flush=True)
    results.append(bool(condition))


doc1 = FoamApp.newDocument(NAME)
facade1 = commands.session(doc1)
check(facade1 is not None, "a session is built for the first document")

FoamApp.closeDocument(doc1.Name)
doc2 = FoamApp.newDocument(NAME)          # same name, brand new object
facade2 = commands.session(doc2)

check(facade2 is not facade1, "the stale session is discarded on reopen")
check(facade2.document is doc2, "the rebuilt session holds the live document")

# The failure this guards: a cached Facade holding a destroyed document raised
# on the first transaction any command opened.
try:
    doc2.openTransaction("probe")
    doc2.abortTransaction()
    usable = True
except Exception as exc:  # noqa: BLE001
    usable = False
    print("     -> %s" % (exc,))
check(usable, "a command can open a transaction after reopen")

FoamApp.closeDocument(doc2.Name)
print("")
print("SESSION PROBE: %s" % ("ALL CHECKS PASSED" if all(results) else "FAILED"))
