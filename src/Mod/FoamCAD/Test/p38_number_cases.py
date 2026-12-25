# SPDX-License-Identifier: LGPL-2.1-or-later
"""How a typed number is read (PLAN-038, F-14-1): the one table for src/Gui/NumberText.cpp and foamcad/cad/number_text.py.

Each case: format of the numbers, language of the window, typed text, the only number it may give; None is refused.
"""
import math

US, DE, CH, FR, IN = "en_US", "de_DE", "de_CH", "fr_FR", "en_IN"

CASES = [
    (US, US, "2,5", 2.5),
    (US, US, "12,5", 12.5),
    (US, US, "-2,5", -2.5),
    (US, US, "0,125", 0.125),
    (US, US, ",5", 0.5),
    (US, US, "1234,567", 1234.567),
    (US, US, "1,234", 1234.0),
    (US, US, "1.234", 1.234),
    (US, US, "1,234.5", 1234.5),
    (US, US, "1.234,5", 1234.5),
    (US, US, "1,234,567", 1234567.0),
    (US, US, "1,2,3", None),
    (US, US, "1,23.4", None),
    (US, US, "1.2.3", None),
    (IN, US, "1,23,456", 123456.0),
    (IN, US, "2,5", 2.5),
    (DE, DE, "2.5", 2.5),
    (DE, DE, "2,5", 2.5),
    (DE, DE, "1.234", 1234.0),
    (DE, DE, "1,234", 1.234),
    (DE, DE, "1,234.5", 1234.5),
    (DE, DE, "1.234,5", 1234.5),
    (US, DE, "1,234", None),
    (US, DE, "1.234", 1.234),
    (US, DE, "1,234,567", 1234567.0),
    (DE, US, "1.234", None),
    (DE, US, "1,234", 1.234),
    (CH, DE, "2,5", 2.5),
    (CH, DE, "1,234", 1.234),
    (CH, DE, "1.234", 1.234),
    (CH, DE, "1\u2019234.5", 1234.5),
    (CH, DE, "1'234.5", 1234.5),
    (CH, DE, "1\u201923", None),
    (FR, FR, "2.5", 2.5),
    (FR, FR, "1.234", 1.234),
    (FR, FR, "1\u202f234,5", 1234.5),
    (FR, FR, "1 234,5", 1234.5),
    (FR, FR, "1\u00a0234,5", 1234.5),
    (FR, FR, "1 23", None),
]

# Sums, units and functions, in the boxes that take a formula
EXPRESSIONS = [
    (US, US, "1,5+2,5", 4.0),
    (US, US, "12,5 mm", 12.5),
    (DE, DE, "1.5+2,5", 4.0),
    (US, US, "(2,5+1)*2", 7.0),
    (US, US, "hypot(3,4)", 5.0),
    (US, US, "hypot(3,5;4)", math.hypot(3.5, 4)),
    (US, US, "max(2,5;1)", 2.5),
]
