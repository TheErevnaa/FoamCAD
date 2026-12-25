# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check, BUG-4995: a document keeps the label asked for when no open document has it.

With any other document open, "Design_00" was shown as "Design_" and "Pump_100" as "Pump_". Only a real clash gets a
number, and never one that another open document has. Opening a file and Save As show the file's name.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/document_label_beside_open_check.py      Judged by [PASS]/[FAIL] lines.
"""

import os
import tempfile

import FoamApp

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] BUG-4995 %s" % ("PASS" if condition else "FAIL", label), flush=True)


def labels():
    return [document.Label for document in FoamApp.listDocuments().values()]


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


project = os.environ.pop("FOAMCAD_PROJECT_DIR", None)
try:
    close_all()
    FoamApp.newDocument("Other")
    for asked in ((), ("Bracket2",), ("Pump_100",), ("Pump_5",), ("Pump_",)):
        made = FoamApp.newDocument(*asked)
        wanted = asked[0] if asked else "Design_00"
        check("%s keeps its label (%s, name %s)" % (wanted, made.Label, made.Name), made.Label == wanted)
    for asked in ("Pump_100", "Pump_5", "Pump_", "Other", "Bracket2"):
        before = labels()
        made = FoamApp.newDocument(asked)
        base = asked.rstrip("0123456789")
        check("a second %s gets a number of its own (%s)" % (asked, made.Label),
              made.Label not in before and made.Label.startswith(base) and made.Label[len(base):].isdigit())
    close_all()
    with tempfile.TemporaryDirectory() as folder:
        first = FoamApp.newDocument("Other")
        path = os.path.join(folder, "Design_00.foamcad")
        saved = FoamApp.newDocument("Bracket")
        saved.saveAs(path)
        check("Save As shows the file's name (%s)" % saved.Label, saved.Label == "Design_00")
        FoamApp.closeDocument(saved.Name)
        opened = FoamApp.openDocument(path)
        check("an opened file shows its name (%s, name %s)" % (opened.Label, opened.Name),
              (opened.Label, opened.Name) == ("Design_00", "Design_00"))
        new = FoamApp.newDocument()
        check("the next new document is Design_01 (%s)" % new.Label, new.Label == "Design_01")
        close_all()
except Exception:  # noqa: BLE001 - reported as a failure
    import traceback

    traceback.print_exc()
    check("the check ran to the end", False)
finally:
    if project is not None:
        os.environ["FOAMCAD_PROJECT_DIR"] = project
    close_all()
print("DOCUMENT LABEL: %d pass, %d fail" % (passed, failed), flush=True)
