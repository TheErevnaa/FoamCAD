# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane E2, BUG-2734 (live): the group field of the Parameters forms.

6-E added an optional ``group`` to PARAM.REGISTER / PARAM.REPLACE (commit d9e1a4c2e0), a Group field on the
Register and Edit Definition forms and a Group column in the Parameters table, and checked it headless only
(p24_w6e_rows_check). This check drives the forms from the GUI with the MCP input tools:

- Register: the form opens from the ribbon, the Advanced rows show a Group field; a typed name and group and Done
  commit one undo step, the GUI sends ``group`` and the table's Group column shows it.
- Edit Definition: the form shows the current group; a new one typed and Done is one undo step and the column
  follows; an emptied field takes the parameter out of its group (one undo step, column empty).

Run: python Distribution/gui_slot.py <token> --runtime <letter> --script Test/p24_e2_param_group_gui_check.py --json ...
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["P24_W1C_IMPORT_ONLY"] = "1"  # test-hygiene-ok: only selects the import-only mode of the W1-C module
import p24_live  # noqa: E402
import p24_w1c_surface_gui_check as W1C  # noqa: E402
from p24_live import Live, on_gui  # noqa: E402
import FoamApp as App  # noqa: E402

RECORDER = W1C.RECORDER
FORM = "FoamCADParamForm"


def Q(v, unit="mm"):
    from foamcad.facade import Quantity
    return Quantity(float(v), unit)


BOX = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Spar", length=Q(10), width=Q(10), height=Q(10)))]


class Run(W1C.Run):
    def fresh_ops(self, tag, steps):
        self.fresh(tag, [])
        self.live.made = dict(self.live.made, document=self.doc)
        for op, params in steps:
            ok, v = self.live.ex(op, **params)
            if not ok:
                raise RuntimeError("fixture %s: %s" % (op, json.dumps(v, default=str)[:300]))
        on_gui(lambda: App.getDocument(self.doc).recompute())

    def use(self, name):
        live = self.live
        live.panel = lambda n=None: Live.panel(live, n or name)

    def release(self):
        self.live.__dict__.pop("panel", None)

    def form_open(self, seconds=8.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.visible():
                return True
            time.sleep(0.3)
        return False

    @staticmethod
    def visible():
        def find():
            from PySide6 import QtWidgets
            for top in _qt_live.top_level_widgets():
                w = top.findChild(QtWidgets.QWidget, FORM)
                if w is not None and w.isVisible():
                    return True
            return False
        return on_gui(find)

    @staticmethod
    def groups():
        """{parameter display name: Group column text} of the Parameters table."""
        def read():
            from PySide6 import QtWidgets
            for top in _qt_live.top_level_widgets():
                dock = top.findChild(QtWidgets.QDockWidget, "FoamCADParameters")
                if dock is None:
                    continue
                table = getattr(dock, "_foamcad_table", None)
                if table is None:
                    return {}
                heads = [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]
                col = heads.index("Group")
                return {table.item(r, 0).text(): (table.item(r, col).text() if table.item(r, col) else "")
                        for r in range(table.rowCount()) if table.item(r, 0) is not None}
            return {}
        return on_gui(read)

    def done(self, label):
        before = self.state()["undo"]
        mark = RECORDER.mark()
        self.use(FORM)
        self.live.commit("Done")
        self.release()
        after = self.wait_undo(before, 20.0)["undo"]
        self.lane.check(after == before + 1, "%s: Done commits exactly one undo step" % label,
                        "undo %d -> %d" % (before, after))
        return RECORDER.commits(mark)

    def wait_group(self, name, want, seconds=8.0):
        end = time.monotonic() + seconds
        shown = None
        while time.monotonic() < end:
            shown = self.groups().get(name)
            if shown == want:
                break
            time.sleep(0.3)
        return shown


def clear_field(live, key):
    """Click field *key* of the form, select its text and delete it (input tools only)."""
    name, f = live.scroll_to(key)
    if f is None:
        return False
    at = live.inside(f, live.geometry(name).get("width") or 270)
    live.ptr(action="click", widget=name, point=at, wait_ms=300)
    live.keys("Ctrl+A", wait_ms=100)
    live.keys("Delete", wait_ms=200)
    for _read in range(6):
        if not (live.field(key) or {}).get("value"):
            return True
        time.sleep(0.25)
    return False


def scenario(live, lane):
    RECORDER.install()
    run = Run(live, lane)
    try:
        run.fresh_ops("PG", BOX)
        # -- Register with a group
        live.open_tool("FoamCAD_ParamRegister")
        lane.check(run.form_open(), "Register: the form opens in the Parameters panel")
        run.use(FORM)
        live.set_field("name", "span", then="Tab")
        live.tick("advanced", True)
        lane.check(live.has_key("group"), "Register: the Advanced rows have a Group field",
                   sorted(live.field_keys()))
        typed = live.set_field("group", "Wing", then="Tab")
        lane.note("Register group typed: %s" % (typed,))
        run.release()
        commits = run.done("Register")
        sent = commits[-1]["params"] if commits else {}
        lane.check(sent.get("group") == "Wing", "Register: the GUI sends group 'Wing' with PARAM.REGISTER",
                   {k: str(v) for k, v in sent.items()})
        shown = run.wait_group("span", "Wing")
        lane.check(shown == "Wing", "Register: the table's Group column shows 'Wing'", run.groups())
        # -- Edit Definition: change the group
        live.esc_to_idle()
        live.open_tool("FoamCAD_ParamReplace")
        lane.check(run.form_open(), "Edit Definition: the form opens (the only parameter)")
        run.use(FORM)
        now = (live.field("group") or {}).get("value")
        lane.check(now == "Wing", "Edit Definition: the Group field shows the current group", now)
        live.set_field("group", "Tail", then="Tab")
        run.release()
        commits = run.done("Edit Definition (new group)")
        sent = commits[-1]["params"] if commits else {}
        lane.check(sent.get("group") == "Tail", "Edit Definition: the GUI sends group 'Tail' with PARAM.REPLACE",
                   {k: str(v) for k, v in sent.items()})
        shown = run.wait_group("span", "Tail")
        lane.check(shown == "Tail", "Edit Definition: the Group column follows to 'Tail'", run.groups())
        # -- Edit Definition: an emptied group takes the parameter out of it
        live.esc_to_idle()
        live.open_tool("FoamCAD_ParamReplace")
        run.form_open()
        run.use(FORM)
        cleared = clear_field(live, "group")
        run.release()
        lane.check(cleared, "Edit Definition: the Group field is emptied from the GUI")
        commits = run.done("Edit Definition (no group)")
        sent = commits[-1]["params"] if commits else {}
        lane.check(sent.get("group") == "", "Edit Definition: an empty field sends group ''",
                   {k: str(v) for k, v in sent.items()})
        shown = run.wait_group("span", "")
        lane.check(shown == "", "Edit Definition: the Group column is empty again", run.groups())
    finally:
        RECORDER.uninstall()
        try:
            run.release()
            run.esc_presses()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        retries = live.__dict__.get("retries", [])
        lane.note("retries: %s" % retries)


p24_live.run(scenario, "p24_e2_param_group_gui_check", timeout=400)
