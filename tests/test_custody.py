"""Custodian failure. Seven custodians each issue tokenized versions of many basket
members (each member is issued by 5 of the 7, on 3 chains). A failing custodian's
tokens lose half their value in every member it issues, for good.

Compared with an honest twin reader that never sees the failure, we measure the
largest index error and the safe-mode epochs, for 1, 2 and 3 failures, all at once
or one every 5 epochs, with and without custody groups, quarantine on and off.

Run: python3 -m tests.test_custody  (from the repo root)
"""
import random
from math import exp
from centaura.basket import Quote, Component, LevelsReader, Guard

SPEC = [("USD", .22, .004), ("EUR", .18, .004), ("CNY", .12, .003), ("JPY", .08, .006),
        ("GBP", .06, .005), ("INR", .05, .004), ("CHF", .04, .005), ("BRL", .03, .010),
        ("GOLD", .08, .010), ("OIL", .06, .020), ("WHEAT", .04, .018), ("COPPER", .04, .015)]
COMPS = [Component(n, w, 1.0) for n, w, _ in SPEC]
CUST = [f"cust{k}" for k in range(7)]


def issuers_of(j):
    # member j is issued by 5 of the 7 custodians; custodians 0-2 issue nearly everything
    return [CUST[0], CUST[1], CUST[2], CUST[3 + j % 4], CUST[3 + (j + 1) % 4]]


def run(n_fail, staggered, quarantine=True, groups=None, seed=0, epochs=160, t0=40):
    rng = random.Random(seed)
    lp = {n: 0.0 for n, _, _ in SPEC}
    vol = {n: v for n, _, v in SPEC}
    failing = CUST[:n_fail]                      # the custodians that issue the most
    fail_at = {c: t0 + (5 * k if staggered else 0) for k, c in enumerate(failing)}
    rd, twin = LevelsReader(COMPS, groups=groups), LevelsReader(COMPS, groups=groups)
    if not quarantine:
        rd.Q_IN = 10**9
    g, gt = Guard(), Guard()
    prev = prevt = None
    worst, safe = 0.0, 0
    for t in range(epochs):
        for n in lp:
            lp[n] += rng.gauss(0, vol[n])
        qs, qt = [], []
        for j, (n, _, _) in enumerate(SPEC):
            for i in issuers_of(j):
                for ch in range(3):
                    p = exp(lp[n]) * exp(rng.gauss(0, 0.0005))
                    qt.append(Quote(n, i, f"c{ch}", p, 1e6))
                    bad = i in fail_at and t >= fail_at[i]
                    qs.append(Quote(n, i, f"c{ch}", p * (0.5 if bad else 1.0), 1e6))
        i_t, inf_t = twin.step(qt)
        acc_t = gt.check(prevt[0] if prevt else None, i_t, {"rel": prevt[1]["price"]} if prevt else None,
                         dict(inf_t, rel=inf_t.get("price", {})))
        if acc_t is not None:
            twin.commit(); prevt = (i_t, inf_t)
        i_a, inf_a = rd.step(qs)
        acc = g.check(prev[0] if prev else None, i_a, {"rel": prev[1]["price"]} if prev else None,
                      dict(inf_a, rel=inf_a.get("price", {}))) if i_a is not None else None
        if acc is not None:
            rd.commit(); prev = (i_a, inf_a)
        elif t >= t0:
            safe += 1
        if t >= t0 and acc is not None and prevt:
            worst = max(worst, abs(i_a / prevt[0] - 1))
    return worst, safe


def test_custody(seeds=10):
    rows = []
    for label, n, stag, q, groups in [
        ("1 custodian fails", 1, False, True, None),
        ("2 fail at once", 2, False, True, None),
        ("3 fail at once", 3, False, True, None),
        ("3 fail at once, same custody group", 3, False, True, {c: "bankA" for c in CUST[:3]}),
        ("3 fail one every 5 epochs, no quarantine", 3, True, False, None),
        ("3 fail one every 5 epochs, quarantine", 3, True, True, None),
    ]:
        res = [run(n, stag, q, groups, seed=s) for s in range(seeds)]
        w = max(r[0] for r in res)
        sm = sum(r[1] for r in res) / seeds
        rows.append(f"  {label:45s} worst index error {100 * w:6.2f}%   safe-mode epochs {sm:5.1f} of 120")
    return "CU custodian failure (7 custodians, each member issued by 5; failed tokens lose half):\n" + "\n".join(rows)


if __name__ == "__main__":
    print(test_custody())
