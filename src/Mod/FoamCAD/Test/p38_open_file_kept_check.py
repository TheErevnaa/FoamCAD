# SPDX-License-Identifier: LGPL-2.1-or-later
"""No command writes over a file that is open here, nor over a model file with something that is no model (PLAN-038).

- F-15-2: DOC.SAVE_AS and Pack and Go with overwrite, onto the file of another open document.
- F-25-1: a Pack and Go that fails half way leaves the folder as it was.
- F-25-2: the spreadsheet and wrap exports onto a .foamcad file; the wrap export asks before it replaces a file.
- F-25-3: layer names of a STEP file with letters beyond ASCII.
Run: Distribution/run_checks.py --filter p38_open_file_kept_check
"""
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, check, finish, holds, is_main, mm, watchdog  # noqa: E402

import FoamApp  # noqa: E402


def new(path, *boxes):
    doc = FoamApp.newDocument(Path(path).stem)
    for name in boxes:
        doc.addObject("Part::Box", name)
    doc.recompute()
    doc.saveAs(str(path))
    return doc


def save_as():
    """F-15-2 Save As onto the file of another open document"""
    root = Path(tempfile.mkdtemp())
    new(root / "a.foamcad", "BoxA")
    b = Model(document=new(root / "b.foamcad", "BoxB"))
    result = b.run("DOC.SAVE_AS", path=str(root / "a.foamcad"), overwrite=True)
    check("F-15-2 Save As over an open document is refused", not result.succeeded, holds(root / "a.foamcad"))
    check("F-15-2 and the refusal names the open document", "open" in str(result.message), result.message)
    check("F-15-2 the file still holds its own model", holds(root / "a.foamcad") == ["BoxA"], holds(root / "a.foamcad"))
    b = Model(document=new(root / "d.foamcad", "BoxD"))
    check("control: over its own file", b.run("DOC.SAVE_AS", path=str(root / "d.foamcad"), overwrite=True).succeeded)
    closed = new(root / "closed.foamcad", "BoxC")
    FoamApp.closeDocument(closed.Name)
    result = b.run("DOC.SAVE_AS", path=str(root / "closed.foamcad"), overwrite=True)
    check("control: over the file of a closed document", result.succeeded and holds(root / "closed.foamcad") == ["BoxD"],
          result.message)


def assembly(folder):
    wheel = new(folder / "Wheel.foamcad", "NewWheel")
    top = FoamApp.newDocument("Top")
    top.saveAs(str(folder / "Top.foamcad"))
    top.addObject("App::Link", "L").LinkedObject = wheel.Objects[0]
    top.recompute()
    top.save()
    return Model(document=top)


def pack():
    """F-15-2, F-25-1 Pack and Go"""
    root = Path(tempfile.mkdtemp())
    for name in ("source", "open", "held", "free"):
        (root / name).mkdir()
    model = assembly(root / "source")
    check("control: into an empty folder", model.run("DOC.PACK_AND_GO", target=str(root / "free")).succeeded)
    new(root / "open" / "Wheel.foamcad", "MyWork")
    result = model.run("DOC.PACK_AND_GO", target=str(root / "open"), overwrite=True)
    found = holds(root / "open" / "Wheel.foamcad")
    check("F-15-2 Pack and Go over an open file is refused, the file is kept", not result.succeeded and found == ["MyWork"],
          (str(result.message)[:120], found))
    for name in ("Top", "Wheel"):
        FoamApp.closeDocument(new(root / "held" / (name + ".foamcad"), "Earlier" + name).Name)
    with open(root / "held" / "Wheel.foamcad", "rb"):  # any other program that reads the file
        result = model.run("DOC.PACK_AND_GO", target=str(root / "held"), overwrite=True)
    left = {p.name: holds(p) for p in (root / "held").glob("*.foamcad")}
    check("control: a held target makes the pack fail", not result.succeeded, left)
    check("F-25-1 the failed pack leaves the earlier files",
          left == {"Top.foamcad": ["EarlierTop"], "Wheel.foamcad": ["EarlierWheel"]}, left)


def exports():
    """F-25-2 exports onto a model file"""
    root = Path(tempfile.mkdtemp())

    def model_with(name):
        doc = new(root / (name + ".foamcad"), "Box")
        doc.addObject("Spreadsheet::Sheet", "Sheet").set("A1", "1")
        doc.recompute()
        doc.save()
        return Model(document=doc)

    for name, command, key, more in (
            ("sheet", "CAD.SPREADSHEET.EXPORT", "path", {"sheet": "Sheet", "overwrite": True}),
            ("wrap", "PREP.WRAP.ENVELOPE", "export_path", {"targets": ["Box"], "resolution": mm(5)})):
        model = model_with(name)
        path = root / (name + ".foamcad")
        result = model.run(command, **{key: str(path)}, **more)
        check("F-25-2 %s onto the open model is refused, the model is kept" % command,
              not result.succeeded and holds(path) == ["Box"], (str(result.message)[:120], holds(path)))
        free = root / (name + (".csv" if name == "sheet" else ".stl"))
        check("control: %s onto a free name" % command, model.run(command, **{key: str(free)}, **more).succeeded and free.is_file())
        model.close()
    model = model_with("ask")
    mine = root / "mine.stl"
    mine.write_text("the user's")
    result = model.run("PREP.WRAP.ENVELOPE", targets=["Box"], resolution=mm(5), export_path=str(mine))
    check("F-25-2 the wrap export does not replace a file unasked", not result.succeeded and mine.read_text() == "the user's",
          result.message)


def step_layers():
    """F-25-3 layer names of a STEP file"""
    import Import

    root = Path(tempfile.mkdtemp())
    doc = new(root / "x.foamcad", "Box")
    plain = root / "plain.step"
    Import.export([doc.Box], str(plain))
    text = plain.read_text(encoding="latin-1")
    solid = re.search(r"#(\d+)\s*=\s*MANIFOLD_SOLID_BREP", text).group(1)
    for label, word, wanted, encoding in (
            ("control: ASCII", "Walls", "Walls", "ascii"), ("F-25-3 escapes of the standard", "W\\X2\\00E4\\X0\\nde", "Wände", "ascii"),
            ("F-25-3 raw UTF-8", "Wände", "Wände", "utf-8")):
        path = root / ("layer_%s.step" % len(label))
        path.write_bytes(text.replace("ENDSEC;\nEND-ISO", "#99901 = PRESENTATION_LAYER_ASSIGNMENT('%s','',(#%s));\nENDSEC;\nEND-ISO"
                                      % (word, solid)).encode(encoding))
        model = Model("Import")
        model.must("DOC.IMPORT.STEP", path=str(path))
        layers = [getattr(o, p) for o in model.doc.Objects for p in o.PropertiesList if p in ("Layer", "FoamCADLayer")]
        check(label + ": the layer keeps its name", wanted in [str(x) for x in layers], layers)
        model.close()


if is_main(__name__):
    watchdog(170)
    raise SystemExit(finish(save_as, pack, exports, step_layers))
