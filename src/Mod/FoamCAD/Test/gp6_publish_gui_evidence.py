# SPDX-License-Identifier: LGPL-2.1-or-later
"""Focused real-Qt evidence for the GP6 publication gate.

Run through the GUI test runner::

    FoamCAD -P Test --run-test gp6_publish_gui_evidence

This intentionally does not depend on the much broader shell journey: a
recovery-dialog or ribbon regression must not prevent the publication gate's
own enablement rules from being observed in a real Qt widget tree.
"""

from __future__ import annotations

import sys
import unittest

import FoamGui
from PySide import QtCore

PASS = "  [PASS]"
FAIL = "  [FAIL]"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def _category_evidence(*, unchecked: str = "") -> list[dict]:
    rows = []
    for category_id, label in (
        ("geometry", "Geometry"),
        ("domain", "Domain"),
        ("naming", "Naming"),
        ("interfaces", "Interfaces"),
        ("units", "Units & CS"),
    ):
        checked = category_id != unchecked
        rows.append(
            {
                "id": category_id,
                "label": label,
                "checked": checked,
                "passed": checked,
                "blocking": 0,
                "warnings": 0,
                "finding_ids": [],
                "checks": ["focused real-Qt evidence"],
            }
        )
    return rows


def _states(dock) -> list[str]:
    return [
        dock._foamcad_categories.item(row, 1).text()
        for row in range(dock._foamcad_categories.rowCount())
    ]


def main() -> None:
    print("=" * 72, flush=True)
    print("FoamCAD GP6 publication-gate GUI evidence", flush=True)
    print("=" * 72, flush=True)

    from Gui.panel_publish import _show_findings, show_publish_panel

    dock = show_publish_panel()
    check(dock is not None and dock.isVisible(), "Validate and Publish dock is visible")
    check(dock._foamcad_categories.rowCount() == 5, "all five required rows render")
    check(not dock._foamcad_publish.isEnabled(), "Publish starts disabled")
    check(_states(dock) == ["NOT CHECKED"] * 5, "all rows start NOT CHECKED")

    # This is the exact historical defect: publishable + no findings used to
    # paint every row green despite there being no per-category evidence.
    _show_findings(
        dock,
        {"partition_checked": True, "publishable": True, "blocking": []},
    )
    check(
        _states(dock) == ["NOT CHECKED"] * 5,
        "empty findings cannot manufacture five PASS states",
    )
    check(not dock._foamcad_publish.isEnabled(), "missing evidence keeps Publish disabled")

    _show_findings(
        dock,
        {
            "partition_checked": True,
            "publishable": False,
            "blocking": [],
            "category_evidence": _category_evidence(unchecked="units"),
        },
    )
    check(_states(dock)[-1] == "NOT CHECKED", "one untested category stays NOT CHECKED")
    check(not dock._foamcad_publish.isEnabled(), "one untested category closes the gate")

    _show_findings(
        dock,
        {
            "partition_checked": True,
            "publishable": True,
            "blocking": [],
            "category_evidence": _category_evidence(),
        },
    )
    check(_states(dock) == ["PASS"] * 5, "five explicit checked passes render PASS")
    check(dock._foamcad_publish.isEnabled(), "five explicit checked passes enable Publish")

    _show_findings(
        dock,
        {
            "partition_checked": True,
            "publishable": False,
            "category_evidence": [
                {**row, "passed": False, "blocking": 1,
                 "finding_ids": ["VOLUME.NO_FLUID_VOLUME"]}
                if row["id"] == "domain" else row
                for row in _category_evidence()
            ],
            "blocking": [
                {
                    "id": "VOLUME.NO_FLUID_VOLUME",
                    "category": "domain",
                    "entity": "rev:live",
                    "why": "no published fluid volume",
                }
            ],
        },
    )
    check(_states(dock)[1] == "BLOCKING (1)", "VOLUME finding blocks the Domain row")
    check(
        dock._foamcad_finding_rows[0]["category"] == "Domain",
        "Facade category classification survives rendering",
    )
    check(not dock._foamcad_publish.isEnabled(), "a blocking category disables Publish")

    if _failures:
        raise SystemExit(1)
    print(f"{PASS} GP6 publication-gate GUI evidence complete", flush=True)


class GP6PublishGateEvidence(unittest.TestCase):
    def test_live_publish_gate(self):
        main()


# Run at import as well as under FoamCAD's test runner.  `Distribution/
# gui_evidence.py` executes an evidence script with `__name__` set to the
# module stem, so a `__main__` guard runs nothing at all -- and a script that
# asserts nothing while returning success is counted as a check that proved
# nothing, which is exactly what the runner refuses to call a pass.
if __name__ != "__main__":
    main()
else:
    try:
        unittest.main(verbosity=2)
    finally:
        window = FoamGui.getMainWindow()
        if window is not None:
            QtCore.QTimer.singleShot(0, window.close)
