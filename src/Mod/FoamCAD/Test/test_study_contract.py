# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the FoamStudy contract (Master Plan 18.5, 3.12, FC8).

Three guarantees carry this subsystem, and each has its own class here:

  * **Nothing is silently dropped.** A point refused by screening, or removed
    as a duplicate, is recorded. A study that ran 11 of 12 points and reported
    12 has misdescribed its own coverage, which is worse than failing.
  * **Parents are never touched.** 3.12 requires design points to run on child
    revisions and a failed point to be discarded "without changing the parent
    revision". `all_parents_untouched` exists so that can be asserted rather
    than assumed.
  * **Blocked is a result, not an error.** FC8: critical names stay valid "or
    block the failed design point", and "invalid variants never reach
    the mesher". A blocked point must be visible and must not publish.

Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.study import (  # noqa: E402
    DesignSpace,
    DesignVariable,
    PointResult,
    PointStatus,
    StudyResult,
    VariableKind,
    encode_values,
    explicit,
    full_factorial,
    package_dir,
    point_id,
    provenance_chain,
    schedule,
    sweep,
)


def _space():
    space = DesignSpace()
    space.declare(
        DesignVariable(
            export_name="duct_width",
            param_id="p_width",
            unit="mm",
            minimum=10.0,
            maximum=50.0,
        )
    )
    space.declare(
        DesignVariable(
            export_name="vane_count",
            kind=VariableKind.INTEGER,
            param_id="p_vanes",
            minimum=1,
            maximum=8,
            may_change_topology=True,
            may_invalidate_names=True,
        )
    )
    return space


class TestTheDesignSpaceScreens(unittest.TestCase):
    def setUp(self):
        self.space = _space()

    def test_a_value_inside_its_range_passes(self):
        self.assertEqual(self.space.screen({"duct_width": 25.0}), [])

    def test_a_value_above_its_maximum_is_named_with_the_bound(self):
        reasons = self.space.screen({"duct_width": 999.0})
        self.assertEqual(len(reasons), 1)
        self.assertIn("duct_width", reasons[0])
        self.assertIn("50.0", reasons[0])

    def test_a_value_below_its_minimum_is_refused(self):
        self.assertTrue(self.space.screen({"duct_width": 1.0}))

    def test_an_undeclared_variable_is_refused_and_says_what_is_declared(self):
        """A study may only move what it declared (18.5)."""
        reasons = self.space.screen({"mystery": 1.0})
        self.assertEqual(len(reasons), 1)
        self.assertIn("duct_width", reasons[0])

    def test_topology_movers_and_name_riskers_are_flagged_at_declaration(self):
        """18.5 / 12.15: the dangerous variables are known before the sweep runs."""
        self.assertIn("vane_count", self.space.topology_movers)
        self.assertIn("vane_count", self.space.name_riskers)
        self.assertNotIn("duct_width", self.space.topology_movers)

    def test_the_space_serializes_every_declared_variable(self):
        payload = self.space.to_dict()
        self.assertEqual(len(payload["variables"]), 2)


class TestSchedulingDropsNothingSilently(unittest.TestCase):
    def setUp(self):
        self.space = _space()

    def test_a_sweep_produces_one_point_per_value(self):
        result = schedule(self.space, sweep({"duct_width": 20.0}, "duct_width", [10.0, 20.0, 30.0]))
        self.assertEqual(len(result.points), 3)
        self.assertEqual(list(result.refused), [])

    def test_an_out_of_range_value_is_refused_and_recorded(self):
        """Not dropped. A refusal is a result the study must be able to report."""
        result = schedule(
            self.space, sweep({"duct_width": 20.0}, "duct_width", [20.0, 999.0])
        )
        self.assertEqual(len(result.points), 1)
        self.assertEqual(len(result.refused), 1)
        self.assertTrue(result.refused[0].reasons)

    def test_duplicates_are_removed_but_counted(self):
        result = schedule(
            self.space, explicit([{"duct_width": 20.0}, {"duct_width": 20.0}])
        )
        self.assertEqual(len(result.points), 1)
        self.assertEqual(len(result.duplicates), 1)

    def test_duplicates_are_kept_when_deduplication_is_off(self):
        result = schedule(
            self.space,
            explicit([{"duct_width": 20.0}, {"duct_width": 20.0}]),
            deduplicate=False,
        )
        self.assertEqual(len(result.points), 2)

    def test_every_scheduled_point_has_a_distinct_id(self):
        result = schedule(
            self.space, full_factorial({"duct_width": [10.0, 20.0], "vane_count": [2, 4]})
        )
        self.assertEqual(len(result.points), 4)
        self.assertEqual(len({p.point_id for p in result.points}), 4)

    def test_the_point_id_depends_only_on_the_values(self):
        """Reproducibility: the same design point is the same point tomorrow."""
        self.assertEqual(
            point_id({"duct_width": 20.0, "vane_count": 3}),
            point_id({"vane_count": 3, "duct_width": 20.0}),
        )

    def test_a_different_value_is_a_different_point(self):
        self.assertNotEqual(
            point_id({"duct_width": 20.0}), point_id({"duct_width": 21.0})
        )


