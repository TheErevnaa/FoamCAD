# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q22 / UX-8: running an installed build writes __pycache__/*.pyc into its own tree (the embedded
Python ignores PYTHONDONTWRITEBYTECODE); that must not make the install fail verification, while a
real stray file still must."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("q22_lifecycle_windows", MODULE / "Distribution" / "lifecycle_windows.py")
lifecycle = importlib.util.module_from_spec(SPEC)
import sys; sys.modules[SPEC.name] = lifecycle  # test-hygiene-ok: registers the real module it has just loaded from its file under a private name, as an import would
SPEC.loader.exec_module(lifecycle)


def make_bundle(root: Path) -> Path:
    bundle = root / "bundle"
    (bundle / "Mod").mkdir(parents=True)
    data = b"print('x')\n"
    (bundle / "Mod" / "m.py").write_bytes(data)
    manifest = {"product": "FoamCAD", "version": "1.0.0",
                "files": [{"path": "Mod/m.py", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}
    (bundle / "bundle-manifest.json").write_text(json.dumps(manifest), "utf-8")
    return bundle


class BytecodeCacheTests(unittest.TestCase):
    def test_bytecode_cache_written_by_running_the_build_is_not_untracked(self):
        with tempfile.TemporaryDirectory() as temporary:
            bundle = make_bundle(Path(temporary))
            cache = bundle / "Mod" / "__pycache__"
            cache.mkdir()
            (cache / "m.cpython-311.pyc").write_bytes(b"\x00pyc")
            self.assertEqual(lifecycle.verify_bundle(bundle).version, "1.0.0")

    def test_other_untracked_files_are_still_rejected(self):
        for relative in ("Mod/evil.py", "Mod/__pycache__/payload.dll", "Mod/m.pyc"):
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as temporary:
                bundle = make_bundle(Path(temporary))
                target = bundle / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"x")
                with self.assertRaises(lifecycle.LifecycleError):
                    lifecycle.verify_bundle(bundle)


if __name__ == "__main__":
    unittest.main()
