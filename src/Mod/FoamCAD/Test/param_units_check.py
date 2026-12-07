# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-06 / PM-4 evidence: unit-aware parameter expressions on a real document.

Q17 subset: unit-aware equations, cycle, invalid range.

    box length = 2*width + 10 mm ; width 20 -> 50 mm ; width 1 in -> 60.8 mm
    a = b + 1, b = a + 1 refused with the cycle path
    a range violation refused, model unchanged
    a dimension mismatch ("length + angle") refused at definition
    expressions survive save / reopen, and one Undo reverts a driver change

Run:  foamcadcmd Test/param_units_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.agent import persistence as history  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import load_from_document, save_to_document  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def _facade(doc, regions, graph=None, journal=None):
    facade = Facade(document=doc, graph=graph or RevisionGraph(root_actor="user"),
                    regions=regions, capabilities=CapabilityRegistry.from_csv(),
                    journal=journal if journal is not None else OperationJournal())
    register_param(facade)
    register_naming(facade)
    return facade


def _run(facade, command_id, **params):
    return facade.execute(Command(command_id, Actor.USER, Source.GUI, facade.head,
                                  uuid4().hex, params))


def _rows(facade):
    return {row["export_name"]: row for row in facade.parameters()}


def main() -> int:
    print("=" * 72)
    print("FoamCAD CR-06 unit-aware parameter check")
    print("=" * 72)

    doc = FoamApp.newDocument("UnitsAuthor")
    doc.UndoMode = 1
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
    doc.recompute()
    regions = RegionTable()
    facade = _facade(doc, regions)

    print("\n[1] Define width and the expression-driven length")
    r = _run(facade, "PARAM.REGISTER", name="Width", value=Quantity(20.0, "mm"))
    check(r.succeeded, f"width registered ({r.status.value})")
    r = _run(facade, "PARAM.REGISTER", name="Box length", formula="2*width + 10 mm",
             maximum=Quantity(100.0, "mm"))
    check(r.succeeded, f"box_length = 2*width + 10 mm registered ({r.status.value}: {r.message})")
    rows = _rows(facade)
    check(rows["box_length"]["dimension"] == "length" and rows["box_length"]["unit"] == "mm",
          f"dimension inferred from the expression: {rows['box_length']['dimension']} "
          f"[{rows['box_length']['unit']}]")
    check(abs(rows["box_length"]["value"] - 50.0) < 1e-9,
          f"width 20 mm -> box_length {rows['box_length']['value']} mm")
    for pid, prop in (("box_length", "Length"), ("width", "Width")):
        r = _run(facade, "PARAM.BIND.PROPERTY", parameter=pid, object="Block", property=prop)
        check(r.succeeded, f"{pid} bound to Block.{prop}")

    print("\n[2] Drive the model from the expression, one undo step")
    undo0 = doc.UndoCount
    r = _run(facade, "PARAM.REGENERATE", values={"width": Quantity(1.0, "in")})
    check(r.succeeded or r.needs_review, f"width = 1 in applied ({r.status.value}: {r.message})")
    check(abs(box.Length.Value - 60.8) < 1e-9 and abs(box.Width.Value - 25.4) < 1e-9,
          f"model: Length {box.Length.Value} mm (want 60.8), Width {box.Width.Value} mm (want 25.4)")
    check(doc.UndoCount - undo0 == 1, f"one undo step ({list(doc.UndoNames)[:2]})")
    doc.undo()
    facade.sync_semantics_from_document()
    # BUG-2484: the binds in [1] already applied box_length = 2*20 + 10 = 50, so that is the model Undo restores.
    check(abs(box.Length.Value - 50.0) < 1e-9, f"one Undo restores the model (Length {box.Length.Value})")
    check(abs(_rows(facade)["width"]["value"] - 20.0) < 1e-9
          and abs(_rows(facade)["box_length"]["value"] - 50.0) < 1e-9,
          "and the parameter values")
    r = _run(facade, "PARAM.REGENERATE", values={"width": Quantity(20.0, "mm")})
    check(abs(box.Length.Value - 50.0) < 1e-9, f"width 20 mm -> Block.Length {box.Length.Value} mm")

    print("\n[3] Cycle refused with its path")
    _run(facade, "PARAM.REGISTER", name="A", value=Quantity(1.0, "mm"))
    _run(facade, "PARAM.REGISTER", name="B", formula="a + 1 mm")
    r = _run(facade, "PARAM.REPLACE", parameter="a", formula="b + 1 mm")
    check(not r.succeeded and "a -> b -> a" in r.message, f"cycle refused: {r.message}")
    check(_rows(facade)["a"]["formula"] == "", "a is unchanged after the refusal")

    print("\n[4] Dimension mismatch refused at definition")
    _run(facade, "PARAM.REGISTER", name="Tilt", value=Quantity(10.0, "deg"))
    r = _run(facade, "PARAM.REGISTER", name="Bad", dimension="length", formula="width + tilt")
    check(not r.succeeded and "angle" in r.message and "length" in r.message,
          f"length + angle refused: {r.message}")
    check("bad" not in _rows(facade), "nothing registered")
    r = _run(facade, "PARAM.REGISTER", name="Slope", formula="sin(tilt) * width")
    check(r.succeeded and _rows(facade)["slope"]["dimension"] == "length",
          f"sin(angle) * length accepted, dimension {_rows(facade).get('slope', {}).get('dimension')}")

    print("\n[5] Range violation refused, model unchanged")
    before = (box.Length.Value, box.Width.Value, _rows(facade)["width"]["value"])
    undo1 = doc.UndoCount
    r = _run(facade, "PARAM.REGENERATE", values={"width": Quantity(200.0, "mm")})
    check(not r.succeeded and "maximum" in r.message, f"driven length above its maximum refused: {r.message}")
    check((box.Length.Value, box.Width.Value, _rows(facade)["width"]["value"]) == before
          and doc.UndoCount == undo1, "model, parameters and undo stack unchanged")
    r = _run(facade, "PARAM.SET", parameter="width", value=Quantity(200.0, "mm"))
    check(not r.succeeded and _rows(facade)["width"]["value"] == 20.0, "PARAM.SET refused the same way")

    print("\n[6] Save and reopen keeps the expressions")
    save_to_document(doc, regions)
    history.save_to_document(facade)
    path = str(Path(tempfile.mkdtemp(prefix="foamcad_units_")) / "units.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc2 = FoamApp.openDocument(path)
    doc2.UndoMode = 1
    graph, journal = history.load_from_document(doc2)
    regions2 = load_from_document(doc2)
    regions2.bind_document(doc2.Name)
    facade2 = _facade(doc2, regions2, graph, journal)
    rows = _rows(facade2)
    check(rows["box_length"]["formula"] == "2*width + 10 mm",
          f"expression after reopen: {rows['box_length']['formula']!r}")
    check(rows["box_length"]["dimension"] == "length" and rows["box_length"]["maximum"] == 100.0,
          "dimension and range after reopen")
    r = _run(facade2, "PARAM.REGENERATE", values={"width": Quantity(1.0, "in")})
    block2 = doc2.getObject("Block")
    check(abs(block2.Length.Value - 60.8) < 1e-9,
          f"reopened model still driven: width 1 in -> Length {block2.Length.Value} mm")
    FoamApp.closeDocument(doc2.Name)

    print("\n" + "=" * 72)
    print("RESULT: " + ("PASS" if not _failures else f"FAIL ({len(_failures)}): {_failures}"))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
