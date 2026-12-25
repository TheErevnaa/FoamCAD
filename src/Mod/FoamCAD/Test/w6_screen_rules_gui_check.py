# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6.3: the screen rules, each one generic check over every value tool of the ribbon spec (live).

For each ribbon control whose facade operation takes a pick (``w6_rules.value_tools``) the check picks the matching
geometry on a small fixture (box, second box, cylinder, closed sketch), opens the tool from the ribbon with the MCP
input tools and asserts the rules of ``w6_rules.RULES``:

  R1  the canvas label (and the floating value box) show the panel field's value, at open and after typing;
  R2  no tool bar, options dock or value pill is over the picked geometry or the handle;
  R3  a drag of the handle changes the value, or the status line says why it cannot;
  R4  the tool opens at its default after a committed run (BUG-3556);
  R5  the handle starts on the picked geometry and moves with the typed value (BUG-3555, BUG-3570);
  R6  after Done, a kept step never says "rolled back" (BUG-3571);
  R7  every shown option is in the dock's view, or the wheel over the panel scrolls it (BUG-3560);
  R8  no Python exception text in the status line or the panel messages, at any step (BUG-3554).

A [FAIL] line starts with the rule and the register rows it guards, then the tool. A rule that does not apply to a
tool (no handle, no panel) is an [INFO] line, never a pass. Shards: FOAMCAD_W6_TOOLS (see w6_live).
Run: python Distribution/gui_evidence.py --timeout 900 --script Test/w6_screen_rules_gui_check.py
(FOAMCAD_W6_TOOLS=1/3 .. 3/3 for three sessions)
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w6_live as W  # noqa: E402
import w6_rules as R  # noqa: E402

TIMEOUT_S = 850  # the scenario's budget inside the 900 s session


def build_fixture(live):
    def make():
        import Part
        import FoamApp as App
        doc = W.session_document(live)
        V = App.Vector
        a = doc.addObject("Part::Box", "W6Box")
        a.Length, a.Width, a.Height = 40, 30, 20
        b = doc.addObject("Part::Box", "W6Box2")
        b.Length, b.Width, b.Height = 30, 30, 20
        b.Placement.Base = V(25, 10, 0)
        c = doc.addObject("Part::Cylinder", "W6Cyl")
        c.Radius, c.Height = 12, 30
        c.Placement.Base = V(100, 15, 0)
        s = doc.addObject("Sketcher::SketchObject", "W6Sketch")
        s.Placement.Base = V(150, 0, 0)
        pts = [V(0, 0, 0), V(40, 0, 0), V(40, 30, 0), V(0, 30, 0)]
        for i in range(4):
            s.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]), False)
        doc.recompute()
        # the picks: the box's top face, a top edge along X, the cylinder's side face
        top = next("Face%d" % (i + 1) for i, f in enumerate(a.Shape.Faces)
                   if abs(f.CenterOfMass.z - 20) < 1e-6)
        edge = next("Edge%d" % (i + 1) for i, e in enumerate(a.Shape.Edges)
                    if all(abs(v.Point.z - 20) < 1e-6 and abs(v.Point.y) < 1e-6 for v in e.Vertexes))
        side = next("Face%d" % (i + 1) for i, f in enumerate(c.Shape.Faces) if f.Surface.__class__.__name__ ==
                    "Cylinder")
        return {"face": ["W6Box." + top], "edge": ["W6Box." + edge], "cyl_face": ["W6Cyl." + side],
                "body": ["W6Box"], "two_bodies": ["W6Box", "W6Box2"], "sketch": ["W6Sketch"], "none": []}
    return W.on_gui(make)


def status_problems(state):
    """(python fragment or None, rolled-back text or None) over the status texts of a ui_state reply."""
    py, rolled = None, None
    for text in R.status_texts(state):
        py = py or (R.python_text(text) and text)
        rolled = rolled or (R.says_rolled_back(text) and text)
    return py, rolled


