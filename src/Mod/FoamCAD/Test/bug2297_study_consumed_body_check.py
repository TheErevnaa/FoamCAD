# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2297 native check (FoamCADCmd): a study naming a body that CFD.ENCLOSURE.BOX subtract_obstacles consumed says
so and names the fluid domain.

* a Part::Box "Body" with its Length bound to a parameter; CFD.ENCLOSURE.BOX around it with subtract_obstacles;
* PARAM.STUDY.RUN objects=["Body"]: the answer (refusal or the failed rows) says Body is consumed, names the
  object that consumed it and says to name that instead - not a bare "no measurable shape on ['Body']";
* the same study naming that object measures it.
Run:  FoamCADCmd Test/bug2297_study_consumed_body_check.py
"""
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

from foamcad.cfd import register_all as register_cfd  # noqa: E402


def main():
    env = Env("bug2297")
    register_cfd(env.facade)
    body = env.doc.addObject("Part::Box", "Body")
    body.Length, body.Width, body.Height = 40.0, 20.0, 10.0
    env.doc.recompute()
    check(env.run("PARAM.REGISTER", name="body_length", value=mm(40.0), minimum=mm(1.0)).succeeded, "register")
    r = env.run("PARAM.BIND.PROPERTY", parameter="body_length", object="Body", property="Length")
    check(r.succeeded, f"bind body_length -> Body.Length: {r.message}")
    r = env.run("CFD.ENCLOSURE.BOX", around=["Body"], margins={"side": mm(20)}, subtract_obstacles=True)
    check(r.succeeded, f"CFD.ENCLOSURE.BOX subtract_obstacles: {r.message}")
    consumers = [o.Name for o in body.InList]
    print(f"    Body is used by {consumers}", flush=True)

    r = env.run("PARAM.STUDY.RUN", quiet=True, grid={"body_length": [mm(40.0), mm(50.0)]}, measures=["volume"],
                objects=["Body"])
    table = next((a.payload for a in r.artifacts if a.kind == "parameter_study"), {}) if r.succeeded else {}
    text = r.message + " ".join(str(row.get("reason", "")) for row in table.get("rows", []))
    print(f"    answer: {text[:400]}", flush=True)
    named = [c for c in consumers if c in text]
    check("consumed" in text and named and "instead" in text,
          f"BUG-2297: the study says Body was consumed and names {consumers} to measure instead")

    if consumers:
        r = env.run("PARAM.STUDY.RUN", grid={"body_length": [mm(40.0)]}, measures=["volume"],
                    objects=[consumers[0]])
        rows = next((a.payload for a in r.artifacts if a.kind == "parameter_study"), {}).get("rows", [])
        check(r.succeeded and rows and rows[0]["status"] == "ok",
              f"BUG-2297: naming {consumers[0]} measures it ({r.message})")
    finish("BUG2297")


main()
