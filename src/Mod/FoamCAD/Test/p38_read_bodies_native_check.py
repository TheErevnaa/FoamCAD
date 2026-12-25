# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-31-4 (found beside it): a body that another one only reads stays in the model and in every exported file.

A box as long as another box, a cell with a body's height, a box attached to another's face and a link property the
user added used to count as features built from the body they read; the files were written without it.

Run: Distribution/run_checks.py --filter p38_read_bodies_native_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p38_export_cases import Model, check, finish  # noqa: E402
from p38_world import watchdog  # noqa: E402

import Mesh  # noqa: E402
import Part  # noqa: E402

FOLDER = tempfile.mkdtemp(prefix="p38_")


def expression(doc, _read, reader):
    reader.setExpression("Length", "Read.Length * 2")


def attachment(doc, read, reader):
    reader.AttachmentSupport = [(read, ("Face6",))]
    reader.MapMode = "FlatFace"


def user_property(doc, read, reader):
    reader.addProperty("App::PropertyLink", "Reference", "Data")
    reader.Reference = read


def cell(doc, _read, _reader):
    doc.addObject("Spreadsheet::Sheet", "Sheet").set("A1", "=Read.Length")


def cut(doc, read, reader):
    result = doc.addObject("Part::Cut", "Result")
    result.Base, result.Tool = read, reader
    reader.Placement.Base.x = 5


def cut_and_read(doc, read, reader):
    cut(doc, read, reader)
    doc.getObject("Result").addProperty("App::PropertyLink", "Reference", "Data")
    doc.getObject("Result").Reference = read


def cases():
    for make, wanted in ((expression, ["Read", "Reader"]), (attachment, ["Read", "Reader"]),
                         (user_property, ["Read", "Reader"]), (cell, ["Read", "Reader"]),
                         (cut, ["Result"]), (cut_and_read, ["Result"])):
        model = Model()
        read, reader = (model.doc.addObject("Part::Box", name) for name in ("Read", "Reader"))
        reader.Placement.Base.x = 50
        make(model.doc, read, reader)
        model.doc.recompute()
        volume = sum(model.doc.getObject(name).Shape.Volume for name in wanted)
        for kind in ("step", "stl"):
            path = os.path.join(FOLDER, "%s.%s" % (make.__name__, kind))
            result = model.run("DOC.EXPORT." + kind.upper(), path=path, overwrite=True)
            found = (Part.read(path) if kind == "step" else Mesh.Mesh(path)).Volume if result.succeeded else result.message
            check("%s: %s holds %s" % (make.__name__, kind, " and ".join(wanted)),
                  result.succeeded and abs(found - volume) < 1e-3 * volume, found)
        model.close()


if __name__ in ("__main__", "p38_read_bodies_native_check"):
    watchdog(100)
    raise SystemExit(finish((cases,)))
