# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P7-GATE: the non-facade path gate (design Plan/artifacts/multicore-20261106/P7/DES/DESIGN.md section 5).

Every way the model can change outside the facade has a row in Test/nonfacade/ledger.csv (route, task, delegated or
exception, with a cost and a reason for every exception). This test fails when a new path appears without one.
Plain CPython, no Qt.

  G1 code surface   mutating calls in Gui/*.py (recompute, addObject, openDocument, ...) against code_surface.csv
  G2 command surface FoamGui.runCommand(...) of a non-FoamCAD, non-view command outside Gui/native_tasks.py
  G3 ribbon surface a ribbon button with no facade op whose command is not covered by a ledger row
  G4 observers      every addDocumentObserver call site, with mutates yes/no and the guard test for a mutating one
  G5 ledger         census ids present, decisions valid, every exception has a cost basis and a reason, anchors exist
  G6 negative control the gate rejects a planted doc.recompute() and a planted native ribbon button

Updating after a lane changed call sites:  python Test/test_nonfacade_paths.py --update
rewrites Test/nonfacade/code_surface.csv from the tree (keeping ledger ids of keys that still exist); any new key gets
the id "?" and the test fails until you replace it with a ledger id. --scan prints the current hits with file:line.
"""
import ast
import csv
import fnmatch
import importlib.util
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)  # src/Mod/FoamCAD
LEDGER = os.path.join(HERE, "nonfacade", "ledger.csv")
SURFACE = os.path.join(HERE, "nonfacade", "code_surface.csv")
GUI = os.path.join(ROOT, "Gui")

CALLS = {"recompute", "addObject", "removeObject", "openTransaction", "commitTransaction", "abortTransaction",
         "openDocument", "newDocument", "closeDocument", "saveCopy", "save", "saveAs", "undo", "redo", "copyObject",
         "importFrom", "restore", "setExpression", "touch", "moveObject", "addObjects", "removeObjects"}
ASSIGNS = {"Meta", "Placement", "Label", "Group", "Shape", "RecomputesFrozen", "Support", "MapMode"}

#: Commands that only change the view, a panel or a selection. FoamCAD_* commands are FoamCAD's own code, which G1 covers.
VIEW_ONLY = ("Std_View*", "Std_Select*", "Std_DlgPreferences", "Std_DlgCustomize", "Std_DependencyGraph",
             "Std_SelBoundingBox", "Std_DrawStyle*", "Std_PerspectiveCamera", "Std_OrthographicCamera",
             "Std_AlignToSelection", "Std_ToggleTransparency", "Std_AxisCross", "Std_ToggleClipPlane",
             "Std_RandomColor", "Std_UnitsCalculator", "Std_SceneInspector", "Std_DlgParameter", "Std_WhatsThis",
             "Std_Print*", "Std_BoxElementSelection", "Std_BoxSelection", "Std_ToggleVisibility", "Std_ShowSelection", "Std_HideSelection", "Std_ToggleSelectability",
             "Sketcher_ViewSketch", "Sketcher_ViewSection", "Sketcher_Grid", "Sketcher_Snap", "Sketcher_ValidateSketch",
             "Draft_Snap_*", "Draft_ToggleGrid", "Draft_ToggleConstructionMode", "Draft_SelectPlane", "BIM_Views")
BROKER = "Gui/native_tasks.py"  # P7-NAT: the one place raw FoamGui.runCommand may name any command
DECISIONS = {"route", "task", "delegated", "exception"}
WAVES = {"P2", "P3", "P4", "P5", "P6"}
#: Mutating observers whose ApplyingChangeSet guard test is not written yet. May only shrink.
MAX_PENDING_GUARDS = 1


def rel(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def py_files(base):
    out = []
    for dp, dn, fns in os.walk(base):
        dn[:] = [d for d in dn if d != "__pycache__"]
        out.extend(os.path.join(dp, f) for f in fns if f.endswith(".py"))
    return sorted(out)


def parse(path):
    with open(path, encoding="utf-8", errors="replace") as handle:
        try:
            return ast.parse(handle.read(), path)
        except SyntaxError as exc:  # a file that cannot be parsed cannot be audited: fail by name, never skip it
            raise AssertionError("cannot audit %s: %s" % (rel(path), exc)) from exc


def call_name(node):
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else None)


def _worktree_programme_roots():
    """BUG-3010: programme roots (folders holding Plan/) for a git worktree outside the programme folder.

    FOAMCAD_PLAN_DIR names the Plan tree (as in Test/_layout.py); otherwise a worktree's ``.git`` file points at
    ``<main checkout>/.git/worktrees/<name>`` and the main checkout sits in the programme root.
    """
    roots = []
    if os.environ.get("FOAMCAD_PLAN_DIR"):
        roots.append(os.path.join(os.environ["FOAMCAD_PLAN_DIR"], ".."))
    dot_git = os.path.join(ROOT, "..", "..", "..", ".git")
    if os.path.isfile(dot_git):
        with open(dot_git, encoding="utf-8", errors="replace") as handle:
            line = handle.readline().strip()
        if line.startswith("gitdir:"):
            gitdir = os.path.normpath(line[7:].strip())
            if os.path.basename(os.path.dirname(gitdir)) == "worktrees":
                roots.append(os.path.join(gitdir, "..", "..", "..", ".."))
    return roots


def scan_code(base, root=ROOT):
    """[(path, line, key)] for G1: mutating calls and assignments in the .py files under ``base``."""
    hits = []
    for path in py_files(base):
        r = os.path.relpath(path, root).replace(os.sep, "/")
        for node in ast.walk(parse(path)):
            if isinstance(node, ast.Call) and call_name(node) in CALLS:
                hits.append((r, node.lineno, call_name(node)))
            elif isinstance(node, (ast.Assign, ast.AugAssign)):
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                    if isinstance(target, ast.Attribute) and target.attr in ASSIGNS:
                        hits.append((r, node.lineno, "=" + target.attr))
    return hits


def scan_commands(base, root=ROOT):
    """[(path, line, key)] for G2: key is the command constant, or <dynamic>."""
    hits = []
    for path in py_files(base):
        r = os.path.relpath(path, root).replace(os.sep, "/")
        for node in ast.walk(parse(path)):
            if isinstance(node, ast.Call) and ("runCommand" == call_name(node) or isinstance(node.func, ast.BoolOp)
                    and any(getattr(v, "attr", "") == "runCommand" for v in node.func.values)):  # (run or X.runCommand)(..)
                arg = node.args[0] if node.args else None
                key = arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else "<dynamic>"
                hits.append((r, node.lineno, key))
    return hits


def scan_observers(base, root=ROOT):
    hits = []
    for path in py_files(base):
        r = os.path.relpath(path, root).replace(os.sep, "/")
        for node in ast.walk(parse(path)):
            if isinstance(node, ast.Call) and call_name(node) == "addDocumentObserver":
                hits.append((r, node.lineno, "addDocumentObserver"))
    return hits


def is_view_only(command):
    return command.startswith("FoamCAD_") or any(fnmatch.fnmatch(command, p) for p in VIEW_ONLY)


def load_csv(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def load_surface():
    """{(kind, path, key): {"max": int, "id": str, "extra": str}}"""
    out = {}
    for r in load_csv(SURFACE):
        out[(r["kind"], r["path"], r["key"])] = {"max": int(r["max_count"]), "id": r["ledger_id"], "extra": r["extra"]}
    return out


def counts(hits, kind):
    out = {}
    for path, _line, key in hits:
        if kind == "command" and (is_view_only(key) or path == BROKER):
            continue
        out[(kind, path, key)] = out.get((kind, path, key), 0) + 1
    return out


def current_counts(base=GUI, root=ROOT):
    out = counts(scan_code(base, root), "code")
    out.update(counts(scan_commands(base, root), "command"))
    out.update(counts(scan_observers(base, root), "observer"))
    out.update(counts(scan_observers(os.path.join(ROOT, "foamcad"), root), "observer"))
    return out


def check_surface(found, allow, kinds=("code", "command")):
    """Violations: a count above its cap (or an unlisted key), and stale entries. Returns (new, stale)."""
    new = {k: v for k, v in found.items() if k[0] in kinds and v > allow.get(k, {"max": 0})["max"]}
    stale = {k: a["max"] for k, a in allow.items() if k[0] in kinds and found.get(k, 0) < a["max"]}
    return new, stale


def ribbon_buttons():
    spec = importlib.util.spec_from_file_location("_ribbon_spec_for_gate", os.path.join(GUI, "ribbon_spec.py"))  # pure data: no imports
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # test-hygiene-ok: dataclasses needs the real module registered, under a private name
    spec.loader.exec_module(module)

    def walk(buttons):
        for b in buttons:
            yield b
            yield from walk(b.menu)
    return [(t.label, b.action, b.facade) for t in module.RIBBON_SPEC for g in t.groups for b in walk(g.buttons)]


def uncovered_buttons(buttons, ledger):
    patterns = [p for row in ledger for p in row["covers"].split(";") if p]
    missing = []
    for tab, action, facade in buttons:
        if facade or action.startswith("FoamCAD_") or (action.startswith("ui:") and action != "ui:python-console"):
            continue
        if is_view_only(action) or any(fnmatch.fnmatch(action, p) for p in patterns):
            continue
        missing.append("%s: %s" % (tab, action))
    return missing


def write_surface(found, previous):
    rows = []
    for (kind, path, key), n in sorted(found.items()):
        old = previous.get((kind, path, key), {"id": "?", "extra": ""})
        rows.append([kind, path, key, n, old["id"], old["extra"]])
    with open(SURFACE, "w", newline="", encoding="utf-8") as handle:
        w = csv.writer(handle, lineterminator="\n")
        w.writerow(["kind", "path", "key", "max_count", "ledger_id", "extra"])
        w.writerows(rows)
    return rows


class NonFacadePaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ledger = load_csv(LEDGER)
        cls.ids = {r["id"] for r in cls.ledger}
        cls.allow = load_surface()
        cls.found = current_counts()

    def test_g1_code_surface(self):
        new, stale = check_surface(self.found, self.allow, ("code",))
        lines = ["%s:%d %s" % h for h in scan_code(GUI) if ("code", h[0], h[2]) in new]
        self.assertFalse(new, "mutating calls in Gui/ with no code_surface.csv entry (add a ledger row, then run "
                              "--update):\n" + "\n".join(lines))
        self.assertFalse(stale, "stale code_surface.csv entries (run --update): %r" % (stale,))

    def test_g2_command_surface(self):
        new, stale = check_surface(self.found, self.allow, ("command",))
        lines = ["%s:%d runCommand(%s)" % h for h in scan_commands(GUI) if ("command", h[0], h[2]) in new]
        self.assertFalse(new, "raw FoamGui.runCommand of a mutating command outside %s:\n%s" % (BROKER, "\n".join(lines)))
        self.assertFalse(stale, "stale runCommand entries (run --update): %r" % (stale,))

    def test_g1_g2_every_entry_names_a_ledger_row(self):
        bad = {k: a["id"] for k, a in self.allow.items() if a["id"] not in self.ids}
        self.assertFalse(bad, "code_surface.csv entries whose ledger id is missing or '?': %r" % (bad,))

    def test_g3_ribbon_surface(self):
        missing = uncovered_buttons(ribbon_buttons(), self.ledger)
        self.assertFalse(missing, "ribbon buttons with no facade op and no ledger row (add a ledger row whose "
                                  "covers column names them):\n" + "\n".join(missing))

    def test_g4_observers(self):
        obs = {k: a for k, a in self.allow.items() if k[0] == "observer"}
        new = {k: v for k, v in self.found.items() if k[0] == "observer" and v > obs.get(k, {"max": 0})["max"]}
        stale = {k: a["max"] for k, a in obs.items() if self.found.get(k, 0) < a["max"]}
        self.assertFalse(new, "addDocumentObserver call sites with no entry (run --update, then fill extra): %r" % (new,))
        self.assertFalse(stale, "stale observer entries (run --update): %r" % (stale,))
        pending = 0
        for (kind, path, _key), a in sorted(obs.items()):
            extra = dict(p.split("=", 1) for p in a["extra"].split(";") if "=" in p)
            self.assertIn(extra.get("mutates"), ("yes", "no"), "%s: extra needs mutates=yes|no" % path)
            if extra["mutates"] == "yes":
                guard = extra.get("guard", "")
                if guard.startswith("pending:"):
                    pending += 1
                else:
                    self.assertTrue(guard.startswith("Test/") and os.path.isfile(os.path.join(ROOT, guard)),
                                    "%s: a mutating observer needs guard=Test/<existing test> or guard=pending:<lane>" % path)
        self.assertLessEqual(pending, MAX_PENDING_GUARDS, "pending ApplyingChangeSet guard tests may only shrink")

    def test_g5_ledger_integrity(self):
        census = {"NF-%03d" % i for i in range(1, 60)}
        self.assertFalse(census - self.ids, "census ids with no ledger row: %s" % sorted(census - self.ids))
        problems = []
        for r in self.ledger:
            i = r["id"]
            if r["decision"] not in DECISIONS:
                problems.append("%s: decision %r" % (i, r["decision"]))
            if r["decision"] == "delegated" and r["wave"] not in WAVES:
                problems.append("%s: delegated needs a wave in %s" % (i, sorted(WAVES)))
            if not r["reason"].strip() or not r["approved"].strip():
                problems.append("%s: reason and approved are required" % i)
            if r["decision"] == "exception":
                basis = r["cost_basis"]
                if not (basis.startswith("measured:") or basis.startswith("estimated:")):
                    problems.append("%s: an exception needs cost_basis measured:<file> or estimated:<why> (got %r)" % (i, basis))
                if r["cost_ms"] == "" and not basis.startswith("estimated:"):
                    problems.append("%s: a measured exception needs cost_ms" % i)
            if r["cost_basis"].startswith("pending:"):
                problems.append("%s: cost still pending (%s)" % (i, r["cost_basis"]))
            if r["cost_basis"].startswith("measured:"):
                # the programme root holds Plan/; a frozen copy of the tests has none, so also try the build's
                # source tree (<programme>/foamcad-src/build/<name>) when FOAMCAD_BUILD_DIR names it
                roots = [os.path.join(ROOT, "..", "..", "..", "..")]
                if os.environ.get("FOAMCAD_BUILD_DIR"):
                    roots.append(os.path.join(os.environ["FOAMCAD_BUILD_DIR"], "..", "..", ".."))
                roots += _worktree_programme_roots()
                if not any(os.path.isfile(os.path.normpath(os.path.join(base, r["cost_basis"][9:]))) for base in roots):
                    problems.append("%s: cost_basis file missing: %s" % (i, r["cost_basis"][9:]))
            anchor = r["anchor"]
            if anchor.startswith("stock:"):
                continue
            path, _sep, symbol = anchor.partition("::")
            full = os.path.join(ROOT, path)
            if not os.path.isfile(full):
                problems.append("%s: anchor file missing: %s" % (i, path))
            elif symbol:
                with open(full, encoding="utf-8", errors="replace") as handle:
                    if not re.search(r"(?<![\w])%s(?![\w])" % re.escape(symbol), handle.read()):
                        problems.append("%s: anchor symbol %r not found in %s" % (i, symbol, path))
        self.assertFalse(problems, "ledger problems:\n" + "\n".join(problems))

    def test_runtime_check_classifier(self):
        """The recompute classes of Test/nonfacade_runtime_check.py (it runs in the GUI; its logic is pure)."""
        # loaded under another module name: the file runs main() when its name is nonfacade_runtime_check
        spec = importlib.util.spec_from_file_location("_nf_runtime_for_unit", os.path.join(HERE, "nonfacade_runtime_check.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        classify_recompute = module.classify_recompute
        led = {"Gui/commands_rebuild.py"}
        self.assertEqual(classify_recompute([("D:/x/Gui/commands.py", "invoke")], led), "facade")
        self.assertEqual(classify_recompute([("<input>", "<module>")], led), "console")
        self.assertEqual(classify_recompute([("C:\\m\\a.FCMacro", "slow")], led), "macro")
        self.assertEqual(classify_recompute([("D:/x/Gui/native_tasks.py", "_flush")], led), "native_tasks")
        self.assertEqual(classify_recompute([("D:/x/Gui/history_observer.py", "_recompute_after_history")], led), "history")
        self.assertEqual(classify_recompute([("D:/x/Gui/commands_rebuild.py", "release")], led), "ledger:Gui/commands_rebuild.py")
        self.assertEqual(classify_recompute([("D:/x/Gui/other.py", "go")], led), "unclassified")
        self.assertEqual(classify_recompute([("D:/x/Test/nonfacade_runtime_check.py", "main")], led), "fixture")

    def test_runtime_check_never_writes_the_plan017_gate_artifact(self):
        """BUG-3221: every run overwrote Plan/artifacts/multicore-20261106/P7/GATE/runtime_check.json; the output
        goes to FOAMCAD_NF_OUT, else P24_CHECK_EVIDENCE, else a temporary folder."""
        spec = importlib.util.spec_from_file_location("_nf_runtime_for_unit", os.path.join(HERE, "nonfacade_runtime_check.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(module.output_path({"FOAMCAD_NF_OUT": os.path.join(tmp, "a.json")}), os.path.join(tmp, "a.json"))
            self.assertEqual(module.output_path({"P24_CHECK_EVIDENCE": tmp}), os.path.join(tmp, "nonfacade_runtime_check.json"))
            default = module.output_path({})
            self.assertNotIn("multicore-20261106", default)
            self.assertTrue(os.path.normcase(default).startswith(os.path.normcase(tempfile.gettempdir())))

    def test_g6_negative_control(self):
        """The gate itself: a planted doc.recompute() and a planted native ribbon button must both be caught."""
        with tempfile.TemporaryDirectory() as tmp:
            gui = os.path.join(tmp, "Gui")
            os.makedirs(gui)
            with open(os.path.join(gui, "planted.py"), "w", encoding="utf-8") as handle:
                handle.write("def go(doc, FoamGui):\n    doc.recompute()\n    FoamGui.runCommand('Part_Cut')\n")
            found = counts(scan_code(gui, tmp), "code")
            found.update(counts(scan_commands(gui, tmp), "command"))
            new, _stale = check_surface(found, self.allow)
            self.assertIn(("code", "Gui/planted.py", "recompute"), new, "G1 did not catch a planted doc.recompute()")
            self.assertIn(("command", "Gui/planted.py", "Part_Cut"), new, "G2 did not catch a planted runCommand")
        fake = [("Sketch", "Sketcher_PlantedNewTool", ""), ("Advanced", "Mesh_PlantedTool", ""),
                ("Design", "FoamCAD_Planted", "CAD.PLANTED")]
        missing = uncovered_buttons(fake, self.ledger)
        self.assertEqual(sorted(missing), ["Advanced: Mesh_PlantedTool", "Sketch: Sketcher_PlantedNewTool"],
                         "G3 did not catch a planted native ribbon button (or flagged a facade button)")


if __name__ == "__main__":
    if "--scan" in sys.argv:
        for h in scan_code(GUI):
            print("%s:%d %s" % h)
        for h in scan_commands(GUI):
            print("%s:%d runCommand(%s)%s" % (h + ("  [viewonly]" if is_view_only(h[2]) else "",)))
        for h in scan_observers(GUI) + scan_observers(os.path.join(ROOT, "foamcad")):
            print("%s:%d addDocumentObserver" % h[:2])
    elif "--update" in sys.argv:
        rows = write_surface(current_counts(), load_surface() if os.path.isfile(SURFACE) else {})
        print("wrote %d rows to %s; %d need a ledger id" % (len(rows), rel(SURFACE), sum(1 for r in rows if r[4] == "?")))
    else:
        unittest.main()
