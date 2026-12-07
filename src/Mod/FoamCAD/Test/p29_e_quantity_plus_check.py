# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 P29-228 (upstream ed5c2ec039): a unary plus in a typed quantity, headless.

Before: "+5 mm" and '7" + 7/8"' are syntax errors while "-5 mm" and '7" - 7/8"' parse (the asymmetry of upstream
issue 11345). After: the plus forms parse to the same magnitude; the minus forms are unchanged.
On a build without the parser change the plus rows FAIL; that is the defect, shown.

Run:  FoamCADCmd Test/p29_e_quantity_plus_check.py
"""

import FoamApp

Q = FoamApp.Units.Quantity
_failures = []


def check(condition, description):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description), flush=True)
    if not condition:
        _failures.append(description)


def value(text):
    try:
        return Q(text).Value
    except Exception as exc:  # noqa: BLE001 - a parse error is the reading
        return "error: %s" % exc


print("[P29-228] Quantity unary plus")
for text, want in (("+5 mm", 5.0), ("+(3) mm", 3.0), ("+3", 3.0), ('7" + 7/8"', 200.025), ("1 ft + 2 in", 355.6),
                   ("-5 mm", -5.0), ("1 ft - 2 in", 254.0), ('7" - 7/8"', 155.575), ("5 mm", 5.0), ("2 mm + 3 mm", 5.0)):
    got = value(text)
    check(isinstance(got, float) and abs(got - want) < 1e-9 * max(1.0, abs(want)),
          "%r parses to %g mm (got %s)" % (text, want, got))
print("RESULT: %s (%d failed)" % ("PASS" if not _failures else "FAIL", len(_failures)), flush=True)
