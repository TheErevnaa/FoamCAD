# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2632 / BUG-2633: a feature committed by a worker and adopted here.

BUG-2632: a worker has no view objects and a change set carries none, so the master's adopted Thicken (and every
solid feature) had no view provider and its double-click / Edit panel was gone. `adopt` runs the `POST_APPLY` hooks
after the commit; `Gui/job_host.attach_adopted_views` is one of them and gives each adopted object the provider its
operation attaches in process.

BUG-2633 (master half): `rebind_proxies` re-assigns each adopted Proxy, which marked the object Touched although the
worker had recomputed it, so a Thicken re-edit left the feature Touched.

Fakes only; plain CPython (job_host is loaded with stub FoamApp / FoamGui / PySide6 modules).
"""
import dataclasses
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(ROOT / "Test"))

from _module_stubs import patch_modules  # noqa: E402
from foamcad.cad import surface_utils  # noqa: E402
from foamcad.facade.envelope import LifecycleState  # noqa: E402
from foamcad.sched import adopt as adopt_mod  # noqa: E402
from foamcad.sched.executors import rebind_proxies  # noqa: E402


@dataclasses.dataclass
class _Result:
    status: LifecycleState = LifecycleState.COMMITTED
    findings: list = dataclasses.field(default_factory=list)
    timings: dict = dataclasses.field(default_factory=dict)
    created: list = dataclasses.field(default_factory=list)
    modified: list = dataclasses.field(default_factory=list)
    new_revision: object = None
    journal_entry: object = None


def _ref(name):
    return types.SimpleNamespace(kind="object", identifier=name)


def _load_job_host():
    """Gui/job_host.py with stub GUI modules (it is imported as a package module in the application)."""
    qt = types.ModuleType("PySide6")
    qt.QtCore = MagicMock()
    qt.QtWidgets = MagicMock()
    stubs = {"FoamApp": MagicMock(), "FoamGui": MagicMock(), "PySide6": qt,
             "PySide6.QtCore": qt.QtCore, "PySide6.QtWidgets": qt.QtWidgets}
    package = types.ModuleType("_g1_gui")
    package.__path__ = [str(ROOT / "Gui")]
    i18n = types.ModuleType("_g1_gui.i18n")
    i18n.tr = lambda text, *a, **k: text
    stubs.update({"_g1_gui": package, "_g1_gui.i18n": i18n})
    with patch_modules(stubs):
        spec = importlib.util.spec_from_file_location("_g1_gui.job_host", ROOT / "Gui" / "job_host.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class AdoptRunsPostApply(unittest.TestCase):
    def test_hooks_run_after_the_commit_with_the_adopted_result(self):
        calls = []
        facade = MagicMock()
        facade._semantic_origin = "known"
        facade._finalize_commit.side_effect = lambda *a: calls.append("commit") or types.SimpleNamespace(entry_id="e1")
        child_info = {"regions": {}, "regions_before": {}, "row": {}, "inventory": {}}
        result = _Result(created=[_ref("Thicken")])
        hook = lambda f, child, res: calls.append(("hook", f is facade, res is result))  # noqa: E731
        with patch.object(adopt_mod, "state_mirror", MagicMock()), \
                patch.object(adopt_mod, "_context", lambda *a: types.SimpleNamespace(timings={})), \
                patch.object(adopt_mod, "POST_APPLY", [hook]):
            out = adopt_mod.adopt(facade, MagicMock(cancellation_token=None), result, {"child": child_info},
                                  merge=lambda: calls.append("merge"))
        self.assertEqual(calls, ["merge", "commit", ("hook", True, True)])
        self.assertEqual(out.journal_entry, "e1")

    def test_a_failing_hook_never_undoes_the_commit(self):
        facade = MagicMock()
        facade._finalize_commit.return_value = types.SimpleNamespace(entry_id="e2")
        child_info = {"regions": {}, "regions_before": {}, "row": {}, "inventory": {}}
        seen = []

        def broken(*_a):
            raise RuntimeError("cosmetic")

        with patch.object(adopt_mod, "state_mirror", MagicMock()), \
                patch.object(adopt_mod, "_context", lambda *a: types.SimpleNamespace(timings={})), \
                patch.object(adopt_mod, "POST_APPLY", [broken, lambda *a: seen.append(1)]):
            out = adopt_mod.adopt(facade, MagicMock(cancellation_token=None), _Result(), {"child": child_info})
        self.assertEqual((out.journal_entry, seen), ("e2", [1]))
        facade._abort_transaction.assert_not_called()


class _ThickenProvider:
    def __init__(self, view):
        view.Proxy = self

    def attach(self, view):
        self.Object = view.Object


class _ReplayProvider(_ThickenProvider):
    pass


def _feature(name, kind, view_proxy=0):
    proxy = type(kind, (), {})()
    obj = types.SimpleNamespace(Name=name, Proxy=proxy)
    obj.ViewObject = types.SimpleNamespace(Proxy=view_proxy, Object=obj)
    return obj


class AttachAdoptedViews(unittest.TestCase):
    def setUp(self):
        self.job_host = _load_job_host()
        providers = {"CAD.SURFACE.THICKEN": _ThickenProvider, "CAD.SOLID_FEATURE": _ReplayProvider}
        patcher = patch.dict(surface_utils.VIEW_PROVIDERS, providers)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, objects, created=(), modified=()):
        document = types.SimpleNamespace(getObject=lambda name: objects.get(name))
        facade = types.SimpleNamespace(_document=document)
        result = _Result(created=[_ref(n) for n in created], modified=[_ref(n) for n in modified])
        return self.job_host.attach_adopted_views(facade, None, result)

    def test_an_adopted_thicken_and_solid_feature_get_their_providers(self):
        thick = _feature("Thicken", "SurfaceThickenFeature")
        pad = _feature("Extrude", "ReplayFeature")
        plain = _feature("Big", "Other")
        names = self._run({"Thicken": thick, "Extrude": pad, "Big": plain}, created=["Thicken"],
                          modified=["Extrude", "Big"])
        self.assertEqual(names, ["Thicken", "Extrude"])
        self.assertIsInstance(thick.ViewObject.Proxy, _ThickenProvider)
        self.assertIs(thick.ViewObject.Proxy.Object, thick, "attach runs: the view Proxy was already 0")
        self.assertIsInstance(pad.ViewObject.Proxy, _ReplayProvider)
        self.assertEqual(plain.ViewObject.Proxy, 0)

    def test_an_edit_keeps_the_provider_it_has(self):
        thick = _feature("Thicken", "SurfaceThickenFeature")
        self._run({"Thicken": thick}, created=["Thicken"])
        first = thick.ViewObject.Proxy
        self.assertEqual(self._run({"Thicken": thick}, modified=["Thicken"]), [])
        self.assertIs(thick.ViewObject.Proxy, first)

    def test_headless_objects_and_missing_names_are_skipped(self):
        headless = types.SimpleNamespace(Name="Thicken", Proxy=type("SurfaceThickenFeature", (), {})())
        self.assertEqual(self._run({"Thicken": headless}, created=["Thicken", "Gone"]), [])

    def test_the_hook_is_registered_with_each_document_lane(self):
        source = (ROOT / "Gui" / "job_host.py").read_text(encoding="utf-8")
        self.assertIn("POST_APPLY.append(attach_adopted_views)", source)


class RebindKeepsState(unittest.TestCase):
    """BUG-2633: the rebind refreshes the proxy without marking a recomputed object Touched."""

    class _Obj:
        def __init__(self, name, state):
            self.Name, self.State, self._proxy, self.purged = name, list(state), object(), 0

        @property
        def Proxy(self):  # noqa: N802 - FoamApp property name
            return self._proxy

        @Proxy.setter
        def Proxy(self, value):  # noqa: N802
            self._proxy = value
            self.State = ["Touched"]  # what DocumentObject::onChanged does for the Proxy property

        def purgeTouched(self):  # noqa: N802
            self.purged += 1
            self.State = ["Up-to-date"]

    def _doc(self, objects):
        return types.SimpleNamespace(changedSince=lambda since: {"changed": [(0, o.Name) for o in objects]},
                                     getObject={o.Name: o for o in objects}.get)

    def test_an_up_to_date_object_stays_up_to_date(self):
        thick = self._Obj("Thicken", ["Up-to-date"])
        self.assertEqual(rebind_proxies(self._doc([thick]), 0), 1)
        self.assertEqual((thick.State, thick.purged), (["Up-to-date"], 1))

    def test_a_touched_object_stays_touched(self):
        thick = self._Obj("Thicken", ["Touched"])
        rebind_proxies(self._doc([thick]), 0)
        self.assertEqual((thick.State, thick.purged), (["Touched"], 0))


class ChangeSetInitialisesProxy(unittest.TestCase):
    """BUG-2633 (shape half): the quiet apply skips onChanged(Proxy), so a FeaturePython that arrived by change set
    never cached its proxy's execute(); `Document::afterApplyChangeSet` now runs that onChanged (core patch)."""

    def test_after_apply_runs_on_changed_for_the_proxy(self):
        path = ROOT.parents[1] / "App" / "ChangeSet.cpp"
        if not path.exists():
            self.skipTest("no src/App in this tree")
        source = path.read_text(encoding="utf-8", errors="replace")
        self.assertIn("FoamCAD (BUG-2633)", source)
        start = source.index("FoamCAD (BUG-2633)")
        block = source[start:start + 1200]
        self.assertIn('std::strcmp(prop->getName(), "Proxy") == 0', block)
        self.assertIn("isDerivedFrom<PropertyPythonObject>()", block)
        self.assertIn("obj->onChanged(prop);", block)


if __name__ == "__main__":
    unittest.main()