class TestPointPlanning(unittest.TestCase):
    def setUp(self):
        self.space = _space()
        self.schedule = schedule(
            self.space, sweep({"duct_width": 20.0}, "duct_width", [10.0, 30.0])
        )

    def test_values_encode_with_their_declared_units(self):
        encoded = encode_values(self.space, self.schedule.points[0])
        self.assertIn("duct_width", encoded)

    def test_each_point_gets_its_own_package_directory(self):
        first = package_dir("out", self.schedule.points[0])
        second = package_dir("out", self.schedule.points[1])
        self.assertNotEqual(
            first, second, "two points sharing a directory would overwrite each other"
        )


class TestIsolationAndBlocking(unittest.TestCase):
    """3.12 and FC8, the two rules a study may not break."""

    def _result(self, *points):
        space = _space()
        plan = schedule(space, explicit([{"duct_width": 20.0}]))
        return StudyResult(
            study_id="s1", space=space, schedule=plan, points=list(points)
        )

    def _point(self, status, **kw):
        defaults = dict(
            point_id="pt", index=0, values={"duct_width": 20.0}, status=status
        )
        defaults.update(kw)
        return PointResult(**defaults)

    def test_a_published_point_is_reported_published(self):
        study = self._result(
            self._point(PointStatus.PUBLISHED, publication_id="pub-1")
        )
        self.assertEqual(len(study.published), 1)

    def test_a_blocked_point_does_not_publish(self):
        """FC8: invalid variants never reach the mesher."""
        study = self._result(self._point(PointStatus.BLOCKED, reasons=["inlet unmapped"]))
        self.assertEqual(study.published, [])
        self.assertEqual(len(study.blocked), 1)

    def test_a_blocked_point_is_still_reported(self):
        """A study that hid its blocked points would overstate its coverage."""
        study = self._result(self._point(PointStatus.BLOCKED, reasons=["inlet unmapped"]))
        self.assertEqual(study.counts()[PointStatus.BLOCKED.value], 1)

    def test_a_blocked_point_says_why(self):
        study = self._result(self._point(PointStatus.BLOCKED, reasons=["inlet unmapped"]))
        self.assertTrue(study.blocked[0].reasons)

    def test_a_point_that_left_its_parent_alone_reports_untouched(self):
        """3.12: a failed point is discarded without changing the parent."""
        study = self._result(
            self._point(
                PointStatus.BLOCKED,
                parent_revision_before="rev-a",
                parent_revision_after="rev-a",
                rolled_back=True,
            )
        )
        self.assertTrue(study.all_parents_untouched)

    def test_a_point_that_moved_its_parent_is_caught(self):
        """The assertion that makes 3.12 checkable rather than aspirational."""
        study = self._result(
            self._point(
                PointStatus.BLOCKED,
                parent_revision_before="rev-a",
                parent_revision_after="rev-b",
            )
        )
        self.assertFalse(
            study.all_parents_untouched,
            "a design point changed the parent revision; 3.12 forbids it",
        )

    def test_by_status_partitions_the_points(self):
        study = self._result(
            self._point(PointStatus.PUBLISHED, point_id="a"),
            self._point(PointStatus.BLOCKED, point_id="b", index=1),
        )
        self.assertEqual(len(study.by_status(PointStatus.PUBLISHED)), 1)
        self.assertEqual(len(study.by_status(PointStatus.BLOCKED)), 1)


class TestProvenanceAndDoubles(unittest.TestCase):
    def _study(self):
        space = _space()
        plan = schedule(space, explicit([{"duct_width": 20.0}]))
        point = PointResult(
            point_id="pt",
            index=0,
            values={"duct_width": 20.0},
            status=PointStatus.PUBLISHED,
            revision_id="rev-child",
            parent_revision_before="rev-a",
            parent_revision_after="rev-a",
            publication_id="pub-1",
        )
        return StudyResult(
            study_id="s1", space=space, schedule=plan, points=[point]
        ), point

    def test_the_provenance_chain_reaches_the_publication(self):
        """FC9: a report must be able to trace a number back to geometry."""
        study, point = self._study()
        chain = provenance_chain(point, study)
        self.assertEqual(chain["study_id"], "s1")
        self.assertEqual(chain["publication_id"], "pub-1")
        self.assertEqual(chain["revision_id"], "rev-child")

    def test_a_result_backed_by_doubles_says_so(self):
        """Real downstream integration is not claimed; nothing here may look otherwise."""
        study, _ = self._study()
        study.record_consumer(
            {
                "consumer": "mesher",
                "version": "0.0-double",
                "is_test_double": True,
            }
        )
        self.assertTrue(study.double_backed)

    def test_a_result_with_no_recorded_consumer_is_still_marked_double(self):
        """Conservative by design: "no downstream evidence" must never
        serialise as "real downstream evidence"."""
        study, _ = self._study()
        self.assertTrue(study.double_backed)

    def test_a_result_backed_only_by_real_products_is_not_marked(self):
        study, _ = self._study()
        study.record_consumer(
            {"consumer": "mesher", "version": "1.0", "is_test_double": False}
        )
        self.assertFalse(study.double_backed)

    def test_the_study_serializes_its_points_and_counts(self):
        study, _ = self._study()
        payload = study.to_dict()
        self.assertEqual(payload["study_id"], "s1")
        self.assertEqual(len(payload["points"]), 1)


if __name__ == "__main__":
    unittest.main()
