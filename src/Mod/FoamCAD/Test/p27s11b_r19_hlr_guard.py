# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4446 helper: TKHLR.dll's malloc import, and a guard allocator that ends each block on a no-access page.

OCCT's HLR (HLRBRep_Data's edge-pair rejection table, TKHLR.dll+0x219e0 in OCCT 8.0.1) reads one int
past a full row of its malloc'd table. With the normal heap that read only faults when the block happens
to end on the last byte of a committed page (R27: once, on TechDraw's drawing thread). `Guard` replaces
TKHLR's malloc/free imports in this process with a ctypes allocator that ends every block exactly where
a no-access page starts, so the stray read faults every time; `pad` adds bytes after the block, which
models Part's padded malloc (AppPart.cpp padHlrMalloc). Windows only; this process only.
"""

import ctypes
from ctypes import wintypes

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.GetModuleHandleW.restype = ctypes.c_void_p
k32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
k32.VirtualAlloc.restype = ctypes.c_void_p
k32.VirtualAlloc.argtypes = (ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD)
k32.VirtualFree.restype = wintypes.BOOL
k32.VirtualFree.argtypes = (ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD)
k32.VirtualProtect.restype = wintypes.BOOL
k32.VirtualProtect.argtypes = (ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
k32.GetModuleHandleExW.restype = wintypes.BOOL
k32.GetModuleHandleExW.argtypes = (wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
k32.GetModuleFileNameW.restype = wintypes.DWORD
k32.GetModuleFileNameW.argtypes = (ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD)

PAGE = 4096
MEM_COMMIT, MEM_RESERVE, MEM_RELEASE = 0x1000, 0x2000, 0x8000
PAGE_READWRITE, PAGE_NOACCESS = 0x04, 0x01

MALLOC = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_size_t)
FREE = ctypes.CFUNCTYPE(None, ctypes.c_void_p)


def _u32(addr):
    return ctypes.c_uint32.from_address(addr).value


def iat_slots(module, dll_prefix, names):
    """{name: address of the IAT slot} for `names` imported by `module` from a DLL starting with `dll_prefix`."""
    base = k32.GetModuleHandleW(module)
    if not base:
        raise RuntimeError("%s is not loaded" % module)
    nt = base + _u32(base + 0x3C)
    imports_rva = _u32(nt + 24 + 112 + 8)  # OptionalHeader64.DataDirectory[1].VirtualAddress
    found = {}
    desc = base + imports_rva
    while True:
        oft, _ts, _fc, name_rva, ft = (_u32(desc + 4 * i) for i in range(5))
        if not name_rva:
            break
        dll = ctypes.string_at(base + name_rva).decode("ascii").lower()
        if dll.startswith(dll_prefix):
            i = 0
            while True:
                entry = ctypes.c_uint64.from_address(base + oft + 8 * i).value
                if not entry:
                    break
                if not entry >> 63:
                    fname = ctypes.string_at(base + entry + 2).decode("ascii")
                    if fname in names:
                        found[fname] = base + ft + 8 * i
                i += 1
        desc += 20
    return base, found


def module_of(address):
    """The file name of the module containing `address`, or ''."""
    handle = ctypes.c_void_p()
    if not k32.GetModuleHandleExW(0x4 | 0x2, ctypes.c_void_p(address), ctypes.byref(handle)):
        return ""
    name = ctypes.create_unicode_buffer(520)
    k32.GetModuleFileNameW(handle, name, 520)
    return name.value.rsplit("\\", 1)[-1]


def malloc_slot(module="TKHLR.dll"):
    """(address of `module`'s malloc import slot, the function it points at now)."""
    _base, slots = iat_slots(module, "api-ms-win-crt-heap", {"malloc"})
    slot = slots["malloc"]
    return slot, ctypes.c_uint64.from_address(slot).value


def write_slot(slot, value):
    old = wintypes.DWORD()
    if not k32.VirtualProtect(slot, 8, PAGE_READWRITE, ctypes.byref(old)):
        raise ctypes.WinError(ctypes.get_last_error())
    ctypes.c_uint64.from_address(slot).value = value
    k32.VirtualProtect(slot, 8, old.value, ctypes.byref(old))


class Guard:
    def __init__(self, module="TKHLR.dll", pad=0, limit=200000):
        self.module, self.pad, self.limit = module, pad, limit
        self.base, slots = iat_slots(module, "api-ms-win-crt-heap", {"malloc", "free"})
        self.malloc_slot, self.free_slot = slots["malloc"], slots["free"]
        self.orig_malloc_addr = ctypes.c_uint64.from_address(self.malloc_slot).value
        self.orig_free_addr = ctypes.c_uint64.from_address(self.free_slot).value
        self.orig_malloc = MALLOC(self.orig_malloc_addr)
        self.orig_free = FREE(self.orig_free_addr)
        self.blocks = {}
        self.guarded = self.passed = self.peak = 0
        self._m = MALLOC(self._malloc)
        self._f = FREE(self._free)

    def _malloc(self, size):
        if size == 0 or (size + self.pad) % 16 or len(self.blocks) >= self.limit:
            self.passed += 1
            return self.orig_malloc(size)
        need = size + self.pad
        pages = (need + PAGE - 1) // PAGE
        region = k32.VirtualAlloc(None, (pages + 1) * PAGE, MEM_RESERVE, PAGE_NOACCESS)
        if not region or not k32.VirtualAlloc(region, pages * PAGE, MEM_COMMIT, PAGE_READWRITE):
            return self.orig_malloc(size)
        ptr = region + pages * PAGE - need  # the block (plus pad) ends where the no-access page starts
        self.blocks[ptr] = region
        self.guarded += 1
        self.peak = max(self.peak, len(self.blocks))
        return ptr

    def _free(self, ptr):
        region = self.blocks.pop(ptr, None) if ptr else None
        if region:
            k32.VirtualFree(region, 0, MEM_RELEASE)
        else:
            self.orig_free(ptr)

    def install(self):
        write_slot(self.malloc_slot, ctypes.cast(self._m, ctypes.c_void_p).value)
        write_slot(self.free_slot, ctypes.cast(self._f, ctypes.c_void_p).value)

    def uninstall(self):
        """Restore malloc; free stays hooked while guarded blocks are alive (they are not heap blocks)."""
        write_slot(self.malloc_slot, self.orig_malloc_addr)
        if not self.blocks:
            write_slot(self.free_slot, self.orig_free_addr)
