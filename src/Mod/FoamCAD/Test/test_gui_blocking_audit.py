"""Static audit of blocking waits on the GUI thread (PLAN-019 section 5 rule 1).

Static audit: every blocking-wait construct in src/Mod/FoamCAD/Gui (and the
GUI-thread-reachable foamcad/ files in GUI_SIDE_FOAMCAD) must either be absent
or carry an allowlist entry with a class and a reason.  Plain CPython, no Qt.

Allowlist format: ALLOW[(relative_path, pattern_id)] = (max_count, class, reason)
  class: "B" worker thread / child process, "C" modal dialog accepted,
         "S" startup/shutdown or diagnostics (reviewed exception),
         "P" pure string/path join (not a wait; kept out by the regex, listed for docs)
A count above max_count (a NEW hit) fails the test; a count below is reported
(stale entry) and also fails so the list cannot rot.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)  # src/Mod/FoamCAD
GUI_DIRS = [os.path.join(ROOT, "Gui")]
# foamcad/ files reachable from the GUI thread (files, not dirs; scan() accepts both)
GUI_SIDE_FOAMCAD = [os.path.join(ROOT, "foamcad", p) for p in (
    "drawing/handlers.py", "offload/service.py", "release/recovery_store.py", "release/recovery_validate.py",
    "agent/session.py", "agent/mcp.py", "agent/app_endpoint.py")]

PATTERNS = {
    # thread/process join: only on names that look like threads/processes/pools
    "join": re.compile(r"\b(?:\w*(?:thread|proc|process|worker|pool|timer|sampler|watcher|t))\.join\(", re.I),
    "wait": re.compile(r"\.(?:wait|wait_for|waitForFinished|waitForStarted|waitForReadyRead|waitForBytesWritten)\("),
    "sleep": re.compile(r"\b(?:time\.sleep|QThread\.(?:msleep|sleep|usleep)|[a-z_]*\.msleep)\("),
    "qthread_wait": re.compile(r"\bQThread\b.*\.wait\(|\.quit\(\)\s*;?\s*\w+\.wait\("),
    "processEvents": re.compile(r"\bprocessEvents\("),
    "eventloop": re.compile(r"\bQEventLoop\b"),
    "exec": re.compile(r"(?<![\w.])(?:\w+)\.exec_?\(\s*\)"),
    "subprocess": re.compile(r"\bsubprocess\.(?:run|call|check_call|check_output)\(|\.communicate\("),
    "future_result": re.compile(r"\.result\("),
    "queue_get": re.compile(r"\b\w*(?:queue|q)\.get\(\s*(?:True\s*)?\)", re.I),
    "exec_getattr": re.compile(r"getattr\(\w+,\s*[\"']exec[\"']"),   # run = getattr(dialog, "exec", None) or dialog.exec_
    "net": re.compile(r"\burlopen\("),
    "lock_acquire": re.compile(r"\.acquire\(\s*\)|\.lockForRead\(|\.lockForWrite\("),
}

# (relative path with forward slashes, pattern id) -> (max_count, class, reason)
ALLOW = {
    # ---- B: not on the GUI thread (worker thread / separate process) --------------------------------------------
    ("Gui/agent_session.py", "wait"): (3, "B", "call() runs on the MCP/agent caller thread; the on_owner_thread() guard at :322 returns first; CaptureWaiter.wait (BUG-2657) runs on the MCP caller thread: SessionService refuses before waiting when it is on the owner thread"),
    ("Gui/stall_monitor.py", "wait"): (1, "B", "_watch() loop on the FoamCAD-stall-watch daemon thread (Event.wait as a 25 ms sleep)"),
    ("Gui/native_stacks.py", "sleep"): (2, "B", "watch() and its DiskProbe thread (BUG-2637) run in a separate "
                                                 "python.exe process, never in FoamCAD"),
    # ---- C: modal dialog / menu exec, accepted (user is waiting on the dialog by design) -------------------------
    ("Gui/commands_display.py", "exec"): (2, "C", "modal dialog / message box"),  # A4-15: Appearance modeless
    ("Gui/commands_history.py", "exec"): (3, "C", "modal dialog"),  # P24-W1G2: Fix Feature's named QInputDialog
    ("Gui/number_box.py", "exec"): (1, "C", "modal dialog: ask_number, modal like the QInputDialog.getDouble it stands in for"),
    ("Gui/commands_support.py", "exec"): (1, "C", "message box"),
    ("Gui/commands_sketch.py", "exec"): (1, "C", "modal dialog: Mirror Sketch asks for the axis, as the stock dialog does"),
    ("Gui/save_driver.py", "exec"): (1, "C", "message box: Save asks before it replaces what another window or program wrote"),
    ("Gui/open_part.py", "exec"): (1, "C", "message box"),  # PLAN-027 D17: Edit in Context's Open Part offer
    ("Gui/job_host.py", "exec"): (1, "C", "message box: may_close asks before a document with a running or waiting command closes (PLAN-038 F-17-2)"),
    ("Gui/interface_report_panel.py", "exec"): (1, "C", "message box: Create Pairs asks once before SEM.INTERFACE.FROM_REPORT changes the model (FoamMesh F12)"),
    ("Gui/options_host.py", "exec"): (1, "C", "file_dialog's Qt file dialog (W7-X9: the input tools can drive it), modal like the static QFileDialog calls it stands in for"),
    ("Gui/panel_layout.py", "exec"): (1, "C", "modal dialog (Consume); P24-W3H: Publish, Where Used and Repair are non-modal forms"),
    ("Gui/panel_param.py", "exec"): (4, "C", "modal dialogs / message box (_tell, study compare, config import table, equations); A6-12 moved Register/Edit/Unregister/Bind into the panel; P24-W3H: Config Add/Edit inline"),
    ("Gui/commands_direct.py", "exec_getattr"): (1, "C", "modal dialog (exec/exec_ shim)"),
    ("Gui/commands_ux.py", "exec_getattr"): (1, "C", "message box shim"),
    ("Gui/commands_views.py", "exec_getattr"): (1, "C", "modal dialog shim"),
    ("Gui/onboarding.py", "exec_getattr"): (1, "C", "modal dialog shim"),
    ("Gui/ribbon_customize.py", "exec_getattr"): (1, "C", "modal dialog shim"),
    ("Gui/ribbon_tabs_page.py", "exec_getattr"): (1, "C", "Groups...: the Customize Ribbon modal dialog of ribbon_customize, opened from the preferences page (PLAN-034 R123)"),
    ("Gui/shortcuts.py", "exec_getattr"): (1, "C", "modal dialog shim"),
    ("Gui/gestures.py", "exec_getattr"): (1, "C", "context-menu popup shim"),
    ("Gui/panel_regions.py", "exec_getattr"): (1, "C", "modal dialog shim"),
    # ---- D: test / evidence harness only --------------------------------------------------------------------------
    ("Gui/evidence_bootstrap.py", "processEvents"): (1, "D", "evidence-session readiness probe, not a product path"),
    # ---- A: KNOWN DEBT, on the GUI thread and blocking.  Frozen: may not grow; each names the plan wave that removes it
    ("Gui/panel_param.py", "processEvents"): (1, "A", "study progress dialog polls is_cancelled with processEvents; P3 (param family)"),
    ("Gui/input_tools.py", "wait"): (1, "B", "Sequence.wait: SessionService.input calls it on the MCP caller thread; on the owner thread it cancels and refuses first (PLAN-023A)"),
    ("Gui/input_tools.py", "eventloop"): (1, "S", "pump(): only live check scripts call it on the GUI thread; replaces qWait, which held the GIL (P24-W1B-001)"),
    ("Gui/input_tools.py", "exec"): (1, "S", "same pump() local loop"),
    ("Gui/capture.py", "subprocess"): (1, "S", "make_video(): blocking, headless/test use only; the GUI calls start_video() (QProcess, BUG-2190)"),
    ("Gui/stall_monitor.py", "join"): (1, "A", "stop(): watcher.join(1.0), bounded 1 s, only at monitor stop (evidence runs)"),
    ("Gui/commands.py", "join"): (2, "A", "BUG-4475 LateCentroid: the card waits 30 ms for the centroid thread, and a commit made before it lands starts once it lands (BUG-2349 LateCentroid.commit: the settle join then finds it done; the several-bases card of show_many_patterns still waits for the rest); both replace the whole centroid that ran on the GUI thread before every Circular Pattern / Link Circular Array card"),
    ("Gui/commands.py", "processEvents"): (1, "A", "BUG-4523 _Restore.finish: a caller that needs a just-opened document's session now runs the rest of the sliced restore with the events other than user input processed between slices, which it restored in one 4-6 s turn before"),
    ("Gui/commands.py", "eventloop"): (1, "A", "the same _Restore.finish call (its ExcludeUserInputEvents flag)"),
    ("Gui/commands_selecttools.py", "join"): (1, "A", "BUG-4476 MeasureCache.gather: a slice waits at most its budget for the Area/Length thread; Done waits for the rest, which it measured on the GUI thread before"),
    ("Gui/measure_zone.py", "join"): (1, "A", "BUG-4518 areas_pending: the status chip waits 30 ms for the thread integrating the areas of picked faces with large boundaries, which it integrated on the GUI thread before (1.1-1.7 s for five pavilion faces); the same _wait_for serves BUG-4603 volume_pending, a freeform body's adaptive volume"),
    ("Gui/update_check.py", "net"): (1, "B", "fetch_url() runs on the FoamCAD-update-check worker thread (check_async, BUG-2191)"),
    ("foamcad/offload/service.py", "join"): (1, "A", "shutdown(): worker joins, up to 30 s at aboutToQuit (offload_host.py:134); quit-only"),
    ("foamcad/offload/service.py", "sleep"): (1, "S", "flush_discards(): 10 ms polls until the discard thread has removed finished jobs' directories (BUG-4560), bounded by shutdown()'s timeout; quit-only"),
    ("Gui/save_driver.py", "sleep"): (2, "S", "BUG-5022: finish_now(), 10 ms polls for the worker's answer when a document with an unfinished Save closes or FoamCAD quits (that Save was lost), under a wait cursor and bounded by CLOSE_WAIT_S, then written inline; shutdown(), 50 ms polls until the dropped saves' files are removed, bounded by QUIT_WAIT_S, quit-only"),
    # ---- B in foamcad/: agent/MCP threads, store worker --------------------------------------------------------------
    ("foamcad/offload/service.py", "wait"): (1, "B", "OffloadService.wait: documented 'never the owner thread'; callers are agent threads"),
    ("foamcad/agent/session.py", "wait"): (5, "B", "execute_command waits on the agent thread (:384-403); _watch_async is a daemon thread (:663); _capture_on_owner waits for view_preparer's reads on the MCP caller thread, never the owner (refused there, BUG-2657); input() waits for its event Sequence on the MCP caller thread, refused on the owner thread (PLAN-023A)"),
    ("foamcad/agent/session.py", "sleep"): (2, "S", "BUG-5111: write_discovery() runs on the GUI thread as the session record is published; only while Windows refuses to replace the record, at most four pauses of 0.1 s, the later tries come from a timer without a pause (_publish_later). BUG-3600: query() waits for the window's background applies on the MCP caller thread; the GUI host's pending_work returns 0 on the GUI thread, so the loop never sleeps there"),
    ("foamcad/agent/session.py", "join"): (1, "B", "client-side shutdown of a reader thread (:1340), MCP process"),
    ("foamcad/agent/mcp.py", "sleep"): (3, "B", "MCP stdio server process polling for the GUI session, drop_gone_live re-probing a missing pipe for about 1 s (BUG-3114), and _live_record reading a record that Windows refuses for a moment (BUG-5110); not FoamCAD"),
    ("foamcad/agent/app_endpoint.py", "join"): (1, "B", "launcher helper process (:329), not the GUI"),
    ("foamcad/agent/app_endpoint.py", "sleep"): (1, "B", "BUG-4110: _open_stepped polls a stepped open on the pipe thread (_can_step refuses the main thread), not the GUI"),
    ("foamcad/agent/mcp.py", "join"): (1, "B", "finish_launch(): MCP stdio server process waiting (bounded, launch_wait) for its launcher thread (BUG-2727), not FoamCAD"),
    ("Gui/preview.py", "future_result"): (1, "P", "PreviewLane._landed: LaneState.result(seq, generation) is the lane's keep/drop rule, not a future wait"),
    ("foamcad/release/recovery_store.py", "future_result"): (1, "B", "flush(): callers are tests/shutdown; no GUI caller found (grep: none in Gui/)"),
    ("Gui/scene_fx/texture_view.py", "sleep"): (1, "B", "PLAN-028 lane R: the texture geometry job's 1 ms GIL pause runs in work() on an offthread worker, so the GUI thread gets the GIL"),
    ("foamcad/release/recovery_validate.py", "sleep"): (1, "B", "validate_payload runs on the store's worker thread (module docstring :12)"),
}

def scan(dirs):
    files = []
    for base in dirs:
        if os.path.isfile(base):
            files.append(base)
            continue
        for dp, _dn, fns in os.walk(base):
            files.extend(os.path.join(dp, fn) for fn in fns if fn.endswith(".py"))
    hits = []
    for path in sorted(files):
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        with open(path, encoding="utf-8", errors="replace") as fh:
            for no, line in enumerate(fh, 1):
                code = line.split("#", 1)[0]
                if not code.strip():
                    continue
                for pid, rx in PATTERNS.items():
                    if rx.search(code):
                        hits.append((rel, no, pid, line.strip()))
    return hits


class GuiBlockingAudit(unittest.TestCase):
    def test_no_unlisted_blocking_calls(self):
        hits = scan(GUI_DIRS + GUI_SIDE_FOAMCAD)
        counts = {}
        for rel, _no, pid, _l in hits:
            counts[(rel, pid)] = counts.get((rel, pid), 0) + 1
        new = {k: v for k, v in counts.items() if v > ALLOW.get(k, (0,))[0]}
        stale = {k: ALLOW[k][0] for k in ALLOW if counts.get(k, 0) < ALLOW[k][0]}
        msg = []
        for (rel, pid), v in sorted(new.items()):
            for h in hits:
                if (h[0], h[2]) == (rel, pid):
                    msg.append("%s:%d [%s] %s" % (h[0], h[1], pid, h[3][:100]))
        self.assertFalse(new, "unlisted blocking calls (PLAN-019 s5 rule 1):\n" + "\n".join(msg))
        self.assertFalse(stale, "stale allowlist entries: %r" % (stale,))

if __name__ == "__main__":
    if "--scan" in sys.argv:
        for h in scan(GUI_DIRS + GUI_SIDE_FOAMCAD):
            print("%s:%d [%s] %s" % (h[0], h[1], h[2], h[3][:110]))
    else:
        unittest.main()
