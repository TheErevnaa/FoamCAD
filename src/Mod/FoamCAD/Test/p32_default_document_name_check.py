# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check, PLAN-032: a document made without a name is Design_00, Design_01, ...

A number an open document has, or a model in the project's folder (FOAMCAD_PROJECT_DIR) has, is skipped, so a first
save under the proposed name replaces no file. A name that is given stays as given.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/p32_default_document_name_check.py      Judged by [PASS]/[FAIL] lines.
"""

import os
import tempfile
from pathlib import Path

import FoamApp

KEY = "FOAMCAD_PROJECT_DIR"
passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


before, made = os.environ.pop(KEY, None), []


def new(*name):
    made.append(FoamApp.newDocument(*name))
    return made[-1].Name, made[-1].Label


try:
    first, second, named = new(), new(), new("Bracket")
    check("the first is Design_00 (%s, %s)" % first, first == ("Design_00", "Design_00"))
    check("the next is Design_01 (%s, %s)" % second, second == ("Design_01", "Design_01"))
    check("a given name stays (%s, %s)" % named, named == ("Bracket", "Bracket"))
    FoamApp.closeDocument(made.pop(0).Name)
    check("a number that is free again is used", new()[0] == "Design_00")
    with tempfile.TemporaryDirectory() as project:
        Path(project, "Design_02.foamcad").write_bytes(b"")
        os.environ[KEY] = project
        name = new()[0]
        check("a name saved in the project is skipped (%s)" % name, name == "Design_03")
except Exception:  # noqa: BLE001 - reported as a failure
    import traceback

    traceback.print_exc()
    check("the check ran to the end", False)
finally:
    os.environ.pop(KEY, None)
    if before is not None:
        os.environ[KEY] = before
    for document in made:
        FoamApp.closeDocument(document.Name)
print("DEFAULT DOCUMENT NAME: %d pass, %d fail" % (passed, failed), flush=True)
