# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native crash-dump capture evidence (BUG-100), and a minidump stack reader.

FoamCAD.exe writes ``Diagnostics/crash-<pid>-<time>.dmp`` on an unhandled
native exception and on a heap-corruption fail-fast (``src/Main/MainGui.cpp``).
This runner proves it end to end without touching the user's profile or any
system setting:

    python Distribution/crash_dump_evidence.py [--out DIR]

launches FoamCAD.exe twice with a throw-away ``FOAMCAD_USER_HOME`` and
``Test/crash_dump_trigger.py`` (an unhandled access violation, then a real
heap double free), and for each crash checks that exactly one dump was
written, that fault.log names it, and that the dump's faulting stack can be
walked. ``--read DUMP`` prints the exception and faulting stack of any dump,
e.g. the next BUG-100 one -- no WinDbg needed, only the system dbghelp.dll.

Plain CPython (the pixi interpreter); Windows only.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE_ROOT = HERE.parent
REPO = MODULE_ROOT.parents[2]
EXE = REPO / "build" / "release" / "bin" / "FoamCAD.exe"
TRIGGER = MODULE_ROOT / "Test" / "crash_dump_trigger.py"
PIXI = REPO / ".pixi" / "envs" / "default"

EXCEPTION_STREAM, MODULE_LIST_STREAM, MEMORY_LIST_STREAM, THREAD_LIST_STREAM = 6, 4, 5, 3


# --------------------------------------------------------------------------
# Minidump file format (minidumpapiset.h), parsed directly
# --------------------------------------------------------------------------

class Minidump:
    def __init__(self, path):
        self.path = str(path)
        self.data = Path(path).read_bytes()
        signature, _version, count, rva = struct.unpack_from("<4sIII", self.data, 0)
        if signature != b"MDMP":
            raise ValueError("%s is not a minidump" % path)
        self.streams = {}
        for index in range(count):
            kind, size, where = struct.unpack_from("<III", self.data, rva + 12 * index)
            self.streams[kind] = (where, size)
        self.modules = self._modules()
        self.memory = self._memory()
        self.exception = self._exception()

    def _string(self, rva):
        (length,) = struct.unpack_from("<I", self.data, rva)
        return self.data[rva + 4:rva + 4 + length].decode("utf-16-le")

    def _modules(self):
        where, _ = self.streams.get(MODULE_LIST_STREAM, (0, 0))
        if not where:
            return []
        (count,) = struct.unpack_from("<I", self.data, where)
        modules = []
        for index in range(count):
            base, size, _sum, _stamp, name_rva = struct.unpack_from("<QIIII", self.data, where + 4 + 108 * index)
            modules.append((base, size, self._string(name_rva)))
        return modules

    def _memory(self):
        where, _ = self.streams.get(MEMORY_LIST_STREAM, (0, 0))
        if not where:
            return []
        (count,) = struct.unpack_from("<I", self.data, where)
        ranges = []
        for index in range(count):
            start, size, rva = struct.unpack_from("<QII", self.data, where + 4 + 16 * index)
            ranges.append((start, size, rva))
        return ranges

    def _exception(self):
        where, _ = self.streams.get(EXCEPTION_STREAM, (0, 0))
        if not where:
            return None
        thread, _pad, code, flags, _record, address = struct.unpack_from("<IIIIQQ", self.data, where)
        ctx_size, ctx_rva = struct.unpack_from("<II", self.data, where + 160)
        return {"thread": thread, "code": code, "flags": flags, "address": address,
                "context": self.data[ctx_rva:ctx_rva + ctx_size]}

    def module_at(self, address):
        for base, size, name in self.modules:
            if base <= address < base + size:
                return base, size, name
        return None

    def read(self, address, size):
        """Bytes at `address` from the dump, else from the module image on disk."""
        for start, length, rva in self.memory:
            if start <= address and address + size <= start + length:
                offset = rva + address - start
                return self.data[offset:offset + size]
        module = self.module_at(address)
        if module:
            return _image_bytes(module[2], address - module[0], size)
        return None


_IMAGES = {}


