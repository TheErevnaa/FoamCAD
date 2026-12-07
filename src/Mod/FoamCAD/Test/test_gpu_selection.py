# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-078: FoamCAD.exe must ask hybrid-GPU drivers for the discrete GPU.

The NVIDIA Optimus and AMD PowerXpress drivers read these two exports only from
the executable. With them the viewport runs on the discrete GPU when one is
present and enabled; without one the driver keeps the integrated GPU, so the
exports never stop FoamCAD starting. Without the exports a laptop renders on
the integrated GPU even when a discrete one is idle beside it.
"""
import struct
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _layout import build_bin  # noqa: E402

SRC = Path(__file__).resolve().parents[3]
MAIN_GUI = SRC / "Main" / "MainGui.cpp"
EXPORTS = ("NvOptimusEnablement", "AmdPowerXpressRequestHighPerformance")


def pe_exports(path):
    """Names in a PE file's export table."""
    data = path.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    sections = struct.unpack_from("<H", data, pe + 6)[0]
    optional_size = struct.unpack_from("<H", data, pe + 20)[0]
    optional = pe + 24
    magic = struct.unpack_from("<H", data, optional)[0]
    export_rva = struct.unpack_from("<I", data, optional + (112 if magic == 0x20B else 96))[0]
    if not export_rva:
        return []
    table = []
    for i in range(sections):
        header = optional + optional_size + 40 * i
        vsize, va, rsize, raw = struct.unpack_from("<IIII", data, header + 8)
        table.append((va, max(vsize, rsize), raw))

    def offset(rva):
        for va, size, raw in table:
            if va <= rva < va + size:
                return rva - va + raw
        raise ValueError(rva)

    directory = offset(export_rva)
    count = struct.unpack_from("<I", data, directory + 24)[0]
    names = offset(struct.unpack_from("<I", data, directory + 32)[0])
    result = []
    for i in range(count):
        start = offset(struct.unpack_from("<I", data, names + 4 * i)[0])
        result.append(data[start:data.index(b"\0", start)].decode())
    return result


class GpuSelection(unittest.TestCase):
    def test_the_launcher_source_exports_both_hints(self):
        if not MAIN_GUI.exists():
            self.skipTest("FoamCAD Main sources are not in this tree")
        source = MAIN_GUI.read_text(encoding="utf-8")
        self.assertIn("__declspec(dllexport) unsigned long NvOptimusEnablement = 1;", source)
        self.assertIn("__declspec(dllexport) int AmdPowerXpressRequestHighPerformance = 1;", source)

    def test_the_built_executable_exports_both_hints(self):
        exe = build_bin() / "FoamCAD.exe"  # BUG-239: FOAMCAD_BUILD_DIR names a build elsewhere
        if not exe.exists():
            self.skipTest("no FoamCAD.exe at %s; set FOAMCAD_BUILD_DIR to the build tree" % exe.parent)
        names = pe_exports(exe)
        for name in EXPORTS:
            self.assertIn(name, names, "%s does not export %s" % (exe, name))


if __name__ == "__main__":
    unittest.main()
