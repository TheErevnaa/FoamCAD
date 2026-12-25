# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5011: a .foamcad that cannot be written names its file and says why, and the earlier
file stays whole. It said only "Failed to write all data to file".

    python Distribution/run_checks.py --filter save_failure_reason_native_check --no-units

A held file, a locked range, a folder without permission and a missing drive are real. The full disk is a stand-in:
WriteFile, as the C runtime calls it, answers ERROR_DISK_FULL for the files of this check. Windows only.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import errno
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

RESULTS = []
FOLDER = Path(tempfile.mkdtemp(prefix="saveß-"))
TARGET = FOLDER / "Model.foamcad"

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.GetModuleHandleW.restype = ctypes.c_void_p
kernel.CreateFileW.restype = wt.HANDLE
kernel.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
kernel.CloseHandle.argtypes = [wt.HANDLE]
kernel.LockFile.argtypes = [wt.HANDLE] + [wt.DWORD] * 4
kernel.GetFinalPathNameByHandleW.argtypes = [wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD]
kernel.VirtualProtect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, ctypes.POINTER(wt.DWORD)]
WRITE_FILE = ctypes.WINFUNCTYPE(wt.BOOL, wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p,
                                use_last_error=True)


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("[PASS] " if ok else "[FAIL] ") + "BUG-5011 " + label + (f"  ({detail})" if detail else ""), flush=True)


def import_slot(module, function):
    """Address of the import table entry through which a loaded module calls a function."""
    base = kernel.GetModuleHandleW(module)
    u32 = lambda at: ctypes.c_uint32.from_address(base + at).value  # noqa: E731
    table = u32(u32(0x3C) + 0x18 + 0x70 + 8)
    while u32(table + 12):
        names, slots, index = u32(table), u32(table + 16), 0
        while (name := ctypes.c_uint64.from_address(base + names + 8 * index).value):
            if not name >> 63 and ctypes.string_at(base + name + 2) == function:
                return base + slots + 8 * index
            index += 1
        table += 20
    raise OSError(f"{module} does not import {function}")


class FullDisk:
    """No byte of a file whose name starts as the document's is written any more."""

    def __enter__(self):
        self.slot = import_slot("ucrtbase.dll", b"WriteFile")
        self.stock, self.hits = ctypes.c_uint64.from_address(self.slot).value, 0
        write = WRITE_FILE(self.stock)

        def answer(handle, data, size, written, overlapped):
            name = ctypes.create_unicode_buffer(1024)
            kernel.GetFinalPathNameByHandleW(handle, name, 1024, 0)
            if TARGET.name not in name.value:
                return write(handle, data, size, written, overlapped)
            self.hits += 1
            written[0] = 0
            ctypes.set_last_error(112)  # ERROR_DISK_FULL
            return 0
        self.answer = WRITE_FILE(answer)
        self.put(ctypes.cast(self.answer, ctypes.c_void_p).value)
        return self

    def put(self, address):
        old = wt.DWORD()
        kernel.VirtualProtect(self.slot, 8, 4, ctypes.byref(old))
        ctypes.c_uint64.from_address(self.slot).value = address
        kernel.VirtualProtect(self.slot, 8, old.value, ctypes.byref(old))

    def __exit__(self, *_):
        self.put(self.stock)


def strays():
    return sorted(p.name for p in FOLDER.iterdir() if p.name.startswith(TARGET.name + "."))


def refused(label, save, words, code, target=TARGET):
    """The save fails with these words, the file's name and the errno; what was there before stays."""
    before = TARGET.read_bytes()
    try:
        save()
        text, number = "saved", None
    except Exception as exc:  # noqa: BLE001
        text, number = str(exc), getattr(exc, "errno", None)
    check(f"{label}: the reason in words", words in text, text)
    check(f"{label}: the file is named, not the temporary one", f'{target.name}"' in text)
    check(f"{label}: errno", number == code, number)
    check(f"{label}: the earlier file is whole", TARGET.read_bytes() == before)


def external(doc):
    """A worker's save whose file another program has locked a part of: it cannot be read to its end."""
    info = doc.beginExternalSave(str(TARGET))
    tmp = info["tmp"] if isinstance(info, dict) else info[0] if isinstance(info, (tuple, list)) else str(info)
    plain = FOLDER / "plain.FCStd"
    doc.saveCopy(str(plain))
    Path(tmp).write_bytes(plain.read_bytes())
    handle = kernel.CreateFileW(tmp, 0xC0000000, 7, None, 3, 0, None)
    print("[INFO] locked:", bool(kernel.LockFile(handle, 64, 0, 1 << 20, 0)), flush=True)
    try:
        doc.finishExternalSave(tmp, str(TARGET))
    finally:
        kernel.CloseHandle(handle)


def main():
    doc = FoamApp.newDocument("Reasons")
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    doc.saveAs(str(TARGET))
    preferences = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Document")

    full = "was not saved. The disk is full: free some space, or save to another drive"
    for policy in (True, False):
        preferences.SetBool("BackupPolicy", policy)
        label = "full disk" if policy else "full disk, no backup policy"
        with FullDisk() as disk:
            refused(label, doc.save, full, errno.ENOSPC)
        check(f"{label}: the stand-in was met", disk.hits > 0, disk.hits)
        check(f"{label}: no temporary is left", not strays(), strays())

        handle = kernel.CreateFileW(str(TARGET), 0x80000000, 1, None, 3, 0, None)  # reading, others may read
        label = "held by another program" + ("" if policy else ", no backup policy")
        refused(label, doc.save, "Another program holds it: close the file there, then save again", errno.EACCES)
        kernel.CloseHandle(handle)
        doc.save()
        check(f"{label}: saved once it is let go", TARGET.read_bytes()[:2] != b"" and TARGET.stat().st_size > 0)
    preferences.RemBool("BackupPolicy")

    refused("a locked part of the file", lambda: external(doc), "Another program holds it", None)
    check("a locked part of the file: no temporary is left", not strays(), strays())

    TARGET.chmod(0o444)
    refused("read-only file", doc.save, "The file is read-only: change that in its properties", None)
    TARGET.chmod(0o666)

    letters = kernel.GetLogicalDrives()
    free = next(chr(65 + n) for n in range(25, 3, -1) if not letters >> n & 1)
    gone = Path(f"{free}:\\Parts\\Model.foamcad")
    refused("missing drive", lambda: doc.saveCopy(str(gone)), "Its drive or folder cannot be reached", None, gone)

    closed = FOLDER / "closed"
    closed.mkdir()
    subprocess.run(["icacls", str(closed), "/deny", "*S-1-1-0:(WD)"], check=True, capture_output=True)
    try:
        refused("folder without permission", lambda: doc.saveCopy(str(closed / TARGET.name)),
                "You may not write in this folder", errno.EACCES)
    finally:
        subprocess.run(["icacls", str(closed), "/remove:d", "*S-1-1-0"], check=True, capture_output=True)

    from PySide6 import QtCore
    app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    german = QtCore.QTranslator()
    check("the German texts load", german.load(":/translations/App_de.qm"))
    app.installTranslator(german)
    with FullDisk():
        refused("in German", doc.save, "wurde nicht gespeichert. Der Datenträger ist voll", errno.ENOSPC)
    app.removeTranslator(german)

    doc.save()
    path = str(TARGET)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    check("the file opens", doc.getObject("Box") is not None)
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
    return 0 if all(RESULTS) else 1


try:
    _code = main()
except Exception:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    print("[FAIL] the check ran to the end")
    _code = 1
sys.stdout.flush()
