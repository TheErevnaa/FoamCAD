# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4906: two FoamCAD processes with one profile do not undo each other's settings.
BUG-4956: nor are they lost when another program (virus scanner, backup) has the file open during a save.

Two child processes share a user.cfg made for this check. Every case changes settings in both, saves in both orders
and reads the file. Run under FoamCADCmd (``Distribution/run_checks.py --filter shared_settings``).
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402

import FoamApp  # noqa: E402

OUT = Path(tempfile.mkdtemp(prefix="sharedcfg"))
CFG = OUT / "user.cfg"
CHILD = OUT / "child.py"
GROUP = "BaseApp/Preferences/SharedCheck"
CHILD.write_text('''import os, sys, time
import FoamApp
box = os.environ["SHARED_CHECK_BOX"]
grp = FoamApp.ParamGet("User parameter:%s")
root = grp.Manager()
save = FoamApp.saveParameter
n = 0
open(box + ".ready", "w").close()
while True:
    step = "%%s.%%d" %% (box, n)
    if not os.path.exists(step):
        time.sleep(0.02)
        continue
    try:
        text = open(step, encoding="utf-8").read()
    except PermissionError:  # a virus scanner has the new file for a moment
        continue
    if text == "quit":
        break
    try:
        exec(text)
        answer = "ok"
    except Exception as error:
        answer = repr(error)
    with open(step + ".tmp", "w", encoding="utf-8") as out:
        out.write(answer)
    os.replace(step + ".tmp", step + ".done")
    n += 1
''' % GROUP, encoding="utf-8")


class Child:
    count = 0

    def __init__(self):
        Child.count += 1
        self.box, self.n = str(OUT / ("c%d" % Child.count)), 0
        self.log = open(self.box + ".log", "w", encoding="utf-8")
        exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
        self.process = subprocess.Popen([str(exe), "--user-cfg", str(CFG), str(CHILD)], stdin=subprocess.DEVNULL,
                                        stdout=self.log, stderr=self.log,
                                        env=dict(os.environ, SHARED_CHECK_BOX=self.box))
        self.wait(self.box + ".ready")

    def wait(self, name):
        end = time.time() + 60
        while not os.path.exists(name):
            if self.process.poll() is not None or time.time() > end:
                raise RuntimeError(Path(self.box + ".log").read_text(errors="replace")[-1500:])
            time.sleep(0.02)

    def send(self, text):
        step = "%s.%d" % (self.box, self.n)
        Path(step + ".part").write_text(text, encoding="utf-8")
        os.replace(step + ".part", step)
        self.n += 1
        return step

    def do(self, text):
        step = self.send(text) + ".done"
        self.wait(step)
        for _ in range(50):
            time.sleep(0.02)
            try:
                answer = Path(step).read_text(encoding="utf-8")
                break
            except PermissionError:  # as in the child
                continue
        assert answer == "ok", answer

    def close(self):
        """The ordinary end of the program, which saves the settings."""
        self.send("quit")
        self.process.wait(60)
        self.log.close()


def stored(group=GROUP):
    """{name: text} of a group in the file; None when the group is not there."""
    node = ET.parse(CFG).getroot().find("FCParamGroup")
    for part in group.split("/"):
        node = next((g for g in node.findall("FCParamGroup") if g.get("Name") == part), None)
        if node is None:
            return None
    return {e.get("Name"): e.get("Value") if e.tag != "FCText" else (e.text or "")
            for e in node if e.tag != "FCParamGroup"}


def start(**ints):
    """A file with known settings, and two processes that have read it."""
    if CFG.exists():
        CFG.unlink()
    first = Child()
    first.do("\n".join(["grp.SetInt(%r, %d)" % kv for kv in ints.items()] + ["grp.SetString('Note', 'caf\u00e9')"]))
    first.close()
    return Child(), Child()


def same(label, wanted, got):
    check(got == wanted, "%s -- %s" % (label, got))


for order in ("first", "second"):
    a, b = start(Keep=1, A=1, B=1, Both=1, Gone=1)
    a.do("grp.SetInt('A', 2); grp.SetInt('Both', 2); grp.SetInt('NewA', 5); grp.RemInt('Gone')")
    b.do("grp.SetInt('B', 3); grp.SetInt('Both', 3); grp.GetGroup('Sub').SetBool('NewB', True)")
    for child in ((a, b) if order == "first" else (b, a)):
        child.close()
    same("4906: %s window closed first: both keep their changes, the last one wins" % order,
         {"Keep": "1", "A": "2", "B": "3", "Both": "3" if order == "first" else "2", "NewA": "5", "Note": "caf\u00e9"},
         stored())
    same("4906: %s window closed first: the new group is there" % order, {"NewB": "1"}, stored(GROUP + "/Sub"))

a, b = start(A=1, B=1)
a.do("grp.SetInt('A', 2); save()")
b.do("grp.SetInt('B', 2); save()")
a.do("grp.SetInt('A', 3); save()")
same("4906: saves in turn while both run", {"A": "3", "B": "2", "Note": "caf\u00e9"}, stored())
a.do("grp.RemInt('A'); save()")
b.do("save()")
same("4906: a value removed by the other one stays removed", {"B": "2", "Note": "caf\u00e9"}, stored())
a.do("grp.GetGroup('Old').SetInt('X', 1); save()")
b.do("save()")
same("4906: a group added by the other one stays", {"X": "1"}, stored(GROUP + "/Old"))
a.do("grp.RemGroup('Old'); save()")
b.do("save()")
same("4906: a removed group stays removed", None, stored(GROUP + "/Old"))

