# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4450: every GUI start logs "Windows fatal exception: code 0xc0000139" (entry point not found) at the
`import _hashlib` in hashlib.py and hmac.py; hashlib then runs without OpenSSL (no pbkdf2_hmac / scrypt).

Headless FoamCADCmd imports _hashlib cleanly (lead PC and ERE-3). The GUI differs: FoamCADGui.dll links
Qt6Network.dll, which imports libcrypto-3-x64.dll at process start through the ordinary DLL search, so whichever
libcrypto-3-x64.dll that search finds first is the one _hashlib.pyd binds to by name later. Loading Git for
Windows' libcrypto-3-x64.dll before `import _hashlib` reproduces the exact fault and ImportError in the runtime's
own Python. This check names the libcrypto/libssl modules the GUI process holds, and FAILs when _hashlib is
unavailable or a libcrypto/libssl is not the runtime's own: loaded from outside its Library/bin and not a
byte-identical copy staged beside the executable (the fix: src/Main/CMakeLists.txt stages them there, and the exe
folder is searched first). Run alone:

    python Distribution/gui_evidence.py --script Test/bug4450_crypto_load_gui_check.py
"""
import os
import sys

FAILED = []


def check(label, condition, detail=""):
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (": %s" % detail) if detail else ""), flush=True)
    if not condition:
        FAILED.append(label)


def loaded_modules():
    """Full paths of every module loaded in this process (Windows); [] elsewhere."""
    if sys.platform != "win32":
        return []
    import ctypes
    import ctypes.wintypes as w
    kernel, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    kernel.GetCurrentProcess.restype = w.HANDLE
    psapi.EnumProcessModules.argtypes = [w.HANDLE, ctypes.POINTER(ctypes.c_void_p), w.DWORD, ctypes.POINTER(w.DWORD)]
    psapi.GetModuleFileNameExW.argtypes = [w.HANDLE, ctypes.c_void_p, w.LPWSTR, w.DWORD]
    handle, modules, need = kernel.GetCurrentProcess(), (ctypes.c_void_p * 8192)(), w.DWORD()
    psapi.EnumProcessModules(handle, modules, ctypes.sizeof(modules), ctypes.byref(need))
    out = []
    for index in range(min(8192, need.value // ctypes.sizeof(ctypes.c_void_p))):
        buffer = ctypes.create_unicode_buffer(1024)
        psapi.GetModuleFileNameExW(handle, modules[index], buffer, 1024)
        out.append(buffer.value)
    return out


def crypto_modules(paths):
    return [p for p in paths if os.path.basename(p).lower().startswith(("libcrypto", "libssl"))]


def same_bytes(left, right):
    import filecmp
    try:
        return filecmp.cmp(left, right, shallow=False)
    except OSError:
        return False


def runtime_bin_of(prefix, exe_dir, is_dir=os.path.isdir):
    """The folder of the runtime's own DLLs: Library/bin of the pixi environment. The installed program has none: its
    Python, _hashlib and OpenSSL lie in the executable's folder, and that one is meant then."""
    library = os.path.join(prefix, "Library", "bin")
    return library if is_dir(library) or not exe_dir else exe_dir


def foreign(paths, runtime_bin, exe_dir=None, same=same_bytes):
    """The OpenSSL modules that are not the runtime's own: loaded from outside its Library/bin and not a
    byte-identical copy of the runtime's file staged in the executable's folder (BUG-4450)."""
    home = os.path.normcase(os.path.normpath(runtime_bin))
    beside = os.path.normcase(os.path.normpath(exe_dir)) if exe_dir else None
    out = []
    for path in crypto_modules(paths):
        folder = os.path.normcase(os.path.dirname(os.path.normpath(path)))
        if folder == home:
            continue
        if folder == beside and same(path, os.path.join(runtime_bin, os.path.basename(path))):
            continue
        out.append(path)
    return out


def main():
    paths = loaded_modules()
    runtime_bin = runtime_bin_of(sys.base_prefix, os.path.dirname(paths[0]) if paths else None)
    print("CRYPTO modules in the GUI process: %s (executable folder: %s)" % (
        crypto_modules(paths), os.path.dirname(paths[0]) if paths else None), flush=True)
    print("CRYPTO the runtime's own folder: %s; PATH head: %s" % (
        runtime_bin, os.environ.get("PATH", "").split(os.pathsep)[:8]), flush=True)
    error = None
    try:
        import _hashlib  # noqa: F401
    except ImportError as exc:
        error = exc
    import hashlib
    check("_hashlib (OpenSSL) imports in the GUI", error is None, repr(error) if error else "")
    check("hashlib uses OpenSSL (pbkdf2_hmac present)", hasattr(hashlib, "pbkdf2_hmac"))
    exe_dir = os.path.dirname(paths[0]) if paths else None  # EnumProcessModules lists the executable first
    strays = foreign(paths, runtime_bin, exe_dir)
    check("every libcrypto/libssl is the runtime's own (from %s, or an identical copy beside the exe)" % runtime_bin,
          not strays, strays)


if __name__ in ("__main__", "bug4450_crypto_load_gui_check"):
    main()
    print("BUG-4450 CRYPTO LOAD: %s" % ("FAIL %s" % FAILED if FAILED else "PASS"), flush=True)
    sys.exit(1 if FAILED else 0)
