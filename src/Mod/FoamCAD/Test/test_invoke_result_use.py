# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2D.2 static gate: no GUI code reads a routed command's result at once.

In scheduled mode `commands.invoke` returns a pending `Receipt` for every command that is neither instant
(`Resources/instant-ops.json`) nor pinned (`history.FACADE_LEVEL`, `scheduler.CHANGESET_GAPS`). Code that reads the
result belongs in `then=`, or behind `when_done` / `pending`. `invoke_result_use.scan()` finds every other read in
`Gui/*.py` (see its docstring for the rules); this test fails on any site not listed below with a reason.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import invoke_result_use  # noqa: E402

#: (file, function, command) -> reason. Keep this short: a site belongs here only when reading at once is right.
EXEMPT: dict = {
    # M7 D-B089-1: a recorded macro line runs inside macro.recorder().paused(), where invoke runs the step inline
    # (BUG-1093: a replay needs each step's result at once), so the result is never a Receipt
    ("commands_macro.py", "run_step", "<computed>"): "paused recorder: the step runs inline",
}

#: Sites in other lanes' files, sent to them (Plan/artifacts/plan-021-20261111/2D/SITES-FOR-2A.md). Remove a row
#: when its lane fixes it; the test then fails if the site comes back.
PENDING_OTHER_LANES = {  # 2A converted commands_gp7.py; 2B guarded options_host.run with is_receipt (2026-11-12)
}

#: BUG-2421 step 4: GUI code that reads a result at once and is right only because its command is measured instant
#: (`Resources/instant-ops.json`). (file, function, command as the scan names it) -> the op. When an op is
#: re-measured as routed, `test_instant_readers_are_instant` names the caller to convert.
INSTANT_READERS = {
    ("sketch_tools.py", "corner_trim", "CAD.SKETCH.CORNER_TRIM"): "CAD.SKETCH.CORNER_TRIM",
    ("panel_param.py", "study_contract", "PARAM.STUDY_CONTRACT"): "PARAM.STUDY_CONTRACT",
    ("commands_assembly_mates.py", "run", "CAD.ASSEMBLY.BOM"): "CAD.ASSEMBLY.BOM",
    ("commands_assembly_review.py", "run", "CAD.ASSEMBLY.MASS"): "CAD.ASSEMBLY.MASS",
}


