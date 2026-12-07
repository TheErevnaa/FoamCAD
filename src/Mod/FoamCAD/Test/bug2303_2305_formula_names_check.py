# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2303 / 2305 native check (FoamCADCmd): parameters named R, Rv, Pa, r_, inletMain work in formulas,
and a formula naming an unregistered parameter is flagged when it is registered.
Run:  FoamCADCmd Test/bug2303_2305_formula_names_check.py
"""
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001


def main():
    env = Env("bug2303")
    # `r_` is not here: export names are lower_snake_case, so it IS `r` and cannot be registered beside `R`
    names = ["R", "A", "Rv", "Pa", "inletMain"]
    for name in names:
        r = env.run("PARAM.REGISTER", name=name, value=mm(2.0))
        check(r.succeeded, f"register {name!r}: {r.message}")
    r = env.run("PARAM.REGISTER", name="Rn", formula="0.5*R + Rv + Pa + inletMain")
    check(r.succeeded, f"a formula over display names registers: {r.message}")
    check(not any("not defined" in w for w in r.warnings), "no unresolved-name warning for resolvable names")
    r = env.run("PARAM.SET", parameter="R", value=mm(8.0), rebuild=True)
    check(r.succeeded, f"PARAM.SET of R re-evaluates the dependent formula: {r.message}")
    clash = env.run("PARAM.REGISTER", name="r_", value=mm(2.0))
    check(not clash.succeeded and "already used" in clash.message,
          f"r_ beside R is refused as one export name, not silently shadowed: {clash.message}")
    alone = Env("bug2303b")
    r = alone.run("PARAM.REGISTER", name="r_", value=mm(2.0))
    check(r.succeeded, f"register 'r_' on its own: {r.message}")
    r = alone.run("PARAM.REGISTER", name="Twice", formula="2*r_")
    check(r.succeeded and not r.warnings, f"a formula over r_ registers without a warning: {r.message}")
    r = env.run("PARAM.REGISTER", name="Typo", formula="0.5*Rr", quiet=True)
    check(not r.succeeded and "rr" in r.message.lower() and "not defined" in r.message,
          f"a formula naming nothing registered is refused at registration: {r.message}")
    # with its dimension declared a forward reference is allowed, and registration says what is still missing
    r = env.run("PARAM.REGISTER", name="Typo", formula="0.5*Rr", dimension="length")
    check(r.succeeded and any("rr" in w.lower() for w in r.warnings),
          f"a declared-dimension formula naming nothing registered warns at registration (warnings: {list(r.warnings)})")
    finish("BUG2303_2305")


main()
