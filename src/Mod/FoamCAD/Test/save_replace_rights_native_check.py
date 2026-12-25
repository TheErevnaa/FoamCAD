# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check beside save_failure_reason_native_check.py (BUG-5011): a .foamcad is written beside the old
file and moved into its place, so it needs the right to replace that file, not only to write it.

    python Distribution/run_checks.py --filter save_replace_rights_native_check --no-units

The two ways a file is saved (the window's own save, and the end of a worker's save), with and without the backup policy, on:
a file another program holds open (every kind of sharing), a read-only file, and a file in a folder where the user may
write but not delete. Always: the file is either the old one whole or the new one whole. Windows only.
In that folder (BUG-5027) a save goes over the old file in one transaction of the file system; a drive without them (tried
through this PC's own network share) refuses it with that reason. Nothing stays behind either way.
"""

import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

RESULTS = []
WORK = Path(tempfile.mkdtemp(prefix="saverights"))
SHARES = {0: "nothing", 1: "reading", 2: "writing", 3: "reading and writing", 4: "deleting", 5: "reading and deleting",
          7: "everything"}

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateFileW.restype = wt.HANDLE
kernel.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
kernel.CloseHandle.argtypes = [wt.HANDLE]


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("[PASS] " if ok else "[FAIL] ") + label + (f"  ({detail})" if detail != "" else ""), flush=True)


def stock(doc, path):
    doc.save()


def worker(doc, path):
    """The end of a worker's save: beginExternalSave, a plain archive from another writer, finishExternalSave."""
    info = doc.beginExternalSave(None)
    plain = WORK / "plain.FCStd"
    doc.saveCopy(str(plain))
    Path(info["tmp"]).write_bytes(plain.read_bytes())
    doc.finishExternalSave(info["tmp"], info["target"])


def length(path):
    import re

    from foamcad.publish.foammesh_container import open_document_zip

    with open_document_zip(str(path)) as archive:
        return float(re.search(r'<Property name="Length"[^>]*>\s*<Float value="([^"]*)"',
                               archive.read("Document.xml").decode("utf-8")).group(1))


def attempt(label, doc, path, save, expect, words=""):
    """One save of a new length. *expect*: "saved", "refused" or "either"."""
    old = length(path)
    doc.Box.Length = new = old + 1
    doc.recompute()
    try:
        save(doc, path)
        said = "saved"
    except Exception as exc:  # noqa: BLE001
        said = str(exc).replace(str(path.parent), "...")
    held = length(path)
    check(f"{label}: {'the new file, whole' if said == 'saved' else 'refused, the old file is whole'}",
          held == (new if said == "saved" else old) and expect in ("either", "saved" if said == "saved" else "refused"),
          f"{said}; holds {held:g} of {old:g} -> {new:g}")
    if said != "saved" and words:
        check(f"{label}: the reason is right", words in said, said)
    return said


def strays(path):
    return sorted(p.name for p in path.parent.iterdir()
                  if p.name.startswith(path.name + ".") and not p.name.endswith(".bak"))


def main():
    preferences = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Document")
    for policy in (True, False):
        for way in (stock, worker):
            route = f"{way.__name__} save, {'backup policy' if policy else 'no backup policy'}"
            preferences.SetBool("BackupPolicy", policy)
            folder = WORK / f"{way.__name__}-{policy}"
            folder.mkdir()
            path = folder / "Model.foamcad"
            doc = FoamApp.newDocument("Rights")
            doc.addObject("Part::Box", "Box").Length = 1
            doc.recompute()
            doc.saveAs(str(path))
            for share, name in SHARES.items():
                handle = kernel.CreateFileW(str(path), 0x80000000, share, None, 3, 0, None)
                old = path.stat().st_size
                try:
                    said = "saved"
                    doc.Box.Length = 50 + share
                    doc.recompute()
                    try:
                        way(doc, path)
                    except Exception as exc:  # noqa: BLE001
                        said = str(exc).replace(str(folder), "...")
                finally:
                    kernel.CloseHandle(handle)
                held = length(path)
                check(f"{route}, held by a reader that shares {name}: old or new, whole",
                      (held == 50 + share) == (said == "saved") and old, f"{said}; holds {held:g}")
                if said != "saved":
                    check(f"{route}, shares {name}: the reason is right", "Another program holds it" in said, said)
                check(f"{route}, shares {name}: no temporary is left", not strays(path), strays(path))
            attempt(f"{route}, let go", doc, path, way, "saved")
            path.chmod(0o444)
            attempt(f"{route}, read-only file", doc, path, way, "refused", "The file is read-only")
            path.chmod(0o666)
            check(f"{route}, read-only file: no temporary is left", not strays(path), strays(path))

            subprocess.run(["icacls", str(folder), "/deny", "*S-1-1-0:(OI)(CI)(DE,DC)"], check=True, capture_output=True)
            try:
                try:
                    probe = folder / "probe.txt"
                    probe.write_text("x")
                    probe.unlink()
                    really = "may delete"
                except PermissionError:
                    really = "may write, not delete"
                check(f"{route}: the folder is as meant", really == "may write, not delete", really)
                backups = {p.name: p.read_bytes() for p in folder.glob("*.bak")}
                said = attempt(f"{route}, folder without the right to delete", doc, path, way, "saved")
                check(f"{route}, folder without the right to delete: the backups are as they were",
                      backups == {p.name: p.read_bytes() for p in folder.glob("*.bak")}, list(backups))
                check(f"{route}, folder without the right to delete: no false reason",
                      "Another program holds it" not in said, said)
                check(f"{route}, folder without the right to delete: no temporary is left", not strays(path), strays(path))
                check(f"{route}, folder without the right to delete: nor in the private folder",
                      not list(Path(doc.TransientDir).glob("Save.*")))
                share = Path("//localhost/" + str(path).replace(":", "$", 1))
                try:
                    there = share.is_file()
                except OSError:
                    there = False
                print(f"[INFO] the network share is {'there' if there else 'not there: not run'}")

                def under(name):
                    doc.FileName = str(name)
                    doc.Box.Length = 90
                    try:
                        way(doc, name)
                        return "saved"
                    except Exception as exc:  # noqa: BLE001
                        return str(exc)
                    finally:
                        doc.FileName, doc.Box.Length = str(path), 3

                second, third = folder / "Second.foamcad", share.with_name("Third.foamcad")
                said = under(second)
                check(f"{route}, folder without the right to delete: a new file too",
                      said == "saved" and length(second) == 90 and not strays(second), said)
                if there:
                    said = under(share)
                    check(f"{route}, the same over the network: refused, with the reason and the folder",
                          "You may not replace or delete files in the folder" in said and folder.name in said, said)
                    check(f"{route}, the same over the network: the old file, whole", length(path) == 3)
                    check(f"{route}, the same over the network: no temporary is left", not strays(path), strays(path))
                    said = under(third)
                    check(f"{route}, the same over the network: a new file is saved",
                          said == "saved" and length(third) == 90 and not strays(third), said)
            finally:
                subprocess.run(["icacls", str(folder), "/remove:d", "*S-1-1-0"], check=True, capture_output=True)
            attempt(f"{route}, the right given back", doc, path, way, "saved")
            FoamApp.closeDocument(doc.Name)
    preferences.RemBool("BackupPolicy")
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