def _image_bytes(path, rva, size):
    """`size` bytes at `rva` of the PE file `path`, mapped by its section table."""
    if path not in _IMAGES:
        try:
            _IMAGES[path] = Path(path).read_bytes()
        except OSError:
            _IMAGES[path] = b""
    image = _IMAGES[path]
    if len(image) < 0x40:
        return None
    (pe,) = struct.unpack_from("<I", image, 0x3C)
    sections, optional = struct.unpack_from("<HxxxxxxxxxxxxH", image, pe + 6)
    table = pe + 24 + optional
    for index in range(sections):
        vsize, vaddr, rsize, raw = struct.unpack_from("<IIII", image, table + 40 * index + 8)
        if vaddr <= rva and rva + size <= vaddr + max(vsize, rsize):
            data = image[raw + rva - vaddr:raw + rva - vaddr + size]
            return data + b"\0" * (size - len(data))
    if rva + size <= struct.unpack_from("<I", image, pe + 24 + 60)[0]:  # headers
        return image[rva:rva + size]
    return None


# --------------------------------------------------------------------------
# Stack walk with the system dbghelp.dll (x64)
# --------------------------------------------------------------------------

class ADDRESS64(ctypes.Structure):
    _fields_ = [("Offset", ctypes.c_uint64), ("Segment", ctypes.c_uint16), ("Mode", ctypes.c_uint32)]


class STACKFRAME64(ctypes.Structure):
    _fields_ = [("AddrPC", ADDRESS64), ("AddrReturn", ADDRESS64), ("AddrFrame", ADDRESS64),
                ("AddrStack", ADDRESS64), ("AddrBStore", ADDRESS64), ("FuncTableEntry", ctypes.c_void_p),
                ("Params", ctypes.c_uint64 * 4), ("Far", wintypes.BOOL), ("Virtual", wintypes.BOOL),
                ("Reserved", ctypes.c_uint64 * 3), ("KdHelp", ctypes.c_ubyte * 512)]


class SYMBOL_INFOW(ctypes.Structure):
    _fields_ = [("SizeOfStruct", ctypes.c_uint32), ("TypeIndex", ctypes.c_uint32),
                ("Reserved", ctypes.c_uint64 * 2), ("Index", ctypes.c_uint32), ("Size", ctypes.c_uint32),
                ("ModBase", ctypes.c_uint64), ("Flags", ctypes.c_uint32), ("Value", ctypes.c_uint64),
                ("Address", ctypes.c_uint64), ("Register", ctypes.c_uint32), ("Scope", ctypes.c_uint32),
                ("Tag", ctypes.c_uint32), ("NameLen", ctypes.c_uint32), ("MaxNameLen", ctypes.c_uint32),
                ("Name", ctypes.c_wchar * 512)]


_READ = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, ctypes.c_uint64, ctypes.c_void_p,
                           wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
_TABLE = ctypes.WINFUNCTYPE(ctypes.c_void_p, wintypes.HANDLE, ctypes.c_uint64)
_BASE = ctypes.WINFUNCTYPE(ctypes.c_uint64, wintypes.HANDLE, ctypes.c_uint64)


def _runtime_function(dump, address):
    """The x64 RUNTIME_FUNCTION (12 bytes) covering `address`, from the image's .pdata.

    dbghelp's own SymFunctionTableAccess64 reads it from a live process; a
    dump reader has none, so the walk gets it from the module file on disk.
    """
    module = dump.module_at(address)
    if not module:
        return None
    base, _size, path = module
    header = _image_bytes(path, 0, 0x400)
    if not header:
        return None
    (pe,) = struct.unpack_from("<I", header, 0x3C)
    rva, size = struct.unpack_from("<II", header, pe + 24 + 112 + 8 * 3)  # IMAGE_DIRECTORY_ENTRY_EXCEPTION
    table = _image_bytes(path, rva, size) if size else None
    if not table:
        return None
    target, low, high = address - base, 0, size // 12 - 1
    while low <= high:
        middle = (low + high) // 2
        begin, end, _unwind = struct.unpack_from("<III", table, 12 * middle)
        if target < begin:
            high = middle - 1
        elif target >= end:
            low = middle + 1
        else:
            return table[12 * middle:12 * middle + 12]
    return None


