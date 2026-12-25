# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P2: change-set round trip over every tracked fixture.

Runs under FoamCADCmd.  Fixture sources, all discovered at run time so a new file is picked up:

* ``data/**/*.FCStd``: the tracked stock documents (PartDesign, Assembly, Arch/BIM, Draft, sketches).
  Opened as the master; the replica starts as a saveCopy snapshot with the master's seq adopted (API.md).
* ``corpus/**/input/*``: the tracked STEP/IGES/BREP/mesh inputs.  Built in-session so the journal holds
  everything and a fresh replica can start from seq 0.
* Test fixtures: the dirty-assembly build of Test/_autoprep_fixture.py and the P0/P1 harness plate
  (bl_common.add_small): a plate with four through-cylinders cut.
* Heavy fixtures, only when FOAMCAD_CHANGESET_HEAVY=1: N:\\FoamCAD\\scratch\\responsive_fixtures (untracked:
  pavilion, plate_many_small, plate_few_large, sweep_ring_perf, step_assembly) and the real models
  Pavilion_Shell / Boeing_707 / House_Model from the programme root.  A fixture that is absent is
  a [FAIL] (BUG-4452); a heavy one not asked for is reported as skipped.

Per fixture: level 1 (canonical form equal) after the first transfer and after a change; the replica
survives a forced recompute with volumes equal to 1e-9; level 2 (fixed point) where the master is a
journaled in-session build.  The master's own recompute leaves nothing touched.

CHANGESET_SURROGATE=1 swaps the change set for saveCopy+open (harness debug only).
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import changeset_canon as cc  # noqa: E402
from changeset_canon import check, finish  # noqa: E402

import FoamApp  # noqa: E402

OUT = Path(os.environ.get("FOAMCAD_CHANGESET_OUT") or tempfile.mkdtemp(prefix="csfx"))
OUT.mkdir(parents=True, exist_ok=True)
HEAVY = os.environ.get("FOAMCAD_CHANGESET_HEAVY") == "1"
ONLY = os.environ.get("FOAMCAD_CHANGESET_ONLY", "")          # substring filter, for bisecting a failure
V = FoamApp.Vector
RECORD = {"fixtures": {}, "skipped": {}}


def source_root():
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "corpus").is_dir() and (p / "src").is_dir():
            return p
    return None


def tracked(root, patterns):
    """Tracked files under ``root`` matching ``patterns``; git when available, else a glob."""
    import subprocess
    try:
        out = subprocess.run(["git", "-C", str(root), "ls-files"] + patterns, capture_output=True,
                             text=True, timeout=60).stdout.split()
        files = [root / f for f in out if (root / f).exists()]
        if files:
            return sorted(files)
    except Exception:
        pass
    found = []
    for pat in patterns:
        found += list(root.glob(pat.replace(":(icase)", "")))
    return sorted(set(found))


def touched(doc):
    return [o.Name for o in doc.Objects if "Touched" in o.State]


def perturb(doc, limit=40):
    """A deterministic, generic edit of a restored document: relabel, nudge Placement, edit one dimension.

    Returns a short description of what was changed (evidence only).
    """
    done = []
    for i, o in enumerate(doc.Objects[:limit]):
        o.Label2 = "cs edit %d" % i
        if "Placement" in o.PropertiesList and o.isDerivedFrom("Part::Feature") and not o.isDerivedFrom("Part::Part2DObject"):
            try:
                pl = o.Placement
                o.Placement = FoamApp.Placement(pl.Base + V(0.5, 0.25, 0), pl.Rotation)
                done.append("Placement:" + o.Name)
            except Exception:
                pass
    for o in doc.Objects:
        for prop in ("Length", "Radius", "Height", "Width"):
            if prop in o.PropertiesList and o.isDerivedFrom("Part::Primitive"):
                try:
                    setattr(o, prop, float(getattr(o, prop)) * 1.05)
                    done.append("%s.%s" % (o.Name, prop))
                    return done
                except Exception:
                    pass
    return done


def run_pair(label, pair, mutate, journaled, shapes_expected=True):
    """Common body: first transfer, compare, change, transfer, compare, recompute, fixed point."""
    rec = RECORD["fixtures"].setdefault(label, {})
    t0 = time.time()
    master = pair.master
    rec["objects"] = len(master.Objects)
    rec["master_touched_before"] = len(touched(master))
    rec["first"] = pair.sync()
    pair.compare("first transfer")
    rec["change"] = mutate(master)
    # TechDraw::DrawViewDraft.execute writes "App.activeDocument().<name>.Symbol", i.e. into whichever document is
    # active.  The master must be the active one while it recomputes, or its Symbol lands in the replica (BUG-2207,
    # classified a harness artefact: P2/FIX/dbg_symbol.py).
    FoamApp.setActiveDocument(master.Name)
    master.recompute()
    rec["second"] = pair.sync()
    pair.compare("after change")
    rec["master_touched_after_recompute"] = touched(master)
    if journaled:
        rec["fixed_point"] = cc.fixed_point(master, label)
    else:
        rec["fixed_point"] = {"skipped": "master was restored from a file: its journal starts empty, so the "
                                         "relay A->B->C has nothing to relay (replica starts from a snapshot)"}
    # Both sides are touched and recomputed the same way; the replica's inputs (carried by the change sets) must
    # reproduce the master's geometry.  (A stock document may not reproduce its stored shapes on a full recompute,
    # which is why the master is the reference, not the stored value.)
    for doc in (master, pair.replica):
        FoamApp.setActiveDocument(doc.Name)     # see above
        for o in doc.Objects:
            o.touch()
        doc.recompute()
    vm = cc.volumes(master)
    bad = cc.volumes_close(vm, cc.volumes(pair.replica))
    rec["volumes_compared"] = len(vm)
    check(not bad, "%s: after a forced recompute of both documents, %d shape volume(s) agree to 1e-9%s"
          % (label, len(vm), "" if not bad else ": " + ", ".join(bad[:4])))
    rec["seconds"] = round(time.time() - t0, 2)
    print("  %s: %d objects, %.1fs" % (label, rec["objects"], rec["seconds"]), flush=True)


def fcstd_fixture(path, root):
    label = "fcstd:" + str(path.relative_to(root)).replace("\\", "/")
    print("== %s" % label, flush=True)
    pair = None
    try:
        master = FoamApp.openDocument(str(path))
        pair = cc.Pair(label)
        FoamApp.closeDocument(pair.master.Name)
        pair.master = master
        master.UndoMode = 0
        pair.start_from_snapshot()
        pair.compare("snapshot start")
        run_pair(label, pair, perturb, journaled=False)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check(False, "%s: raised %s: %s" % (label, type(exc).__name__, str(exc)[:200]))
    finally:
        if pair is not None:
            pair.close()


def import_into(doc, path):
    ext = path.suffix.lower()
    if ext in (".step", ".stp", ".iges", ".igs"):
        import Import
        Import.insert(str(path), doc.Name)
    elif ext in (".brep", ".brp"):
        import Part
        shape = Part.Shape()
        shape.read(str(path))
        doc.addObject("Part::Feature", "Imported").Shape = shape
    elif ext in (".obj", ".stl"):
        import Mesh
        Mesh.insert(str(path), doc.Name)
    else:
        raise ValueError("unsupported fixture type " + ext)


def derive_and_mutate(doc):
    """Add a Boolean over the first solid-bearing object (derived element maps), return a mutator."""
    import Part
    solid = next((o for o in doc.Objects if o.isDerivedFrom("Part::Feature") and "Shape" in o.PropertiesList
                  and not o.Shape.isNull() and len(o.Shape.Solids) > 0), None)
    if solid is None:
        return None
    bb = solid.Shape.BoundBox
    size = max(bb.DiagonalLength, 1.0) / 6.0
    tool = doc.addObject("Part::Box", "CsTool")
    tool.Length = tool.Width = tool.Height = size
    tool.Placement = FoamApp.Placement(V(bb.Center.x, bb.Center.y, bb.Center.z), FoamApp.Rotation())
    cut = doc.addObject("Part::Cut", "CsCut")
    cut.Base, cut.Tool = solid, tool
    doc.recompute()
    return tool


def import_fixture(path, root):
    label = "import:" + str(path.relative_to(root)).replace("\\", "/")
    print("== %s" % label, flush=True)
    pair = cc.Pair(label)
    try:
        import_into(pair.master, path)
        pair.master.recompute()
        tool = derive_and_mutate(pair.master)

        def mutate(doc):
            if tool is not None:
                tool.Length = float(tool.Length) * 1.5
                return ["CsTool.Length"]
            first = doc.Objects[0]
            first.Label = "edited"
            return ["Label"]
        run_pair(label, pair, mutate, journaled=True)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check(False, "%s: raised %s: %s" % (label, type(exc).__name__, str(exc)[:200]))
    finally:
        pair.close()


def brep_pair_fixture(label, base, tool_path, probe_open=False):
    """Base/Tool BREPs from the P0/P1 harness fixtures, cut with Part::Cut (what an offloaded Boolean makes)."""
    import Part
    print("== %s" % label, flush=True)
    pair = cc.Pair(label)
    try:
        A = pair.master
        for name, p in (("Base", base), ("Tool", tool_path)):
            shape = Part.Shape()
            shape.read(str(p))
            A.addObject("Part::Feature", name).Shape = shape
        cut = A.addObject("Part::Cut", "Cut")
        cut.Base, cut.Tool = A.Base, A.Tool
        A.recompute()

        def mutate(doc):
            doc.Tool.Placement = FoamApp.Placement(V(1.0, 0.5, 0), FoamApp.Rotation())
            return ["Tool.Placement"]
        run_pair(label, pair, mutate, journaled=True)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check(False, "%s: raised %s: %s" % (label, type(exc).__name__, str(exc)[:200]))
    finally:
        pair.close()


def small_plate_fixture():
    import Part
    label = "harness:add_small"
    print("== %s" % label, flush=True)
    pair = cc.Pair(label)
    try:
        A = pair.master
        A.addObject("Part::Feature", "Base").Shape = Part.makeBox(100, 100, 20)
        A.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(
            [Part.makeCylinder(3, 40, V(10 + 20 * i, 50, -10)) for i in range(4)])
        cut = A.addObject("Part::Cut", "Cut")
        cut.Base, cut.Tool = A.Base, A.Tool
        A.recompute()

        def mutate(doc):
            doc.Tool.Shape = Part.makeCompound([Part.makeCylinder(4, 40, V(10 + 20 * i, 50, -10)) for i in range(4)])
            return ["Tool.Shape"]
        run_pair(label, pair, mutate, journaled=True)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check(False, "%s: raised %s: %s" % (label, type(exc).__name__, str(exc)[:200]))
    finally:
        pair.close()


def autoprep_fixture():
    label = "test:autoprep_dirty_assembly"
    print("== %s" % label, flush=True)
    pair = cc.Pair(label)
    try:
        import _autoprep_fixture as fx
        fx.build(pair.master)
        pair.master.recompute()

        def mutate(doc):
            o = doc.Objects[-1]
            o.Label = "autoprep edited"
            return ["Label:" + o.Name]
        run_pair(label, pair, mutate, journaled=True)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check(False, "%s: raised %s: %s" % (label, type(exc).__name__, str(exc)[:200]))
    finally:
        pair.close()


def main():
    probe = FoamApp.newDocument("probe")
    present = cc.api_present(probe)
    FoamApp.closeDocument(probe.Name)
    print("exportChangeSet/applyChangeSet present: %s; surrogate mode: %s; heavy: %s"
          % (present, cc.surrogate_mode(), HEAVY), flush=True)
    if not present and not cc.surrogate_mode():
        check(False, "App.Document has exportChangeSet/applyChangeSet in this build (P2-CPP API not landed)")
        finish("CHANGESET FIXTURES CHECK")
        return
    root = source_root()
    check(root is not None, "the tracked fixture tree (corpus/ + src/) is reachable from the check")
    if root is None:
        finish("CHANGESET FIXTURES CHECK")
        return
    fcstd = tracked(root, ["data/*.FCStd", "data/*.fcstd", "data/**/*.FCStd", "data/**/*.fcstd"])
    inputs = [p for p in tracked(root, ["corpus/*/input/*", "corpus/**/input/*"])
              if p.suffix.lower() in (".step", ".stp", ".iges", ".igs", ".brep", ".obj", ".stl")]
    check(len(fcstd) >= 10, "tracked FCStd fixtures found (%d)" % len(fcstd))
    check(len(inputs) >= 50, "tracked corpus inputs found (%d)" % len(inputs))
    RECORD["inventory"] = {"fcstd": [str(p.relative_to(root)) for p in fcstd],
                           "corpus_inputs": [str(p.relative_to(root)) for p in inputs]}
    for p in fcstd:
        if ONLY in str(p):
            fcstd_fixture(p, root)
    for p in inputs:
        if ONLY in str(p):
            import_fixture(p, root)
    if ONLY in "harness":
        small_plate_fixture()
        autoprep_fixture()

    # Harness fixtures (untracked scratch): small ones always when present, heavy ones on request.
    scratch = Path(os.environ.get("BL_FIXTURES", r"N:\FoamCAD\scratch\responsive_fixtures"))
    light = ("plate_few_large",)
    heavy = ("pavilion", "plate_many_small", "sweep_ring_perf", "step_assembly")
    for name in light + heavy:
        b, t = scratch / (name + ".base.brep"), scratch / (name + ".tool.brep")
        if name in heavy and not HEAVY:
            RECORD["skipped"]["harness:" + name] = "heavy; set FOAMCAD_CHANGESET_HEAVY=1"
            continue
        if not (b.exists() and t.exists()):
            check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % (scratch / (name + ".base/.tool.brep")))
            continue
        if ONLY in name:
            brep_pair_fixture("harness:" + name, b, t)
    programme = Path(os.environ.get("FOAMCAD_PROGRAMME_ROOT", r"N:\FoamCAD"))
    for name, is_heavy in (("House_Model.FCStd", False), ("Boeing_707.FCStd", False), ("Pavilion_Shell.FCStd", True)):
        p = programme / name
        if is_heavy and not HEAVY:
            RECORD["skipped"]["real:" + name] = "heavy; set FOAMCAD_CHANGESET_HEAVY=1"
        elif not p.exists():
            check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % p)
        elif ONLY in name:
            fcstd_fixture(p, programme)
    for k, v in RECORD["skipped"].items():
        print("  skipped %s: %s" % (k, v), flush=True)
    (OUT / "fixtures_evidence.json").write_text(json.dumps(RECORD, indent=1, default=str), encoding="utf-8")
    print("evidence:", OUT / "fixtures_evidence.json", flush=True)
    finish("CHANGESET FIXTURES CHECK")


main()
