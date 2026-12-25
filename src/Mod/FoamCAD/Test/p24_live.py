# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E: shared harness of the ``*_p24_gui_check.py`` live checks (not a check itself).

A check runs inside a FoamCAD window through ``Distribution/gui_evidence.py`` (module name = file name, never
``__main__``) and calls ``run(scenario, name)`` at the bottom. ``run`` starts a private stdio MCP server with the
input opt-in (FOAMCAD_MCP_INPUT=1, both sides), creates a throwaway live document in this window, attaches the server
and calls ``scenario(live, lane)`` on a worker thread while the GUI thread keeps serving events.

The GUI is driven only through the MCP input tools (``input_pointer``, ``input_keys``, ``input_probe``,
``ui_state``) and fixtures are built through ``session_execute`` (the facade over MCP), as PLAN-024's protocol asks.
``on_gui`` is for reading model state the input tools do not report (geometry, view camera); it never drives a tool.
Lessons followed (PLAN-023A A/proof/TOOLS.md): menus are opened with a short wait and picked in the next call; an
open menu blocks ``on_gui``; subprocesses start with CREATE_NO_WINDOW; Esc closes one form layer per press.

Results: ``[PASS]``/``[FAIL]`` lines and a ``SUMMARY`` line in the session record; when P24_CHECK_EVIDENCE is set,
``<name>-results.json``, the MCP transcript and screenshots go to ``$P24_CHECK_EVIDENCE/<name>/``.
"""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import FoamApp as App

TEST = Path(__file__).resolve().parent
MODULE = TEST.parent
sys.path.insert(0, str(TEST))
from _interpreter import python_interpreter  # noqa: E402

ENV = "FOAMCAD_MCP_INPUT"
DOCK_NAME = "FoamCADOptions"
jobs = queue.Queue()


def on_gui(callback, timeout=60):
    """Run *callback* on the GUI thread and return its value (re-raises its exception)."""
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=timeout)
    if not ok:
        raise value
    return value


def foamcad_bin():
    home = Path(App.getHomePath())
    for candidate in (home / "bin", home):
        if any(candidate.glob("FoamApp.pyd")) or any(candidate.glob("FoamApp.so")):
            return str(candidate.resolve())
    return str(home / "bin")


class Client:
    """The MCP server over stdio, with the input opt-in and without a console window."""

    def __init__(self, folder, tag="c"):
        boot = (f"import sys; sys.path.insert(0,{foamcad_bin()!r}); import runpy,FoamApp; "
                f"sys.path.insert(0,{str(MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        env = dict(os.environ)
        env[ENV] = "1"
        self.folder, self.tag = Path(folder), tag
        self.log = (self.folder / f"server-{tag}.log").open("w", encoding="utf-8")
        self.process = subprocess.Popen([python_interpreter(), "-c", boot, "--checkpoints",
                                         str(self.folder / f"ckpt-{tag}")], env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.replies = queue.Queue()
        threading.Thread(target=lambda: [self.replies.put(line) for line in self.process.stdout], daemon=True).start()
        self.transcript = []
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "p24-w0-e", "version": "1"}})

    def rpc(self, method, params):
        request = {"jsonrpc": "2.0", "id": len(self.transcript) + 1, "method": method, "params": params}
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        reply = json.loads(self.replies.get(timeout=300))
        self.transcript.append({"request": request, "response": reply})
        return reply

    def tool(self, name, /, **arguments):
        reply = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if "error" in reply:
            return reply["error"], True
        return reply["result"]["structuredContent"], reply["result"].get("isError", False)

    def close(self):
        try:
            self.process.stdin.close()
            self.process.wait(timeout=60)
        except Exception:  # noqa: BLE001
            self.process.terminate()
        self.log.close()
        (self.folder / f"transcript-{self.tag}.json").write_text(bounded_json(self.transcript, 4_000_000),
                                                                 encoding="utf-8")


def bounded_json(entries, limit):
    """BUG-3027: *entries* as JSON of at most *limit* characters, always valid; whole entries are dropped from the
    middle (a marker says how many), so the start and the tail of a long session both stay."""
    text = json.dumps(entries, indent=1, default=str)
    if len(text) <= limit:
        return text
    # sizes inside the list (one more indent per line), then fill from both ends; the loop below finishes the fit
    sizes = [len(s) + s.count("\n") + 4 for s in (json.dumps(e, indent=1, default=str) for e in entries)]
    head = tail = 0
    budget = limit - 200
    while head + tail < len(entries):
        size = sizes[head] if head <= tail else sizes[len(entries) - 1 - tail]
        if size > budget:
            break
        budget -= size
        if head <= tail:
            head += 1
        else:
            tail += 1
    text = json.dumps(entries[:head] + [{"elided": len(entries) - head - tail}] + entries[len(entries) - tail:],
                      indent=1, default=str)
    while len(text) > limit and (head or tail):
        if head >= tail:
            head -= 1
        else:
            tail -= 1
        kept = entries[:head] + [{"elided": len(entries) - head - tail}] + entries[len(entries) - tail:]
        text = json.dumps(kept, indent=1, default=str)
    return text


class Lane:
    def __init__(self, name):
        self.name, self.records, self.failed = name, [], []

    def check(self, ok, label, detail=""):
        ok = bool(ok)
        text = label + ((" -- " + str(detail)[:300]) if detail not in ("", None) else "")
        print(("[PASS] " if ok else "[FAIL] ") + text, flush=True)
        self.records.append({"check": label, "pass": ok, "detail": str(detail)[:1000]})
        if not ok:
            self.failed.append(label)
        return ok

    def note(self, text):
        print("[INFO] " + str(text)[:600], flush=True)

    def finish(self, folder):
        print("SUMMARY %s: %d passed, %d failed" % (self.name, len(self.records) - len(self.failed),
                                                     len(self.failed)), flush=True)
        for label in self.failed:
            print("  - " + label, flush=True)
        (Path(folder) / ("%s-results.json" % self.name)).write_text(json.dumps(
            {"passed": len(self.records) - len(self.failed), "failed": len(self.failed), "checks": self.records},
            indent=1), encoding="utf-8")


def _ribbon_index(every=False):
    """action -> (tab, parent button or None, label) of its first place; with *every*, the list of all its places
    (one action can be on several tabs, BUG-3202)."""
    from Gui import ribbon_spec

    index = {}
    for tab in ribbon_spec.RIBBON_SPEC:
        for group in tab.groups:
            for button in group.buttons:
                index.setdefault(button.action, []).append((tab.label, None, button.label))
                for entry in button.menu:
                    index.setdefault(entry.action, []).append((tab.label, button.action, entry.label))
    return index if every else {action: places[0] for action, places in index.items()}


class Live:
    """The MCP-input driver of one attached live document."""

    def __init__(self, client, made, folder):
        self.c, self.made, self.folder = client, made, Path(folder)
        self.ribbon = _ribbon_index()
        self.ribbon_all = _ribbon_index(every=True)
        from foamcad.agent.codec import encode
        from foamcad.facade import Quantity
        self._encode, self.Q = encode, Quantity

    # ---- facade over MCP (fixtures and MCP-route comparisons)
    def mm(self, v):
        return self.Q(float(v), "mm")

    def deg(self, v):
        return self.Q(float(v), "deg")

    def revision(self):
        return self.c.tool("session_status")[0]["revision"]

    def ex(self, op, **params):
        """session_execute: (succeeded, reply)."""
        v, err = self.c.tool("session_execute", operation_id=op, expected_revision=self.revision(),
                             params=self._encode(params))
        ok = not err and isinstance(v, dict) and v.get("status", "COMMITTED") in ("COMMITTED", "committed") \
            and v.get("succeeded", True) is not False
        return ok, v

    # ---- input tools
    def ui(self, **kw):
        v, err = self.c.tool("ui_state", **kw)
        if err and "panel" not in kw:
            kw["panel"] = "FoamCADRibbonTabs"  # A-L2a-001: the default panel path can fail with a list view open
            v, err = self.c.tool("ui_state", **kw)
        return v if not err else {"error": v}

    def shot(self, name):
        return self.ui(screenshot=str(self.folder / (name + ".png")))

    def ptr(self, **kw):
        return self.again(lambda: self.c.tool("input_pointer", **kw))

    def keys(self, *k, **kw):
        return self.again(lambda: self.c.tool("input_keys", keys=list(k), **kw))

    def typ(self, text, **kw):
        assert "\n" not in text, "never a newline in input_keys text= (BUG-2917)"
        return self.again(lambda: self.c.tool("input_keys", text=text, **kw))

    #: BUG-3072: how often an input call whose events were not delivered is made.
    TRIES = 4

    @staticmethod
    def undelivered(reply, err):
        """The input tools' retryable refusal: another window kept or took the activation (``window_not_active``),
        or lifted a button's press (``press_lifted``), so the input did not happen."""
        return bool(err) and isinstance(reply, dict) and reply.get("retryable") is True

    def again(self, call):
        """(reply, err) of *call*, made again (up to `TRIES` times) while its reply says the input was not
        delivered. Every retry is listed in ``self.retries``, so a run under load shows what it took."""
        retries = self.__dict__.setdefault("retries", [])
        for attempt in range(self.TRIES):
            out, err = call()
            if not self.undelivered(out, err):
                return out, err
            retries.append(str((out.get("details") or {}).get("reason") or out.get("message"))[:120])
            time.sleep(0.3 * (attempt + 1))
        return out, err

    def tab(self, label):
        # wait_ms is an upper bound (the reply returns once the click's events were handled): a click that first had
        # to activate the window again was cut at 500 ms and the tool button was still hidden (W1-B3, lifeB-3)
        return self.ptr(action="click", widget="FoamCADRibbonTabs", item=label, wait_ms=5000)

    def _tab_shows(self, label, widget, clicks=2):
        """Click tab *label* (up to *clicks* times) until *widget* is visible; False when it never is."""
        for _click in range(clicks):
            self.tab(label)
            _probe, err = self.c.tool("input_probe", widget=widget)
            if not err:
                return True
        return False

    def open_tool(self, action, wait_ms=1500):
        """Click the ribbon control of *action* (switching to its tab; a menu entry through its parent)."""
        first = self.ribbon[action]
        tab, parent, label = first
        # BUG-3202: a copy in a group the layout hides (Make Drawing on the Measure tab while the Drawing tab shows)
        # is passed over for the action's next place. BUG-3201: a tab click a workbench switch undid (a drawing page
        # just opened) is made once more before that.
        for place in [first] + [p for p in self.ribbon_all.get(action, ()) if p != first]:
            if self._tab_shows(place[0], "FoamCADRibbon_" + (place[1] or action).replace(":", "_")):
                tab, parent, label = place
                break
        else:
            self.tab(tab)
        if parent is None:  # BUG-3187: the ribbon names a "ui:..." button with ':' replaced by '_'
            return self.ptr(action="click", widget="FoamCADRibbon_" + action.replace(":", "_"), wait_ms=wait_ms)
        parent_name = "FoamCADRibbon_" + parent.replace(":", "_")
        for _attempt in range(6):
            probe = self.c.tool("input_probe", widget=parent_name)[0]
            geo = (probe.get("widget") or {}).get("geometry") or {}
            w, h = geo.get("width", 60), geo.get("height", 60)
            self.ptr(action="click", widget=parent_name, point=[w - 8, h // 2], wait_ms=300)
            menus = self.c.tool("ui_state", panel="FoamCADRibbonTabs")[0].get("menus")
            if not menus:
                continue
            v, err = self.ptr(action="click", item=label, wait_ms=wait_ms)
            if not err and isinstance(v, dict) and v.get("modal"):
                return v, err  # BUG-3142: the entry opened a modal dialog, which holds its click until it closes
            if not (err and v.get("code") == "MISSING_REFERENCE") and v.get("triggered") is not False:
                return v, err
        return {"error": "menu entry %s not reached" % label}, True

    def tree_select(self, *names):
        """Select objects by clicking their rows in the Structure dock (Ctrl for the second and later)."""
        out = []
        for i, name in enumerate(names):
            kw = {"modifiers": ["ctrl"]} if i else {}
            out.append(self.ptr(action="click", widget="FoamCADStructure", item=name, wait_ms=400, **kw))
        return out

    def panel(self, name=None):
        st = self.ui(**({"panel": name} if name else {}))
        return st.get("panel") or {}

    def field_keys(self, panel=None):
        """Facade keys (``field``) plus objectNames and labels of every field of the open panel."""
        p = panel if panel is not None else self.panel()
        keys = set()
        for f in p.get("fields") or []:
            for k in (f.get("field"), f.get("objectName"), f.get("label")):
                if k:
                    keys.add(str(k))
        return keys

    def has_key(self, key, panel=None):
        """Is facade key *key* a control of the panel: field name, objectName suffix, or label (spaces/case folded);
        a vector key may be split in _x/_y/_z fields."""
        p = panel if panel is not None else self.panel()
        want = key.lower().replace("_", "")
        for f in p.get("fields") or []:
            name = str(f.get("field") or "")
            if name == key or name in (key + "_x", key + "_y", key + "_z"):
                return True
            obj = str(f.get("objectName") or "")
            if obj.lower().endswith("_" + key.lower()) or obj == key:
                return True
            label = str(f.get("label") or "").lower().replace(" ", "").replace("_", "").rstrip(":")
            if label == want:
                return True
        return False

    # ---- fixture set-up on the GUI thread (not the tool under test)
    def doc(self):
        return App.getDocument(self.made["document"])

    def gui(self, fn):
        """Run fn(doc) on the GUI thread (fixture building, selection of sub-elements, reading geometry)."""
        return on_gui(lambda: fn(self.doc()))

    def feature(self, name, make_shape):
        """A Part::Feature *name* whose shape is make_shape(Part, Vector), built on the GUI thread."""
        def build(doc):
            import Part
            obj = doc.addObject("Part::Feature", name)
            obj.Shape = make_shape(Part, App.Vector)
            doc.recompute()
            return obj.Name
        return self.gui(build)

    def select(self, *subs, clear=True):
        """Set the selection to 'Obj' / 'Obj.Sub' entries (fixture set-up; whole objects could be tree-clicked)."""
        def sel(doc):
            import FoamGui
            if clear:
                FoamGui.Selection.clearSelection()
            for s in subs:
                obj, _, sub = s.partition(".")
                FoamGui.Selection.addSelection(doc.Name, obj, sub)
            return [x.ObjectName for x in FoamGui.Selection.getSelectionEx(doc.Name)]
        return self.gui(sel)

    def field(self, key, panel=None):
        p = panel if panel is not None else self.panel()
        return next((f for f in p.get("fields") or [] if f.get("field") == key), None)

    #: Footer controls of the options dock; a field scrolled under them is hidden and a click there hits them.
    FOOTER = ("Keep tool open", "Done", "Cancel")
    #: Classes of a focused editor: typing goes only to one of these (BUG-3072).
    EDITORS = ("QLineEdit", "QSpinBox", "QDoubleSpinBox", "ExpressionSpinBox", "QuantitySpinBox", "QAbstractSpinBox",
               "QTextEdit", "QPlainTextEdit", "QComboBox", "NumberSpinBox")

    @staticmethod
    def band(panel, height):
        """(top, bottom) of the panel's visible field area: below the "Dimension to drag" box, above the footer."""
        top, bottom = 0, height
        for f in panel.get("fields") or []:
            rect, label = f.get("rect"), str(f.get("label") or f.get("text") or f.get("objectName") or "")
            if not rect or f.get("visible") is False:
                continue
            if label in Live.FOOTER:
                bottom = min(bottom, rect[1])
            elif label == "Dimension to drag":
                top = max(top, rect[1] + rect[3])
        return top, bottom

    @staticmethod
    def group_toggle(panel, key):
        """The label of the collapsed group holding field *key*: the next shown button after it in the panel."""
        fields = panel.get("fields") or []
        index = next((i for i, f in enumerate(fields) if f.get("field") == key), None)
        if index is None:
            return None
        for f in fields[index + 1:]:
            if (f.get("visible") is not False and not f.get("field") and f.get("text")
                    and str(f.get("text")) not in Live.FOOTER):
                return str(f["text"])
        return None

    def geometry(self, widget):
        return (self.c.tool("input_probe", widget=widget)[0].get("widget") or {}).get("geometry") or {}

    def scroll_to(self, key, group=None):
        """(dock name, field) with field *key* of the open panel inside the visible field area: its collapsed group
        opened (a click on the group's toggle), then scrolled with the wheel over the scroll bar, never over a spin
        box, whose value the wheel would change. (None, None) when there is no such field."""
        p = self.panel()
        f = self.field(key, p)
        if f is None:
            return None, None
        name = p.get("objectName") or DOCK_NAME
        if f.get("visible") is False:
            toggle = group or self.group_toggle(p, key)
            if toggle:
                self.ptr(action="click", widget=name, item=toggle, wait_ms=500)
                p = self.panel()
                f = self.field(key, p) or f
        geo = self.geometry(name)
        height = geo.get("height") or 10 ** 6
        for _ in range(12):
            top, bottom = self.band(p, height)
            x, y, w, h = f["rect"]
            if top <= y and y + h <= bottom:
                break
            self.ptr(action="scroll", widget=name, point=[max(geo.get("width", 200) - 6, 10), (top + bottom) // 2],
                     delta=-3 if y + h > bottom else 3, wait_ms=200)
            p, f = self.at_rest(key, f)
        return name, f

    def at_rest(self, key, f):
        """(panel, field *key*) once two readings show the field in the same place: a wheel turn may still be on its
        way when the call returns, and a click at the old place hits the field that came there."""
        rect = None
        for _read in range(10):
            p = self.panel()
            f = self.field(key, p) or f
            if f["rect"] == rect:
                break
            rect = f["rect"]
            time.sleep(0.15)
        return p, f

    @staticmethod
    def inside(f, width, dx=30):
        """A point on field *f* inside the dock's visible width (a panel scrolled sideways puts x below 0)."""
        x, y, w, h = f["rect"]
        left, right = max(x, 2), min(x + w, width - 14)
        return [max(left, min(x + dx, right - 4)), y + h // 2]

    @staticmethod
    def shows(value, text):
        """Does an editor showing *value* hold the typed *text*? Spaces and case aside (a quantity box shows
        "205 mm" as "205mm"); the same number counts when only one side names a unit or suffix."""
        import re

        a, b = ("".join(str(v or "").split()).lower() for v in (value, text))
        if a == b:
            return True
        number = re.compile(r"^([-+]?(?:\d+[.,]?\d*|[.,]\d+)(?:e[-+]?\d+)?)(.*)$")
        ma, mb = number.match(a), number.match(b)
        if not (ma and mb):
            return False
        x, y = float(ma.group(1).replace(",", ".")), float(mb.group(1).replace(",", "."))
        units = (ma.group(2), mb.group(2))
        return abs(x - y) <= 1e-9 * max(1.0, abs(y)) and (not all(units) or units[0] == units[1])

    def set_field(self, key, text, then="Tab", group=None, verify=True):
        """Click the panel field *key*, select its text, type *text* and press *then* (input tools only).

        BUG-3072: the field is first brought into the visible field area (its collapsed group opened, scrolled
        clear of the footer), and nothing is typed unless the click focused an editor -- a stray digit in the 3D
        view opens the in-canvas value box, Space hides, Ctrl+A selects all. Before *then* the editor is read
        back: input lost under load (a call refused for the activation, a key that did not arrive) is typed
        again, up to three times. A field that took no focus or never showed the text is listed in
        ``self.missed`` and the call returns an error; it is never silently lost. ``verify=False`` for text the
        field is expected to refuse: it is typed again while the field shows what it showed before (BUG-3227)."""
        missed = self.__dict__.setdefault("missed", [])
        shown = None
        for _typing in range(3):
            for _attempt in range(3):
                name, f = self.scroll_to(key, group)
                if f is None:
                    return {"error": "no field %s" % key}, True
                at = self.inside(f, self.geometry(name).get("width") or 270)
                out, _err = self.ptr(action="click", widget=name, point=at, wait_ms=300)
                focus = str(((out or {}).get("focus") or {}).get("class") or "")
                # the click must focus this field's editor, not one beside it: Ctrl+A in a choice box beside it
                # reaches the window as Select All (live I3 camera g1), and a value it already shows reads back
                if any(focus.endswith(e) for e in self.EDITORS):
                    now = self.panel()
                    if (self.field(key, now) or {}).get("focused") is not False:
                        break
                    holder = next((g.get("field") or g.get("label") for g in now.get("fields") or []
                                   if g.get("focused")), None)
                    self.__dict__.setdefault("retries", []).append(
                        "click at %s for field %s (rect %s) focused %s (%s)" % (at, key, f.get("rect"), holder, focus))
                self.nudge(name, f)  # the click hit something over the field (a header, the footer, another box)
                self.at_rest(key, f)
            else:
                missed.append(key)
                return {"error": "field %s took no focus (%r); nothing typed" % (key, focus)}, True
            out, _err = self.keys("Ctrl+A", wait_ms=100)
            focus = str(((out or {}).get("focus") or {}).get("class") or "")
            if isinstance(out, dict) and "focus" in out and not any(focus.endswith(e) for e in self.EDITORS):
                # BUG-3147: the focus left the editor between the click and the text (another window took the
                # activation): typed now, a space would hide the selection and a digit open the canvas box
                shown = "(focus on %s after Ctrl+A)" % (focus or "nothing")
                self.__dict__.setdefault("retries", []).append("field %s lost the focus to %r after Ctrl+A"
                                                               % (key, focus))
                continue
            before = (self.field(key) or {}).get("value")
            self.typ(str(text), wait_ms=200)
            if not verify:
                # BUG-3227: text the field may refuse is not read back, but keys that never arrived (the box still
                # shows what it showed) are typed again; a field that drops them every time gets *then* anyway
                for _read in range(6):
                    shown = (self.field(key) or {}).get("value")
                    if shown != before or self.shows(shown, text):
                        break
                    time.sleep(0.25)
                if shown != before or self.shows(shown, text) or _typing == 2:
                    break
                self.__dict__.setdefault("retries", []).append(
                    "field %s still showed %r after typing %r (keys lost?)" % (key, shown, text))
                continue
            for _read in range(6):  # a call answers after wait_ms; its keys may still be on their way
                shown = (self.field(key) or {}).get("value")
                if self.shows(shown, text):
                    break
                time.sleep(0.25)
            if self.shows(shown, text):
                break
            self.__dict__.setdefault("retries", []).append("field %s showed %r for %r" % (key, shown, text))
        else:
            missed.append(key)
            return {"error": "field %s shows %r, not the typed %r" % (key, shown, text)}, True
        return self.keys(then, wait_ms=800) if then else ({}, False)

    def nudge(self, name, f):
        """Scroll field *f* of dock *name* towards the middle of the dock (wheel over the scroll bar)."""
        geo = self.geometry(name)
        width, height = geo.get("width", 200), geo.get("height") or 400
        self.ptr(action="scroll", widget=name, point=[max(width - 6, 10), height // 2],
                 delta=3 if f["rect"][1] < height // 2 else -3, wait_ms=200)

    def tick(self, key, on=True, group=None):
        """Set the check box *key* to *on* with a click on its box; a click that did not reach it (something over
        the field) scrolls the field towards the middle and tries again. Returns whether the box is now *on*."""
        for _attempt in range(3):
            name, f = self.scroll_to(key, group)
            if f is None:
                return False
            if bool(f.get("value")) == on:
                return True
            self.ptr(action="click", widget=name, point=self.inside(f, self.geometry(name).get("width") or 270, dx=8),
                     wait_ms=500)
            f = self.field(key) or f
            if bool(f.get("value")) == on:
                return True
            self.nudge(name, f)
        return False

    def commit(self, button="Done", wait_ms=1500):
        """Click a button of the open options panel by its text (Done is the options dock's commit). A click the
        input tools report as not delivered (BUG-2750/3095: a press another window lifted) is made again."""
        name = self.panel().get("objectName") or DOCK_NAME
        return self.ptr(action="click", widget=name, item=button, wait_ms=wait_ms)

    def wait_closed(self, seconds=30.0):
        """Wait (bounded) until no options panel is open: a commit can still be running when the click's reply
        comes back (BUG-2750 AU5: Done read as "stored nothing" while its commit held the document). Returns the
        tool id still open, or None."""
        end = time.monotonic() + seconds
        while True:
            tool = self.active().get("options_tool")
            if not tool or time.monotonic() > end:
                return tool
            time.sleep(0.3)

    def keep_open(self, panel=None):
        """The open panel's "Keep tool open" box (True/False), or None when the panel has none."""
        p = panel if panel is not None else self.panel()
        f = next((f for f in p.get("fields") or [] if f.get("label") == "Keep tool open"), None)
        return None if f is None else bool(f.get("value"))

    def done(self, undo0, seconds=30.0):
        """Click Done and follow D9 (owner, 2026-11-19): Done commits one undo step; with "Keep tool open" ticked
        (every tool's default, C14) the tool stays open and armed, else it closes. Then Esc to idle, which must add
        no step. Returns {keep, tool, undo, esc, undo_esc}: the box before Done, the tool open once the commit
        landed, the undo count then, the Esc presses used and the undo count after them."""
        keep = self.keep_open()
        self.commit("Done", wait_ms=3000)
        end = time.monotonic() + seconds
        while (self.undo() or 0) < (undo0 or 0) + 1 and time.monotonic() < end:
            time.sleep(0.3)  # a commit can still be running when the click's reply comes back (BUG-2750 AU5)
        tool = self.active().get("options_tool") if keep else self.wait_closed(seconds)
        undo = self.undo() or 0
        esc = self.esc_to_idle()
        return {"keep": keep, "tool": tool, "undo": undo, "esc": esc, "undo_esc": self.undo() or 0}

    def menu_entries(self):
        return [e for m in self.ui().get("menus") or [] for e in (m.get("entries") or m.get("actions") or [])]

    @staticmethod
    def entry(entries, label):
        return next((e for e in entries if str(e.get("text", "")).replace("&", "").lower() == label.lower()), None)

    def open_menu(self, widget, point=None, want=None, tries=8, budget_s=60.0):
        """Click control *widget* (at *point*, by default its drop-down arrow) until its menu is open, with the
        entry *want* when given; returns (entries, last click reply).

        BUG-3071/3097: Windows closes an application's open menus when another application comes to the front
        (other sessions starting on the machine; the reply's ``menus_closed_by_activation`` names them). A menu
        that is not there is opened again, never read as empty. P24 1-I r4: past *tries*, a menu the replies say
        another application keeps closing is still opened again until *budget_s* has passed (verify-ecb46e4c85
        dropdown-3, isolate round 1: eight clicks in ~10 s each opened the menu and each was closed by another
        session's window coming to the front; the check gave up and counted the round as a product miss)."""
        out = None
        start = time.monotonic()
        attempt = 0
        while True:
            if point is None:
                geo = self.geometry(widget)
                at = [geo.get("width", 60) - 8, geo.get("height", 60) // 2]
            else:
                at = point
            out = self.ptr(action="click", widget=widget, point=at, wait_ms=600)
            entries = self.menu_entries()
            if entries and (want is None or self.entry(entries, want) is not None):
                return entries, out
            reply = out[0] if isinstance(out, tuple) and isinstance(out[0], dict) else {}
            lost = reply.get("menus_closed_by_activation")
            self.__dict__.setdefault("retries", []).append("menu of %s not open (closed by activation: %s)" % (
                widget, lost))
            if entries:
                self.keys("Escape", wait_ms=300)
            attempt += 1
            if attempt >= tries and not (lost and time.monotonic() - start < budget_s):
                break
            # another session starting brings its windows to the front for seconds (live I3 dropdown j2: three
            # closes in a row); wait a little longer each time
            time.sleep(min(0.4 * attempt, 2.0))
        return self.menu_entries(), out

    def pick(self, widget, label, point=None, wait_ms=1200):
        """Open the menu of *widget* and click its entry *label*; a menu closed before the click is opened again.
        Returns (the entry as the open menu showed it or None, the click reply or None)."""
        found, clicked = None, None
        for _attempt in range(3):
            entries, _out = self.open_menu(widget, point=point, want=label)
            found = self.entry(entries, label)
            if found is None:
                return None, None
            if found.get("enabled") is False:
                self.keys("Escape", wait_ms=300)
                return found, None
            clicked = self.ptr(action="click", item=found.get("text"), wait_ms=wait_ms)
            if not self.entry_missed(*clicked):
                break
            self.__dict__.setdefault("retries", []).append("entry %s of %s not triggered (closed by activation: %s)"
                                                           % (label, widget, (clicked[0] or {}).get(
                                                               "menus_closed_by_activation")))
        return found, clicked

    @staticmethod
    def entry_missed(out, err):
        """A click on a menu entry that did not run it: the menu was gone (``MISSING_REFERENCE``) or closed under
        the click, another application coming to the front (``triggered`` False)."""
        out = out if isinstance(out, dict) else {}
        return bool(err and out.get("code") == "MISSING_REFERENCE") or (not err and out.get("triggered") is False)

    def undo(self):
        st = self.ui()
        return (st.get("document") or {}).get("undo")

    def active(self):
        st = self.ui()
        return st.get("active_tool") or {}

    def esc_to_idle(self, limit=6):
        """Esc until no tool is armed, no options dock and no task dialog; returns the presses used."""
        for n in range(limit + 1):
            t = self.active()
            if not t.get("armed") and not t.get("options_tool") and not t.get("task_dialog"):
                return n
            if n < limit:
                self.keys("Escape", wait_ms=500)
        return None


def keys_case(live, lane, label, action, keys, select=()):
    """Open the ribbon tool *action* with *select* selected and assert a panel control for every facade key in *keys*
    (a control in a collapsed Advanced group counts; PLAN-024 wave 3 rule). Returns the panel read."""
    live.esc_to_idle()
    live.select(*select)
    out, err = live.open_tool(action)
    panel = live.panel()
    live.shot("%s-panel" % label.replace(" ", "_"))
    fields = sorted(live.field_keys(panel))
    lane.note("%s (%s): panel=%s fields=%s" % (label, action, panel.get("objectName"), fields))
    opened = lane.check(bool(panel.get("fields")), "%s: the tool opens an options panel" % label,
                        "" if panel.get("fields") else "open: %s" % str(out)[:200])
    for key in keys:
        lane.check(opened and live.has_key(key, panel), "%s: the panel has a control for '%s'" % (label, key))
    live.esc_to_idle()
    return panel


def run(scenario, name, timeout=800):
    """Call at module level of a ``*_p24_gui_check.py``; returns when the scenario ends."""
    root = os.environ.get("P24_CHECK_EVIDENCE")
    folder = Path(root) / name if root else Path(tempfile.mkdtemp(prefix=name + "-"))
    folder.mkdir(parents=True, exist_ok=True)
    lane = Lane(name)
    from Gui.input_tools import pump

    def worker():
        client = None
        try:
            client = Client(folder)
            made, err = client.tool("document_create", name="P24", pid=os.getpid())
            if err:
                lane.check(False, "document_create in this window", made)
                return
            client.tool("session_attach", session_id=made["session_id"])
            caps = client.tool("capabilities")[0].get("input_tools")
            if not lane.check(isinstance(caps, dict) and caps.get("enabled"), "input tools enabled", caps):
                return
            scenario(Live(client, made, folder), lane)
        except BaseException as exc:  # noqa: BLE001 - a crash in the scenario is a failed check, not a pass
            lane.check(False, "scenario ran to its end", "%s: %s" % (type(exc).__name__, exc))
            traceback.print_exc()
        finally:
            if client is not None:
                try:
                    client.tool("session_detach")
                except Exception:  # noqa: BLE001
                    pass
                client.close()
            lane.finish(folder)

    from Gui import agent_session

    os.environ[ENV] = "1"  # test-hygiene-ok: run() runs only in the FoamCAD window process; the window side reads it
    import FoamGui
    FoamGui.activateWorkbench("FoamCADModel")
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    before = set(App.listDocuments())
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    end = time.monotonic() + timeout

    def serve():
        try:
            fn, done = jobs.get_nowait()
        except queue.Empty:
            return
        try:
            done.put((True, fn()))
        except BaseException as exc:  # noqa: BLE001
            done.put((False, exc))

    # An open menu keeps pump() in its own event loop: without this on_gui waits until something closes the menu.
    # Only then: in any other nested loop a command may still be at work, and on_gui is to wait for its end.
    from PySide6 import QtCore, QtWidgets

    menu_timer = QtCore.QTimer()
    menu_timer.timeout.connect(lambda: serve() if QtWidgets.QApplication.activePopupWidget() else None)
    menu_timer.start(50)
    while thread.is_alive() and time.monotonic() < end:
        serve()
        pump(20)  # P24-W1B-001: qWait kept the GIL while a C++ nested loop ran in it
    menu_timer.stop()
    if thread.is_alive():
        print("[FAIL] %s: the scenario did not finish within %d s" % (name, timeout), flush=True)
        print("SUMMARY %s: timed out" % name, flush=True)
    else:
        for left in set(App.listDocuments()) - before:  # its open sheet would be taken for that of the next script
            if left in App.listDocuments():
                App.closeDocument(left)
    return lane
