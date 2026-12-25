# SPDX-License-Identifier: LGPL-2.1-or-later
"""Windows process-heap block counter for native-retention regression tests (BUG-670).

`live_blocks()` is the number of busy blocks on the default process heap after a gc pass; a retained native
object shows up as a per-call increase that survives warm-up. Returns None off Windows.
"""
import contextlib
import gc
import sys
import time

if sys.platform != "win32":  # pragma: no cover
    def live_blocks():
        return None
else:
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    class _Block(ctypes.Structure):
        _fields_ = [("hMem", wintypes.HANDLE), ("dw", wintypes.DWORD * 3)]
    class _Region(ctypes.Structure):
        _fields_ = [("dwCommittedSize", wintypes.DWORD), ("dwUnCommittedSize", wintypes.DWORD), ("lpFirstBlock", ctypes.c_void_p), ("lpLastBlock", ctypes.c_void_p)]
    class _U(ctypes.Union):
        _fields_ = [("Block", _Block), ("Region", _Region)]
    class PHE(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("lpData", ctypes.c_void_p), ("cbData", wintypes.DWORD), ("cbOverhead", ctypes.c_ubyte), ("iRegionIndex", ctypes.c_ubyte), ("wFlags", wintypes.WORD), ("u", _U)]
    k.HeapWalk.argtypes = [wintypes.HANDLE, ctypes.POINTER(PHE)]
    k.HeapLock.argtypes = [wintypes.HANDLE]; k.HeapUnlock.argtypes = [wintypes.HANDLE]
    # The walk holds a heap's lock across many calls. Through WinDLL each call drops the GIL, so another Python
    # thread (the fault-log watcher) could take the GIL and then wait in malloc for the locked heap, while this
    # thread waits for the GIL: a deadlock seen in a q19 run. PyDLL keeps the GIL in the calls, `no_switch` between them.
    _held = ctypes.PyDLL("kernel32")
    for _name in ("HeapLock", "HeapWalk", "HeapUnlock"):
        _fn = getattr(_held, _name)
        _fn.argtypes, _fn.restype = getattr(k, _name).argtypes, wintypes.BOOL
    k = _held
    k.GetProcessHeaps.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    @contextlib.contextmanager
    def no_switch():
        """BUG-5105: no other Python thread runs in here, unless this one sleeps or waits. For a walk under a heap's lock.

        A thread waiting for the GIL asks for it after the switch interval; the pause lets those already waiting have
        their turn, so that the next to ask does so after a minute, which no walk takes."""
        interval = sys.getswitchinterval()
        sys.setswitchinterval(60)
        try:
            time.sleep(0.05)
            yield
        finally:
            sys.setswitchinterval(interval)
    def heaps():
        with no_switch():
            return _heaps()
    def _heaps():
        arr = (wintypes.HANDLE * 256)()
        n = k.GetProcessHeaps(256, arr)
        out = []
        for i in range(n):
            h = arr[i]
            busy = free = 0; nb = 0; big = 0
            e = PHE(); e.lpData = None
            if not k.HeapLock(h): continue
            try:
                while k.HeapWalk(h, ctypes.byref(e)):
                    if e.wFlags & 0x4:  # PROCESS_HEAP_ENTRY_BUSY
                        busy += e.cbData; nb += 1
                    elif not (e.wFlags & 0x1 or e.wFlags & 0x2):  # not region / uncommitted range
                        free += e.cbData
            finally:
                k.HeapUnlock(h)
            out.append((i, busy // 1048576, free // 1048576, nb))
        return out
    class MBI(ctypes.Structure):
        _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p), ("AllocationProtect", wintypes.DWORD), ("pad", wintypes.DWORD), ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD), ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD), ("pad2", wintypes.DWORD)]
    k.VirtualQuery.argtypes = [ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
    def regions():
        """committed private bytes by type: image/mapped/private, in MiB; write_combined is the part of private with
        PAGE_WRITECOMBINE, which in this process only the GPU driver allocates (BUG-4506)"""
        addr = 0; tot = {"private": 0, "image": 0, "mapped": 0, "write_combined": 0}
        m = MBI()
        while k.VirtualQuery(ctypes.c_void_p(addr), ctypes.byref(m), ctypes.sizeof(m)):
            if m.State == 0x1000:
                kind = {0x20000: "private", 0x1000000: "image", 0x40000: "mapped"}.get(m.Type, "private")
                tot[kind] += m.RegionSize
                if kind == "private" and m.Protect & 0x400:
                    tot["write_combined"] += m.RegionSize
            addr = (m.BaseAddress or 0) + m.RegionSize
            if addr >= 1 << 47: break
        return {a: b // 1048576 for a, b in tot.items()}

    def live_blocks():
        gc.collect()
        return heaps()[0][3]
