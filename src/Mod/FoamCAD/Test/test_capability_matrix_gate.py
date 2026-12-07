# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-410: one bad matrix row must not take the whole matrix down, and must be caught pre-commit."""
import csv
import tempfile
import unittest
from pathlib import Path

from foamcad.capability import CapabilityRegistry
from foamcad.capability.registry import RegistryError, default_matrix_path, validate_matrix


def _write(rows, directory):
    source = default_matrix_path()
    with source.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        names = reader.fieldnames
        base = [next(reader), next(reader)]
    out = Path(directory) / "matrix.csv"
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=names)
        writer.writeheader()
        for row in base:
            writer.writerow(row)
        for row in rows:
            writer.writerow(dict(base[0], **row))
    return out, base


class MatrixGate(unittest.TestCase):
    def test_shipped_matrix_has_no_invalid_row(self):
        # The pre-commit gate: an invalid enum fails here, in the unit suite, not in every session.
        self.assertEqual(validate_matrix(default_matrix_path()), [])
        self.assertEqual(CapabilityRegistry.from_csv().rejected, {})

    def test_a_bad_row_is_rejected_alone_and_named(self):
        with tempfile.TemporaryDirectory() as directory:
            path, base = _write([{"operation_id": "X.BAD", "gui": "optional"}], directory)
            registry = CapabilityRegistry.from_csv(path)
        self.assertEqual(len(registry), 2)
        self.assertIn("X.BAD", registry.rejected)
        self.assertIn("gui", registry.rejected["X.BAD"])
        with self.assertRaises(RegistryError) as ctx:
            registry.get("X.BAD")
        self.assertIn("invalid", str(ctx.exception))
        self.assertIn("gui", str(ctx.exception))

    def test_strict_load_still_raises(self):
        with tempfile.TemporaryDirectory() as directory:
            path, _ = _write([{"operation_id": "X.BAD", "gui": "optional"}], directory)
            with self.assertRaises(RegistryError):
                CapabilityRegistry.from_csv(path, strict=True)

    def test_validate_matrix_lists_every_problem(self):
        with tempfile.TemporaryDirectory() as directory:
            path, _ = _write([{"operation_id": "X.BAD", "gui": "optional"},
                              {"operation_id": "X.BAD2", "headless": "maybe"}], directory)
            problems = validate_matrix(path)
        self.assertEqual(len(problems), 2)

    def test_all_rows_bad_is_still_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "m.csv"
            source = default_matrix_path().read_text(encoding="utf-8").splitlines()
            path.write_text("\n".join(source[:1]) + "\n", encoding="utf-8")
            with self.assertRaises(RegistryError):
                CapabilityRegistry.from_csv(path)


if __name__ == "__main__":
    unittest.main()
