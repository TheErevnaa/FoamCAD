# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-017 dependency matrix: the repo's pixi.lock must be self-consistent and
must carry the approved S10 pairings (OCCT 8.0.1, Python 3.14, Qt 6.11.3...).

Two layers, run on all five locked platforms:

1. Whole-lock consistency (port of harness/check_full.py): every `depends` of
   every locked conda package is met by the locked version/build, every
   `constrains` is met when the constrained package is present, no package
   appears twice, Python-specific builds match the locked Python, and PyPI
   requirements are present.
2. Plan section 3.2 pairings: locked versions equal the S10 targets, the pins
   that tie OCCT/VTK/Qt/PySide6/pivy/IfcOpenShell/HDF5/Eigen together are
   present in the packages' own metadata, and smesh, calculix and
   pythonocc-core are gone.

Stdlib only; the lock is read with a small YAML subset parser. The lock is
found relative to this file (src/Mod/FoamCAD/Test -> repo root). Set
FOAMCAD_PIXI_LOCK to check another lock. With no lock (installed builds do
not ship it) the whole module is skipped.
"""
import fnmatch
import os
import re
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_LOCK = os.path.normpath(os.path.join(_HERE, "..", "..", "..", "..", "pixi.lock"))
LOCK_PATH = os.environ.get("FOAMCAD_PIXI_LOCK") or _REPO_LOCK

PLATFORMS = ("linux-64", "linux-aarch64", "osx-64", "osx-arm64", "win-64")
REMOVED = ("smesh", "calculix", "pythonocc-core")
LIST_KEYS = ("depends", "constrains", "purls", "requires_dist")


# ---- conda version ordering (simplified VersionOrder) ----
def _tokens(part):
    out = []
    for tok in re.findall(r"\d+|[a-z]+|\*", part):
        if tok.isdigit():
            out.append((1, int(tok), ""))
        elif tok == "post":
            out.append((2, 0, ""))
        elif tok == "dev":
            out.append((-1, 0, ""))
        elif tok == "*":
            out.append((-2, 0, ""))
        else:
            out.append((0, 0, tok))
    if out and out[0][0] != 1:  # conda: a leading string gets an implicit 0
        out.insert(0, (1, 0, ""))
    return out


def vkey(v):
    v = v.lower().strip()
    epoch = 0
    if "!" in v:
        e, v = v.split("!", 1)
        epoch = int(e)
    v = v.split("+", 1)[0]
    parts = [_tokens(p) for p in re.split(r"[._-]", v) if p != ""]
    return epoch, parts


def vcmp(a, b):
    ea, pa = vkey(a)
    eb, pb = vkey(b)
    if ea != eb:
        return (ea > eb) - (ea < eb)
    zero = [(1, 0, "")]
    for i in range(max(len(pa), len(pb))):
        x = pa[i] if i < len(pa) else zero
        y = pb[i] if i < len(pb) else zero
        for j in range(max(len(x), len(y))):
            s = x[j] if j < len(x) else (1, 0, "")
            t = y[j] if j < len(y) else (1, 0, "")
            if s != t:
                return (s > t) - (s < t)
    return 0


def prefix_match(ver, pat):
    """`1.2.*` / bare `1.2` style: ver starts with the given components."""
    pat = pat.rstrip("*").rstrip(".")
    if not pat:
        return True
    pv, pp = vkey(ver)[1], vkey(pat)[1]
    if len(pv) < len(pp):
        return False
    for i, comp in enumerate(pp):
        if i == len(pp) - 1:
            if pv[i][:len(comp)] != comp:
                return False
        elif pv[i] != comp:
            return False
    return True


def one(ver, c):
    c = c.strip()
    for op in (">=", "<=", "==", "!=", "~=", ">", "<"):
        if c.startswith(op):
            rhs = c[len(op):].strip()
            if op == "==":
                return prefix_match(ver, rhs) if rhs.endswith("*") else vcmp(ver, rhs) == 0
            if op == "!=":
                return not prefix_match(ver, rhs) if rhs.endswith("*") else vcmp(ver, rhs) != 0
            if op == "~=":
                base = rhs.rsplit(".", 1)[0]
                return vcmp(ver, rhs) >= 0 and prefix_match(ver, base)
            r = vcmp(ver, rhs)
            return {">=": r >= 0, "<=": r <= 0, ">": r > 0, "<": r < 0}[op]
    if "*" in c or re.fullmatch(r"[\w.!+]+", c):
        return prefix_match(ver, c) if c.endswith("*") else (vcmp(ver, c) == 0 or prefix_match(ver, c + ".*"))
    raise ValueError(c)


def vmatch(ver, spec):
    """conda version spec with `,` (and) and `|` (or)."""
    return any(all(one(ver, a) for a in alt.split(",") if a) for alt in spec.split("|"))


def parse_spec(s):
    s = re.sub(r"\[.*\]", "", s).strip()
    parts = s.split()
    name = parts[0]
    ver = parts[1] if len(parts) > 1 else None
    build = parts[2] if len(parts) > 2 else None
    m = re.fullmatch(r"(==)?([^=<>!~,|]+)=([^=]+)", ver or "")
    if m:  # "==16.2.0=*_7": version and build in one token
        ver, build = (m.group(1) or "") + m.group(2), m.group(3)
    if ver and ver[0] in "<>=!~" and len(parts) > 2 and parts[2][0] in "<>=!,|":
        ver = "".join(parts[1:])  # "foo >= 1.0, <2" written with spaces
        build = None
    return name, ver, build


# ---- minimal pixi.lock reader (the YAML subset pixi emits) ----
def _scalar(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        s = s[1:-1].replace("''", "'") if s[0] == "'" else s[1:-1]
    return s


def _parse_lock(text):
    """Return (env, packages): env {platform: [url]}, packages {url: record}."""
    env, packages = {}, {}
    section = plat = cur = key = None
    in_default_packages = False
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        if indent == 0 and not line.startswith("- "):
            section = line.rstrip(":") if line.endswith(":") else None
            cur = key = None
            in_default_packages = False
        if section == "environments":
            if indent == 4 and line == "packages:":
                in_default_packages = True
            elif indent == 4:
                in_default_packages = False
            elif in_default_packages and indent == 6 and line.endswith(":"):
                plat = line[:-1]
                env[plat] = []
            elif in_default_packages and indent == 6 and line.startswith("- "):
                k, _, v = line[2:].partition(":")
                env[plat].append(_scalar(v))
            continue
        if section != "packages":
            continue
        if indent == 0 and line.startswith("- "):
            k, _, v = line[2:].partition(":")
            cur = {"kind": k, "url": _scalar(v)}
            packages[cur["url"]] = cur
            key = None
        elif cur is not None and indent == 2 and line.startswith("- ") and key:
            cur[key].append(_scalar(line[2:]))
        elif cur is not None and indent == 2:
            k, _, v = line.partition(":")
            if k in LIST_KEYS:
                key = k
                cur[k] = []
                if v.strip() == "[]":
                    key = None
            else:
                key = None
                cur[k] = _scalar(v)
    return env, packages


def load_lock(path):
    with open(path, encoding="utf-8") as fh:
        env, packages = _parse_lock(fh.read())
    out = {}
    for plat, urls in env.items():
        pk, dups = {}, []
        for url in urls:
            p = packages.get(url)
            if p is None:
                continue
            if p["kind"] == "conda":
                fn = url.rsplit("/", 1)[1].replace(".conda", "").replace(".tar.bz2", "")
                name, ver, build = fn.rsplit("-", 2)
                rec = dict(kind="conda", version=ver, build=build, depends=p.get("depends", []),
                           constrains=p.get("constrains", []), purls=p.get("purls", []))
            else:
                name = p["name"].lower()
                rec = dict(kind="pypi", version=p["version"], build="", depends=[], constrains=[],
                           requires_dist=p.get("requires_dist", []),
                           requires_python=p.get("requires_python"))
            if name in pk:
                dups.append(name)
            pk[name] = rec
        out[plat] = (pk, dups)
    return out


def pypi_names(pk):
    names = set()
    for n, r in pk.items():
        if r["kind"] == "pypi":
            names.add(n)
        for purl in r.get("purls", []):
            m = re.match(r"pkg:pypi/([^@?]+)", purl)
            if m:
                names.add(m.group(1).lower().replace("_", "-"))
    return names


def check_platform(pk, dups):
    """Whole-lock consistency for one platform. Returns (fails, unparsed)."""
    fails, unparsed = [], []
    py = pk.get("python", {}).get("version", "")
    pytag = "".join(py.split(".")[:2])
    for name, r in pk.items():
        for d in r["depends"]:
            dn, dv, db = parse_spec(d)
            if dn.startswith("__"):
                continue
            if dn not in pk:
                fails.append(f"{name} {r['version']} needs {d!r}: {dn} not in set")
                continue
            t = pk[dn]
            try:
                ok = (dv is None or vmatch(t["version"], dv)) and (db is None or fnmatch.fnmatch(t["build"], db))
            except ValueError:
                unparsed.append(f"{name}: {d!r}")
                continue
            if not ok:
                fails.append(f"{name} {r['version']} needs {d!r}; locked {dn} {t['version']} {t['build']}")
        for c in r["constrains"]:
            cn, cv, cb = parse_spec(c)
            if cn.startswith("__") or cn not in pk:
                continue
            t = pk[cn]
            try:
                ok = (cv is None or vmatch(t["version"], cv)) and (cb is None or fnmatch.fnmatch(t["build"], cb))
            except ValueError:
                unparsed.append(f"{name} constrains {c!r}")
                continue
            if not ok:
                fails.append(f"{name} {r['version']} constrains {c!r}; locked {cn} {t['version']}")
        # a py3NN tag only matters for packages that load into Python; abi3 builds work on any later Python
        pydep = any(d.split()[0] in ("python", "python_abi", "cpython") for d in r["depends"])
        abi3 = any(d.split()[0] == "_python_abi3_support" for d in r["depends"])
        if r["kind"] == "conda" and pydep and not abi3:
            for tag in re.findall(r"(?:py|cp)(3\d{1,2})(?!\d)", r["build"]):
                if tag != pytag:
                    fails.append(f"{name} {r['version']} build {r['build']} is for Python {tag}, locked {py}")
    have = pypi_names(pk)
    for name, r in pk.items():
        if r["kind"] != "pypi":
            continue
        for req in r["requires_dist"]:
            if "extra ==" in req:
                continue
            rn = re.match(r"[A-Za-z0-9_.\-]+", req).group(0).lower().replace("_", "-")
            if rn not in have:
                fails.append(f"pypi {name} {r['version']} requires {req!r}: not in set")
        rp = r.get("requires_python")
        if rp:
            try:
                if not vmatch(py, rp.replace(" ", "")):
                    fails.append(f"pypi {name} requires_python {rp}; locked {py}")
            except ValueError:
                unparsed.append(f"pypi {name}: requires_python {rp!r}")
    for n in dups:
        fails.append(f"duplicate package name {n}")
    return fails, unparsed


def _dep_specs(pk, a, b):
    """Every spec package `a` writes for package `b` in its depends (empty if none)."""
    out = []
    for d in pk[a]["depends"]:
        n, v, bld = parse_spec(d)
        if n == b:
            out.append((d, v, bld))
    return out


def per_platform(fn):
    """Run the test body once per locked platform, each as its own subTest."""
    def wrapper(self):
        for plat, (pk, dups) in self.envs.items():
            with self.subTest(platform=plat):
                fn(self, plat, pk, dups)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


@unittest.skipUnless(os.path.isfile(LOCK_PATH) or os.environ.get("FOAMCAD_PIXI_LOCK"),
                     "pixi.lock not found (installed builds do not ship it)")
class DependencyMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        envs = load_lock(LOCK_PATH)
        cls.envs = {}
        for want in PLATFORMS:
            hit = [k for k in envs if k == want or k.startswith(want + "-")]
            if len(hit) != 1:
                raise AssertionError(f"{LOCK_PATH}: platform {want} not in lock (have {sorted(envs)})")
            cls.envs[want] = envs[hit[0]]

    def pin(self, pk, a, b, other_bad=()):
        """a's metadata must carry a spec for b that admits the locked b and
        rejects each version in other_bad (the pin is real, not `any`)."""
        specs = _dep_specs(pk, a, b)
        self.assertTrue(specs, f"{a} has no dependency on {b}")
        for d, v, bld in specs:
            self.assertTrue(v is not None and vmatch(pk[b]["version"], v),
                            f"{a} spec {d!r} does not admit locked {b} {pk[b]['version']}")
        for bad in other_bad:
            self.assertTrue(any(v is not None and not vmatch(bad, v) for _, v, _ in specs),
                            f"{a} spec {[s[0] for s in specs]} would also accept {b} {bad}")

    # ---- layer 1: whole-lock consistency ----
    @per_platform
    def test_lock_is_consistent(self, plat, pk, dups):
        fails, unparsed = check_platform(pk, dups)
        self.assertEqual(unparsed, [], f"{plat}: unparsed specs")
        detail = "\n".join("  " + f for f in fails[:40])
        self.assertEqual(fails, [], f"{plat}: {len(fails)} consistency failures:\n{detail}")
        self.assertGreater(len(pk), 100, f"{plat}: suspiciously small package set")

    # ---- layer 2: plan 3.2 pairings ----
    @per_platform
    def test_target_versions(self, plat, pk, dups):
        targets = {"python": "3.14", "numpy": "2.5", "occt": "8.0.1", "qt6-main": "6.11.3",
                   "pyside6": "6.11.3", "vtk-base": "9.6.2", "pivy": "0.6.11", "coin3d": "4.0.10",
                   "ifcopenshell": "0.8.5", "libboost": "1.90", "tbb": "2023.0", "hdf5": "1.14.6",
                   "eigen": "5.0.1", "eigen-abi": "5.0.1"}
        for name, want in targets.items():
            self.assertIn(name, pk, f"{plat}: {name} not locked")
            self.assertTrue(prefix_match(pk[name]["version"], want),
                            f"{plat}: {name} is {pk[name]['version']}, target {want}")

    @per_platform
    def test_removed_packages_absent(self, plat, pk, dups):
        for name in REMOVED:
            self.assertFalse(name in pk, f"{plat}: {name} must not be in the lock (removed from scope)")
        for name, r in pk.items():
            for d in r["depends"]:
                self.assertNotIn(parse_spec(d)[0], REMOVED, f"{plat}: {name} depends on {d!r}")

    @per_platform
    def test_occt_pins_vtk_and_tbb(self, plat, pk, dups):
        self.pin(pk, "occt", "vtk-base", other_bad=("9.6.1", "9.6.3", "9.5.2"))
        self.pin(pk, "occt", "tbb", other_bad=("2022.3.0",))

    @per_platform
    def test_pyside6_matches_qt(self, plat, pk, dups):
        self.assertEqual(pk["pyside6"]["version"], pk["qt6-main"]["version"], plat)
        self.pin(pk, "pyside6", "qt6-main", other_bad=("6.10.9", "6.11.2"))

    @per_platform
    def test_pivy_qt_and_coin(self, plat, pk, dups):
        self.pin(pk, "pivy", "qt6-main", other_bad=("6.10.9", "6.12.0"))
        self.pin(pk, "pivy", "coin3d", other_bad=("4.1.0", "4.0.7"))

    @per_platform
    def test_ifcopenshell_built_for_occt8(self, plat, pk, dups):
        self.pin(pk, "ifcopenshell", "occt", other_bad=("7.8.1", "7.9.0", "8.0.2"))
        self.pin(pk, "ifcopenshell", "hdf5", other_bad=("1.14.5", "1.15.0"))
        self.pin(pk, "ifcopenshell", "libboost", other_bad=("1.89.0", "1.91.0"))

    @per_platform
    def test_python_abi_builds(self, plat, pk, dups):
        self.assertEqual(pk["python"]["build"].split("_")[-1], "cp314", plat)
        for name in ("numpy", "pyside6", "pivy", "ifcopenshell", "vtk-base"):
            specs = _dep_specs(pk, name, "python_abi")
            self.assertTrue(specs, f"{plat}: {name} has no python_abi dependency")
            for d, v, bld in specs:
                self.assertTrue(v.startswith("3.14") and bld and bld.endswith("cp314"),
                                f"{plat}: {name} python_abi spec {d!r} is not 3.14/cp314")

    @per_platform
    def test_eigen_hdf5_boost_ties(self, plat, pk, dups):
        self.pin(pk, "vtk-base", "eigen-abi", other_bad=("4.0.0", "5.0.2.0"))
        self.pin(pk, "vtk-base", "hdf5", other_bad=("1.14.5", "1.15.0"))
        self.pin(pk, "vtk-base", "qt6-main", other_bad=("6.10.9",))
        self.pin(pk, "vtk-base", "tbb", other_bad=("2022.3.0",))
        # not every platform carries PCL / CGAL; check the ties where they exist
        if "pcl" in pk:
            self.pin(pk, "pcl", "eigen-abi", other_bad=("4.0.0",))
            self.pin(pk, "pcl", "libboost", other_bad=("1.89.0",))
        if "cgal-cpp" in pk:
            self.pin(pk, "cgal-cpp", "eigen-abi", other_bad=("4.0.0",))
            self.pin(pk, "cgal-cpp", "libboost", other_bad=("1.89.0",))


if __name__ == "__main__":
    unittest.main()