def faulting_stack(dump, limit=64):
    """[(address, "module!symbol+0xoff")] of the faulting thread, innermost first."""
    if not dump.exception or len(dump.exception["context"]) < 0x100:
        return []
    dbghelp = ctypes.WinDLL(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "dbghelp.dll"))
    dbghelp.SymLoadModuleExW.restype = ctypes.c_uint64
    dbghelp.SymLoadModuleExW.argtypes = (wintypes.HANDLE, wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                         ctypes.c_uint64, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    dbghelp.SymFromAddrW.argtypes = (wintypes.HANDLE, ctypes.c_uint64, ctypes.POINTER(ctypes.c_uint64),
                                     ctypes.POINTER(SYMBOL_INFOW))
    process = wintypes.HANDLE(0x0BADF00D)  # a token, not a real process: all memory comes from the dump
    dbghelp.SymSetOptions(0x2 | 0x4 | 0x10 | 0x200 | 0x80000)  # undname, deferred, lines, fail-crit, no prompts
    # Local paths only: never the symbol server (no network from a crash reader).
    search = ";".join(sorted({os.path.dirname(name) for _b, _s, name in dump.modules}))
    if not dbghelp.SymInitializeW(process, search, False):
        return []
    try:
        for base, size, name in dump.modules:
            dbghelp.SymLoadModuleExW(process, None, name, None, base, size, None, 0)

        @_READ
        def read(_process, address, buffer, size, done):
            data = dump.read(address, size)
            if data is None:
                return False
            ctypes.memmove(buffer, data, len(data))
            done[0] = len(data)
            return True

        keep = []

        @_TABLE
        def function_table(_process, address):
            entry = _runtime_function(dump, address)
            if entry is None:
                return None
            keep.append(ctypes.create_string_buffer(entry, 12))
            return ctypes.addressof(keep[-1])

        @_BASE
        def module_base(_process, address):
            module = dump.module_at(address)
            return module[0] if module else 0

        raw = dump.exception["context"][:1232]
        holder = ctypes.create_string_buffer(len(raw) + 16)
        context = ctypes.addressof(holder) + (-ctypes.addressof(holder) % 16)
        ctypes.memmove(context, raw, len(raw))
        rsp, rbp = struct.unpack_from("<QQ", raw, 0x98)
        (rip,) = struct.unpack_from("<Q", raw, 0xF8)
        frame = STACKFRAME64()
        frame.AddrPC.Offset, frame.AddrPC.Mode = rip, 3
        frame.AddrFrame.Offset, frame.AddrFrame.Mode = rbp, 3
        frame.AddrStack.Offset, frame.AddrStack.Mode = rsp, 3
        frames = []
        for _ in range(limit):
            if not dbghelp.StackWalk64(0x8664, process, wintypes.HANDLE(1), ctypes.byref(frame),
                                       ctypes.c_void_p(context), read, function_table, module_base, None):
                break
            pc = frame.AddrPC.Offset
            if not pc:
                break
            frames.append((pc, _describe(dbghelp, process, dump, pc)))
        return frames
    finally:
        dbghelp.SymCleanup(process)


def _describe(dbghelp, process, dump, address):
    module = dump.module_at(address)
    where = os.path.basename(module[2]) if module else "?"
    symbol = SYMBOL_INFOW()
    symbol.SizeOfStruct = 88  # sizeof(SYMBOL_INFOW) in C, with its one-character Name
    symbol.MaxNameLen = 511
    displacement = ctypes.c_uint64(0)
    if dbghelp.SymFromAddrW(process, address, ctypes.byref(displacement), ctypes.byref(symbol)):
        return "%s!%s+0x%x" % (where, symbol.Name, displacement.value)
    if module:
        return "%s+0x%x" % (where, address - module[0])
    return "0x%x" % address


def describe_dump(path):
    dump = Minidump(path)
    exception = dump.exception or {}
    module = dump.module_at(exception.get("address", 0))
    stack = faulting_stack(dump)
    return {
        "dump": str(path),
        "bytes": len(dump.data),
        "modules": len(dump.modules),
        "exception_code": "0x%08X" % exception.get("code", 0),
        "exception_address": "0x%x" % exception.get("address", 0),
        "faulting_module": os.path.basename(module[2]) if module else "",
        "thread": exception.get("thread", 0),
        "stack": ["%016x %s" % frame for frame in stack],
    }


# --------------------------------------------------------------------------
# Crash a FoamCAD.exe we launched ourselves, in a throw-away profile
# --------------------------------------------------------------------------

def _environment(home):
    env = dict(os.environ)
    path = [str(PIXI), str(PIXI / "Library" / "bin"), str(PIXI / "Scripts"), str(PIXI / "DLLs"),
            str(PIXI / "Library" / "mingw-w64" / "bin")]
    env["PATH"] = os.pathsep.join(path + [env.get("PATH", "")])
    env["PYTHONHOME"] = str(PIXI)
    env["PYTHONNOUSERSITE"] = "1"
    env["QT_PLUGIN_PATH"] = str(PIXI / "Library" / "lib" / "qt6" / "plugins")
    env["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(PIXI / "Library" / "lib" / "qt6" / "plugins" / "platforms")
    env["FOAMCAD_USER_HOME"] = str(home)
    return env


# What each deliberate crash must show: exception code and a frame that proves
# the stack is the crash site, not the handler.
EXPECT = {
    "av": (0xC0000005, ("ucrtbase.dll!strlen",)),
    "heap": (0xC0000374, ("ntdll.dll!RtlFreeHeap", "_ctypes.pyd")),
    # BUG-1632: abort() / std::terminate() fail fast with 0xC0000409 after the CRT's SIGABRT handler ran
    "abort": (0xC0000409, ("ucrtbase.dll!abort",)),
    "terminate": (0xC0000409, ("ucrtbase.dll!abort",)),
    # BUG-2070: the AV above while another thread holds the process heap lock (a fault inside malloc)
    "heaplock": (0xC0000005, ("kernel32.dll!BaseThreadInitThunk",)),  # the faulting code is a bare stub
}


def run_crash(mode, root, timeout=240):
    home = Path(root) / ("home_" + mode)
    home.mkdir(parents=True, exist_ok=True)
    env = _environment(home)
    env["FOAMCAD_CRASH_MODE"] = mode
    started = time.time()
    try:
        proc = subprocess.run([str(EXE), str(TRIGGER)], env=env, capture_output=True, timeout=timeout)
        code = proc.returncode & 0xFFFFFFFF
    except subprocess.TimeoutExpired:
        code = None  # subprocess.run has already terminated the child it launched
    diagnostics = home / "Diagnostics"
    dumps = sorted(diagnostics.glob("crash-*.dmp"))
    log = (diagnostics / "fault.log").read_text("utf-8", "replace") if (diagnostics / "fault.log").exists() else ""
    record = {"mode": mode, "exit_code": None if code is None else "0x%08X" % code,
              "seconds": round(time.time() - started, 1), "dumps": [str(p) for p in dumps],
              "fault_log_lines": [line for line in log.splitlines() if line.startswith("*** FoamCAD")]}
    if len(dumps) == 1:
        record.update(describe_dump(dumps[0]))
    return record


def check(record):
    code, frames = EXPECT[record["mode"]]
    stack = " ".join(record.get("stack", []))
    results = [
        ("process died of the crash", record["exit_code"] is not None and record["exit_code"] != "0x00000000"),
        ("exactly one dump written", len(record["dumps"]) == 1),
        ("exactly one native crash log entry", len(record["fault_log_lines"]) == 1),
        ("fault.log names the dump", any("minidump written" in line and record["dumps"]
                                         and os.path.basename(record["dumps"][0]) in line
                                         for line in record["fault_log_lines"])),
        ("dump exception code 0x%08X" % code, record.get("exception_code") == "0x%08X" % code),
        ("faulting stack shows %s" % " / ".join(frames), all(f in stack for f in frames)),
    ]
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--read", metavar="DUMP", help="print the exception and faulting stack of a dump")
    parser.add_argument("--out", help="evidence folder (default: a new temp folder)")
    parser.add_argument("--timeout", type=int, default=240, help="seconds before a crashed-but-hung FoamCAD.exe is killed")
    parser.add_argument("--mode", choices=sorted(EXPECT), action="append", help="crash mode(s) to run")
    args = parser.parse_args(argv)
    if args.read:
        print(json.dumps(describe_dump(args.read), indent=2))
        return 0
    root = Path(args.out or tempfile.mkdtemp(prefix="foamcad-crashdump-"))
    root.mkdir(parents=True, exist_ok=True)
    records, failures = [], 0
    for mode in args.mode or sorted(EXPECT):
        record = run_crash(mode, root, args.timeout)
        record["checks"] = []
        for name, ok in check(record):
            print("[%s] %s: %s" % ("PASS" if ok else "FAIL", mode, name))
            record["checks"].append({"check": name, "ok": ok})
            failures += not ok
        records.append(record)
    (root / "crash_dump_evidence.json").write_text(json.dumps(records, indent=2), "utf-8")
    print(json.dumps(records, indent=2))
    print("evidence: %s" % (root / "crash_dump_evidence.json"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
