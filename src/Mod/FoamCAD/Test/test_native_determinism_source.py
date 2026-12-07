# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2192/2239/2193 source guards (plain CPython; the behaviour is checked natively, see the register rows)."""
import os
import unittest

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")


def _read(*parts):
    with open(os.path.join(SRC, *parts), encoding="utf-8", errors="replace") as handle:
        return handle.read()


class NativeSourceGuards(unittest.TestCase):
    def test_duplicate_element_suffix_is_not_random(self):
        text = _read("App", "ElementMap.cpp")
        self.assertNotIn("random_device", text)
        self.assertNotIn("mt19937", text)

    def test_string_hasher_tables_are_locked(self):
        text = _read("App", "StringHasher.cpp")
        self.assertIn("recursive_mutex Mutex", text)
        # every public entry that reads or writes the tables takes the lock
        self.assertGreaterEqual(text.count("std::lock_guard<std::recursive_mutex> lock(_hashes->Mutex)"), 20)
        self.assertIn("lock(_hasher->_hashes->Mutex)", text)   # the StringID destructor erases from the table


if __name__ == "__main__":
    unittest.main()