class ToolRun:
    """One tool through the rules."""

    def __init__(self, live, lane, action, label, facade, pick, picks, base_undo):
        self.live, self.lane, self.action, self.label, self.facade = live, lane, action, label, facade
        self.pick, self.subs, self.base = pick, picks[pick], base_undo
        self.tool = "%s (%s)" % (label, action)
        self.py_seen = []

    # -- helpers
    def fail(self, rule, text, bugs=None):
        self.lane.check(False, R.fail_label(rule, self.tool, text, bugs))

    def ok(self, rule, text):
        self.lane.check(True, "[%s] %s: %s" % (rule, self.tool, text))

    def info(self, rule, text):
        self.lane.note("[%s] %s: %s" % (rule, self.tool, text))

    def state(self, where):
        st = self.live.ui()
        py, _rolled = status_problems(st)
        if py:
            self.py_seen.append("%s: %s" % (where, py[:200]))
        return st

    def reset(self):
        self.live.esc_to_idle()
        W.undo_to(self.live, self.base)
        W.fit(self.live)
        return W.select(self.live, *self.subs)

    def open(self):
        self.live.open_tool(self.action)
        time.sleep(0.4)
        st = self.state("open")
        if st.get("dialogs"):
            texts = " | ".join(str(d.get("text") or d.get("title")) for d in st["dialogs"])
            if R.python_text(texts):
                self.py_seen.append("dialog: %s" % texts[:200])
            self.info("open", "a dialog opened instead of a panel: %s" % texts[:200])
            self.live.keys("Escape", wait_ms=500)
            return None
        tool = (st.get("active_tool") or {}).get("options_tool")
        if not tool or not (st.get("panel") or {}).get("fields"):
            self.info("open", "no options panel (tool %r, status %r)" % (tool, R.status_texts(st)[:2]))
            return None
        return st

    def value_keys(self, st):
        """The handle-driven options, else the first numeric field with a facade key."""
        keys = list(R.handle_options(st.get("handles")))
        if keys:
            return keys
        for f in (st.get("panel") or {}).get("fields") or []:
            if f.get("field") and f.get("kind") == "spin" and f.get("visible") is not False \
                    and R.number(f.get("value")) is not None:
                return [f["field"]]
        return []

    # -- rules
    def r1(self, st, when):
        fields = (st.get("panel") or {}).get("fields") or []
        compared = 0
        for h in st.get("handles") or []:
            panel = R.field_by_key(fields, h.get("option"))
            if panel is None:
                continue
            for name in (h.get("canvas_label"), h.get("value_box")):
                if not name:
                    continue
                shown = W.widget_text(name)
                if shown is None:
                    continue
                compared += 1
                if not R.same_number(shown, panel.get("value"), tol=1e-3):
                    self.fail("R1", "%s %s shows %r, panel field %s shows %r" % (when, name, shown, h["option"],
                                                                             panel.get("value")))
                else:
                    self.ok("R1", "%s %s = panel %s (%r)" % (when, name, h["option"], panel.get("value")))
        if not compared:
            self.info("R1", "%s: no canvas label or value box shown" % when)

    def r2(self, st, pick_px):
        pixels = [pick_px] + [h.get("pixel") for h in st.get("handles") or []]
        pixels = [p for p in pixels if p]
        if not pixels:
            self.info("R2", "nothing to test (no pick pixel, no handle)")
            return
        bad = W.covering(self.live, pixels)
        if bad:
            self.fail("R2", "covered: %s" % "; ".join("%s under %s" % (p, " < ".join(c)) for p, c in bad))
        else:
            self.ok("R2", "pick and %d handle point(s) clear" % (len(pixels) - 1))

    def r5_on_pick(self, st, box):
        rows = [h for h in st.get("handles") or [] if h.get("centre")]
        if not rows:
            self.info("R5", "no handle drawn")
            return
        if box is None:
            self.info("R5", "picked geometry not projected")
            return
        fields = (st.get("panel") or {}).get("fields") or []
        for h in rows:
            value = R.number((R.field_by_key(fields, h.get("option")) or {}).get("value"))
            start = R.zero_point(h, value) if h.get("role") == "linear" else h["centre"]
            if R.inside(h["centre"], box, slack=14) or R.inside(start, box, slack=14):
                self.ok("R5", "handle %s starts on the pick (%s, at value 0 %s, in %s)" % (h["id"], h["centre"],
                                                                                          start, box))
            else:
                self.fail("R5", "handle %s centre %s is off the picked geometry %s" % (h["id"], h["centre"], box))

    def r7(self, st):
        p = st.get("panel") or {}
        name = p.get("objectName") or L_DOCK
        geo = self.live.geometry(name)
        height = geo.get("height") or 0
        top, bottom = self.live.band(p, height)
        hidden = R.below_fold([f for f in p.get("fields") or [] if f.get("field")], top, bottom)
        if not hidden:
            self.ok("R7", "every option in view (%d fields)" % len(p.get("fields") or []))
            return
        before = {f.get("field"): (f.get("full_rect") or f.get("rect"))[1] for f in p.get("fields") or []
                  if f.get("field")}
        # the wheel over the panel body (left margin, a label column, never a spin box), as a user scrolls
        self.live.ptr(action="scroll", widget=name, point=[6, max(top + 10, (top + bottom) // 2)], delta=-3,
                      wait_ms=300)
        p2 = self.live.panel()
        after = {f.get("field"): (f.get("full_rect") or f.get("rect"))[1] for f in p2.get("fields") or []
                 if f.get("field")}
        moved = any(after.get(k) is not None and after[k] != v for k, v in before.items())
        changed = [k for k in before if (R.field_by_key(p.get("fields"), k) or {}).get("value")
                   != (R.field_by_key(p2.get("fields"), k) or {}).get("value")]
        if moved and not changed:
            self.ok("R7", "%d option(s) below the fold, the wheel scrolls the panel" % len(hidden))
        else:
            self.fail("R7", "options %s below the fold; wheel over the panel %s%s" % (
                hidden[:6], "scrolled" if moved else "did not scroll it",
                ", and changed %s" % changed if changed else ""))
        self.live.ptr(action="scroll", widget=name, point=[6, max(top + 10, (top + bottom) // 2)], delta=3,
                      wait_ms=300)

    def r3(self, st):
        h = next((h for h in st.get("handles") or [] if h.get("drag_path") and h.get("inside", True)), None)
        if h is None:
            self.info("R3", "no handle to drag")
            return
        key = h.get("option")
        before = (R.field_by_key((st.get("panel") or {}).get("fields"), key) or {}).get("value")
        msg0 = ((st.get("status_bar") or {}).get("message") or "")
        self.live.ptr(action="drag", path=h["drag_path"], wait_ms=1500)
        time.sleep(0.4)
        st2 = self.state("drag")
        after = (R.field_by_key((st2.get("panel") or {}).get("fields"), key) or {}).get("value")
        msg = ((st2.get("status_bar") or {}).get("message") or "")
        if not R.same_number(before, after, tol=1e-6):
            self.ok("R3", "drag of %s changed %s: %r -> %r" % (h["id"], key, before, after))
        elif msg and msg != msg0:
            self.ok("R3", "drag of %s kept %s at %r and the status says %r" % (h["id"], key, after, msg[:120]))
        else:
            self.fail("R3", "drag of %s along %s left %s at %r and the status line said nothing new" % (
                h["id"], h["drag_path"], key, after))
        return st2

    def run(self):
        self.lane.note("---- %s, pick %s %s" % (self.tool, self.pick, self.subs))
        self.reset()
        st = self.open()
        if st is None:
            self.finish_r8()
            return
        tool_id = (st.get("active_tool") or {}).get("options_tool")
        fields = (st.get("panel") or {}).get("fields") or []
        keys = self.value_keys(st)
        defaults = {k: (R.field_by_key(fields, k) or {}).get("value") for k in keys}
        self.lane.note("%s: panel %s, value keys %s, defaults %s, handles %s" % (
            self.tool, tool_id, keys, defaults, [h.get("id") for h in st.get("handles") or []]))
        # where the pick is on screen
        pick_px, box = None, None
        if self.subs:
            pts, centre = W.element_points(self.live, self.subs[0])
            pix = [W.project(self.live, p) for p in pts]
            box = R.bounds(pix)
            pick_px = W.project(self.live, centre)
        self.r7(st)
        self.r1(st, "at open")
        self.r2(st, pick_px)
        self.r5_on_pick(st, box)
        # type a value into the first value field: R1 again, R5 follows
        typed = None
        if keys:
            key = keys[0]
            handle = R.handle_options(st.get("handles")).get(key) or {}
            typed = R.test_value(defaults.get(key), "angle" if handle.get("role") == "angle" else "length")
            out, err = self.live.set_field(key, "%g" % typed)
            time.sleep(0.5)
            st_t = self.state("typed")
            if err:
                self.info("R1", "could not type %g into %s: %s" % (typed, key, str(out)[:160]))
            else:
                self.r1(st_t, "after typing %g" % typed)
                h0, h1 = handle, R.handle_options(st_t.get("handles")).get(key) or {}
                if h0.get("centre") and h1.get("centre") and h0.get("role") == "linear":
                    delta = typed - (R.number(defaults.get(key)) or 0.0)
                    if R.follows(h0["centre"], h1["centre"], delta, h0.get("pixels_per_mm"),
                                 pixels_per_mm_after=h1.get("pixels_per_mm")):
                        self.ok("R5", "handle %s follows %s %r -> %g (%s -> %s)" % (
                            h0.get("id"), key, defaults.get(key), typed, h0["centre"], h1["centre"]))
                    else:
                        self.fail("R5", "handle %s did not follow %s %r -> %g: centre %s -> %s at %s / %s px/mm" % (
                            h0.get("id"), key, defaults.get(key), typed, h0["centre"], h1["centre"],
                            h0.get("pixels_per_mm"), h1.get("pixels_per_mm")))
                st = st_t
        else:
            self.info("R5", "no value field to type into")
        st = self.r3(st) or st
        if keys and typed is not None:  # the drag's value can be too big for the box: commit the typed one
            self.live.set_field(keys[0], "%g" % typed)
            time.sleep(0.3)
        # commit: R6
        undo0 = self.live.undo() or 0
        st_c, texts = W.commit(self.live, undo0)
        py = next((t for t in texts if R.python_text(t)), None)
        if py:
            self.py_seen.append("commit: %s" % py[:200])
        done = {"undo": self.live.undo() or 0}
        kept = done["undo"] > undo0
        rolled = next((t for t in texts if R.says_rolled_back(t)), None)
        if kept and rolled:
            self.fail("R6", "the step was kept (undo %d -> %d) but the status says %r" % (undo0, done["undo"], rolled))
        elif kept:
            self.ok("R6", "kept step, status %r" % (texts[:4],))
        else:
            self.info("R6", "Done kept no step (status %r)" % (texts[:4],))
        # reopen on the same pick after the committed run: R4
        if keys:
            self.live.esc_to_idle()
            W.undo_to(self.live, self.base)
            W.fit(self.live)
            W.select(self.live, *self.subs)
            st_r = self.open()
            if st_r is None:
                self.info("R4", "the tool did not open again")
            else:
                f2 = (st_r.get("panel") or {}).get("fields") or []
                for k in keys:
                    now = (R.field_by_key(f2, k) or {}).get("value")
                    if R.same_number(now, defaults[k], tol=1e-9) or now == defaults[k]:
                        self.ok("R4", "reopened at the default %s=%r (last run %s)" % (k, now, typed))
                    else:
                        self.fail("R4", "reopened at %s=%r, default %r (the last run typed %s)" % (
                            k, now, defaults[k], typed))
        self.live.esc_to_idle()
        self.finish_r8()

    def finish_r8(self):
        if self.py_seen:
            self.fail("R8", "Python text shown: %s" % " | ".join(self.py_seen[:3]))
        else:
            self.ok("R8", "no Python text in the status line or panel messages")


L_DOCK = "FoamCADOptions"


def scenario(live, lane):
    tools, uncovered = W.tools_wanted()
    lane.note("tools (%d): %s" % (len(tools), [t[0] for t in tools]))
    lane.note("ribbon operations with no pick kind (not covered by the screen rules): %d, e.g. %s" % (
        len(uncovered), uncovered[:12]))
    picks = build_fixture(live)
    base = live.undo() or 0
    for action, label, facade, pick in tools:
        run = ToolRun(live, lane, action, label, facade, pick, picks, base)
        try:
            run.run()
        except Exception as exc:  # noqa: BLE001 - one tool's harness error does not end the others
            lane.check(False, "HARNESS %s: %s: %s" % (run.tool, type(exc).__name__, str(exc)[:300]))
            try:
                live.esc_to_idle()
            except Exception:  # noqa: BLE001
                pass
    shards = {}
    for rec in lane.records:
        rule = rec["check"][1:3] if rec["check"].startswith("[R") else "other"
        shards.setdefault(rule, [0, 0])[0 if rec["pass"] else 1] += 1
    lane.note("per rule pass/fail: %s" % sorted(shards.items()))


if __name__ in ("__main__", "w6_screen_rules_gui_check"):
    W.run(scenario, "w6_screen_rules", timeout=TIMEOUT_S)
