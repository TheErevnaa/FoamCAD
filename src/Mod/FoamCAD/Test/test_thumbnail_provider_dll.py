# SPDX-License-Identifier: LGPL-2.1-or-later
"""The built Explorer thumbnail handler (bin/FoamCADThumbnail.dll, BUG-4568) shows a thumbnail for a plain and an
encrypted .foamcad, and none for an encrypted file that was changed.

The DLL is driven in-process through its COM entry points (DllGetClassObject -> IClassFactory ->
IInitializeWithFile -> IThumbnailProvider), with plain ctypes, so nothing is registered on the machine.
Windows only; skipped when the DLL is not built.
"""

from __future__ import annotations

import ctypes
import io
import os
import struct
import sys
import tempfile
import unittest
import uuid
import zipfile
import zlib
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOD = HERE.parent
sys.path.insert(0, str(MOD))

CLSID_PROVIDER = "{4BBBEAB5-BE00-41f4-A209-FE838660B9B1}"
IID_ICLASSFACTORY = "{00000001-0000-0000-C000-000000000046}"
IID_IINITIALIZEWITHFILE = "{b7d14566-0509-4cce-a71f-0a554233bd9b}"
IID_ITHUMBNAILPROVIDER = "{e357fccd-a995-4576-b01f-234630154e96}"


def _dll_path() -> Path | None:
    roots = [os.environ.get("FOAMCAD_BUILD_DIR"), str(MOD.parents[2] / "build" / "release"), str(MOD.parents[1])]
    for root in filter(None, roots):
        for cand in (Path(root) / "bin" / "FoamCADThumbnail.dll", Path(root) / "FoamCADThumbnail.dll"):
            if cand.is_file():
                return cand
    return None


def _guid(text: str):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _png(width=8, height=8) -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes([200, 60, 30]) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _plain_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Document.xml", "<?xml version='1.0' encoding='utf-8'?><Document SchemaVersion='4'/>")
        z.writestr("thumbnails/Thumbnail.png", _png())
    return buf.getvalue()


def _call(ptr, index, restype, *argtypes):
    vtbl = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])


@unittest.skipUnless(sys.platform == "win32", "Windows Explorer handler")
class TestThumbnailProviderDll(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = _dll_path()
        if path is None:
            raise unittest.SkipTest("FoamCADThumbnail.dll is not built; set FOAMCAD_BUILD_DIR to the build tree")
        ctypes.windll.ole32.CoInitialize(None)
        cls.dll = ctypes.WinDLL(str(path))
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _thumbnail(self, data: bytes, name: str) -> bool:
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as handle:
            handle.write(data)
        factory = ctypes.c_void_p()
        hr = self.dll.DllGetClassObject(ctypes.byref(_guid(CLSID_PROVIDER)), ctypes.byref(_guid(IID_ICLASSFACTORY)),
                                        ctypes.byref(factory))
        self.assertEqual(hr & 0xFFFFFFFF, 0, "DllGetClassObject")
        init = ctypes.c_void_p()
        hr = _call(factory, 3, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            factory, None, ctypes.byref(_guid(IID_IINITIALIZEWITHFILE)), ctypes.byref(init))
        self.assertEqual(hr & 0xFFFFFFFF, 0, "CreateInstance")
        hr = _call(init, 3, ctypes.c_long, wintypes.LPCWSTR, wintypes.DWORD)(init, path, 0)
        self.assertEqual(hr & 0xFFFFFFFF, 0, "IInitializeWithFile::Initialize")
        prov = ctypes.c_void_p()
        hr = _call(init, 0, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(
            init, ctypes.byref(_guid(IID_ITHUMBNAILPROVIDER)), ctypes.byref(prov))
        self.assertEqual(hr & 0xFFFFFFFF, 0, "QueryInterface IThumbnailProvider")
        hbmp, alpha = ctypes.c_void_p(), ctypes.c_int()
        hr = _call(prov, 3, ctypes.c_long, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p)(
            prov, 64, ctypes.byref(hbmp), ctypes.byref(alpha))
        shown = (hr & 0xFFFFFFFF) == 0 and bool(hbmp.value)
        if hbmp.value:
            ctypes.windll.gdi32.DeleteObject(hbmp)
        for ptr in (prov, init, factory):
            _call(ptr, 2, ctypes.c_ulong)(ptr)
        return shown

    def _sealed(self) -> bytes:
        from foamcad.publish import foammesh_container  # noqa: PLC0415
        return foammesh_container.seal(_plain_zip())

    def test_plain_file_shows_thumbnail(self):
        self.assertTrue(self._thumbnail(_plain_zip(), "plain.foamcad"))

    def test_sealed_file_shows_thumbnail(self):
        self.assertTrue(self._thumbnail(self._sealed(), "sealed.foamcad"))

    def test_changed_sealed_file_shows_none(self):
        data = bytearray(self._sealed())
        data[40] ^= 0x01
        self.assertFalse(self._thumbnail(bytes(data), "changed.foamcad"))


if __name__ == "__main__":
    unittest.main()