class InvokeResultUse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.wrappers = invoke_result_use.scan()

    def test_no_unconverted_reader(self):
        allowed = set(EXEMPT) | set(PENDING_OTHER_LANES) | set(INSTANT_READERS)
        bad = ["%(file)s:%(line)d %(function)s %(command)s [%(use)s]" % r for r in self.rows
               if (r["file"], r["function"], r["command"]) not in allowed and not r["instant"]]
        self.assertEqual(bad, [], "GUI code reads a routed command's result at once; move the read into "
                                  "then= or behind when_done/pending:\n" + "\n".join(bad))

    def test_lists_stay_current(self):
        found = {(r["file"], r["function"], r["command"]) for r in self.rows}
        stale = sorted(set(EXEMPT) - found) + sorted(set(PENDING_OTHER_LANES) - found) \
            + sorted(set(INSTANT_READERS) - found)
        self.assertEqual(stale, [], "listed sites that no longer exist; remove them")

    def test_instant_readers_are_instant(self):
        instant = invoke_result_use.instant_ops()
        routed = ["%s:%s reads %s at once, which is no longer instant in instant-ops.json: settle it with then= / "
                  "when_done" % (f, fn, op) for (f, fn, _c), op in INSTANT_READERS.items() if op not in instant]
        self.assertEqual(routed, [])

    def test_every_gui_instant_reader_is_listed(self):
        # Product code that relies on instant-ops.json does so on purpose, in INSTANT_READERS (Test/ need not).
        unlisted = ["%(file)s:%(line)d %(function)s %(command)s" % r for r in self.rows
                    if r["instant"] and (invoke_result_use.GUI / r["file"]).exists()
                    and (r["file"], r["function"], r["command"]) not in INSTANT_READERS]
        self.assertEqual(unlisted, [])

    def test_scans_gui_checks_and_evidence(self):
        names = {p.name for p in invoke_result_use.default_paths()}
        self.assertIn("commands.py", names)
        self.assertIn("regions_gui_family_evidence.py", names)
        self.assertIn("sched_ui_gui_check.py", names)

    def test_finds_each_blind_spot(self):
        # BUG-2421: one planted case per blind spot the RCPT audit lists; each must be flagged, the safe twin not.
        import tempfile
        op = sorted(invoke_result_use.instant_ops())[0]
        source = (
            "from functools import partial\n"
            "from .commands import invoke, pending, when_done\n"
            "def helper(x):\n"
            "    return invoke('DIRECT.PULL.PLANAR', **x)\n"
            "def card(on_apply):\n"                                   # 1 callable parameter
            "    result = on_apply({})\n"
            "    return result.artifacts\n"
            "def show_card():\n"
            "    card(lambda params: helper(params))\n"
            "def partial_card(run_it):\n"
            "    return run_it().created\n"
            "def show_partial():\n"
            "    partial_card(partial(invoke, 'CAD.ASSEMBLY.REPLACE'))\n"
            "def none_as_success(x):\n"                               # 2 is not None as success
            "    return helper(x) is not None\n"
            "def then_and_read(x):\n"                                 # 3 then= and the value read
            "    return invoke('DIRECT.PULL.PLANAR', then=print, **x).created\n"
            "def curried(run, x):\n"                                  # 4 curried
            "    result = run(invoke)(x)\n"
            "    return result.succeeded\n"
            "def instant_read(x):\n"                                  # 6 instant-ops.json dependence
            "    return invoke(%r, **x).succeeded\n"
            "def guarded(callback):\n"                                # options_host.run's is_receipt guard
            "    result = callback({})\n"
            "    if is_receipt(result):\n"
            "        return result\n"
            "    return result.message\n"
            "def show_guarded():\n"
            "    guarded(helper)\n"
            "def safe(x):\n"
            "    result = helper(x)\n"
            "    if result is not None:\n"
            "        when_done(result, print)\n"
            "    if result is None:\n"
            "        return None\n"
            "    invoke('DIRECT.PULL.PLANAR', then=print, **x)\n"
            "    card(lambda params: invoke('CAD.ASSEMBLY.REPLACE', mode=PREVIEW, **params))\n"
            "    return pending(result) and result.done\n" % op
        )
        check = (                                                     # 5 a check script, with settling helpers
            "from job_wait import resolve as _settled\n"
            "from Gui import commands\n"
            "def main():\n"
            "    good = _settled(commands.invoke('SEM.SURFACE.CREATE', name='a')).created\n"
            "    bad = commands.invoke('SEM.SURFACE.CREATE', name='b')\n"
            "    return good, bad.created\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path, check_path = Path(folder) / "planted.py", Path(folder) / "planted_gui_check.py"
            path.write_text(source, encoding="utf-8")
            check_path.write_text(check, encoding="utf-8")
            rows, _wrappers = invoke_result_use.scan([path, check_path])
        got = sorted((r["file"], r["function"], r["call"], r["command"], r["instant"]) for r in rows)
        self.assertEqual(got, sorted([
            ("planted.py", "card", "on_apply", "<computed>", False),
            ("planted.py", "partial_card", "run_it", "<computed>", False),
            ("planted.py", "none_as_success", "helper", "<computed>", False),
            ("planted.py", "then_and_read", "invoke", "DIRECT.PULL.PLANAR", False),
            ("planted.py", "curried", "<curried>", "<curried>", False),
            ("planted.py", "instant_read", "invoke", op, True),
            ("planted_gui_check.py", "main", "invoke", "SEM.SURFACE.CREATE", False),
        ]))

    def test_every_exemption_has_a_reason(self):
        for key, reason in EXEMPT.items():
            self.assertTrue(str(reason).strip(), key)

    def test_finds_a_planted_reader(self):
        # The gate must see the shapes it exists for (a read, a wrapper, a guard), or it proves nothing.
        import tempfile
        source = (
            "from .commands import invoke, pending, when_done\n"
            "def helper(x):\n"
            "    return invoke('DIRECT.PULL.PLANAR', **x)\n"
            "def bad(x):\n"
            "    result = invoke('DIRECT.PULL.PLANAR', **x)\n"
            "    return result.created\n"
            "def bad_wrapper(x):\n"
            "    return helper(x).succeeded\n"
            "def good(x):\n"
            "    invoke('DIRECT.PULL.PLANAR', then=print, **x)\n"
            "    when_done(invoke('DIRECT.PULL.PLANAR', **x), print)\n"
            "    result = helper(x)\n"
            "    if pending(result):\n"
            "        return result\n"
            "    return result.succeeded\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "planted.py"
            path.write_text(source, encoding="utf-8")
            rows, wrappers = invoke_result_use.scan([path])
        self.assertEqual(sorted((r["function"], r["call"]) for r in rows),
                         [("bad", "invoke"), ("bad_wrapper", "helper")])
        # `good` hands a pending Receipt on (`return result` under the guard), so its callers are checked too.
        self.assertEqual(wrappers, {"planted": ["good", "helper"]})


if __name__ == "__main__":
    unittest.main()