b.do("grp.GetGroup('List').SetInt('L0', 7); grp.GetGroup('List').SetInt('L1', 8); save()")
a.do("save()")
b.do("g = grp.GetGroup('List'); g.Clear(); g.SetInt('L0', 9); save()")
same("4906: a list written anew holds only its new entries", {"L0": "9"}, stored(GROUP + "/List"))

b.do("grp.GetGroup('Mine').SetInt('Z', 1); save()")
a.do("grp.Export(%r)" % str(OUT / "export.cfg"))
a.do("grp.Import(%r); save()" % str(OUT / "export.cfg"))
same("4906: an import replaces the whole group, the other one's part too", None, stored(GROUP + "/Mine"))
b.do("grp.SetInt('LateB', 1); save()")
a.do("root.Clear(); grp.SetInt('AfterReset', 1); save()")
same("4906: a reset replaces the whole file", {"AfterReset": "1"}, stored())

text = CFG.read_text(encoding="utf-8")
CFG.write_text(text[:len(text) // 2], encoding="utf-8")
a.do("grp.SetInt('AfterBreak', 1); save()")
same("4906: a file cut short is written anew", {"AfterReset": "1", "AfterBreak": "1"}, stored())
check(sorted(p.name for p in OUT.glob("user.cfg*")) == ["user.cfg"], "4906: no temporary file stays behind")

a.do("for i in range(60):\n g = root.GetGroup('BaseApp/Big%d' % i)\n for k in range(40): g.SetInt('V%d' % k, k)")
a.do("save()\nt = time.perf_counter()\nfor i in range(5): save()\n"
     "print('SAVE %.4f' % ((time.perf_counter() - t) / 5), flush=True)")
a.close()
b.close()
seconds = float(next(line for line in Path(a.box + ".log").read_text(errors="replace").splitlines()
                     if line.startswith("SAVE")).split()[1])
check(seconds < 0.25, "4906: one save of %d kB takes %.0f ms" % (CFG.stat().st_size // 1024, seconds * 1000))

# BUG-4956: Windows does not replace a file that anyone has open
SAVES = """
lost = 0
for i in range(100):
    grp.SetInt('Count', i)
    save()
    lost += '<FCInt Name="Count" Value="%%d"/>' %% i not in open(%r, encoding="utf-8").read()
print("LOST %%d" %% lost, flush=True)
""" % str(CFG)


def lost(child):
    child.do(SAVES)
    return int([line for line in Path(child.box + ".log").read_text(errors="replace").splitlines()
                if line.startswith("LOST")][-1].split()[1])


def while_read(read, child):
    """(saves that were lost, reads made, what went wrong in them) with ``read`` called every 20 ms."""
    stop, reads, wrong = threading.Event(), [0], []

    def reader():
        while not stop.wait(0.02):
            try:
                read()
                reads[0] += 1
            except Exception as error:  # noqa: BLE001 - told by the check
                wrong.append(repr(error))

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        return lost(child), reads[0], wrong[:3]
    finally:
        stop.set()
        thread.join()


def plain_read():
    with open(CFG, "rb") as file:
        file.read()
        time.sleep(0.005)


a, b = start(A=1)
b.close()
gone, reads, _wrong = while_read(plain_read, a)
check(gone == 0 and reads > 5, "4956: 100 saves while a program reads the file every 20 ms: %d lost, %d reads" % (gone, reads))

from foamcad.support.closed_window import ClosedWindow  # noqa: E402

os.environ["FOAMCAD_USER_HOME"] = str(OUT)
closed = ClosedWindow("1.1.6")


def closed_read():
    assert closed.ParamGet("User parameter:" + GROUP).GetInt("A") == 1, closed.note


gone, reads, wrong = while_read(closed_read, a)
check(gone == 0 and reads > 5 and not wrong, "4956: 100 saves while document_list reads it under the lock: %d lost, "
      "%d reads, wrong: %s" % (gone, reads, wrong))

with open(CFG, "rb"):
    a.do("grp.SetInt('A', 2); t = time.perf_counter(); save(); print('HELD %.2f' % (time.perf_counter() - t), flush=True)")
    held = stored()
check(held.get("A") == "2", "4956: a program holds the file open all the time: the save is written all the same -- %s" % held)
print([line for line in Path(a.box + ".log").read_text(errors="replace").splitlines() if line.startswith("HELD")])
check(sorted(p.name for p in OUT.glob("user.cfg*")) == ["user.cfg"], "4956: nothing stays beside the file")

import msvcrt  # noqa: E402

before, size = CFG.read_bytes(), CFG.stat().st_size
with open(CFG, "r+b") as file:  # bytes behind the end that nobody else may write: a longer file breaks half way
    file.seek(size)
    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1000)
    a.do("for k in range(400): grp.SetInt('Long%d' % k, k)\nsave()")
    file.seek(size)
    msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1000)
check(CFG.read_bytes() == before, "4956: a write that breaks half way leaves the old settings in the file")
a.do("save()")
check(stored().get("Long399") == "399", "4956: and the next save writes the new ones")
check(sorted(p.name for p in OUT.glob("user.cfg*")) == ["user.cfg"], "4956: nothing stays beside the file then")
a.close()

finish("shared_settings_native_check")
