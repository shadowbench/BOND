"""Parameter sensitivity: how each guarantee depends on the reader's and the
stabilizer's thresholds, one at a time around the defaults and jointly at random.

Metrics (each on fixed seeds, so configurations are compared on the same worlds):
  push_err   median index error from a one-epoch x1.3 push on 18% of the weight (after the guard)
  creep_err  largest index error while a 23%-weight set creeps +0.5%/epoch (held)
  false_safe safe-mode epochs in 300 honest epochs (guard false alarms)
  custody2   largest index error when 2 of 5 custodians fail in every member at once
  custody3   largest index error when 3 of 5 fail, in epochs whose price was used (safe-mode epochs use none)
  pump_gain  entrant's gain over fair value after one self-trade at 10x the price (an honest entry at a 1% premium gains ~0.01)
  crash_lag  exit value paid during a 50% one-day S crash, at the true price, minus 1 (negative = exiters underpaid)

Run: python3 -m tests.sweep_params  (from the repo root)
"""
import random, sys, json
from math import exp
from fractions import Fraction as Fr
import centaura.basket as bk
from tests._mm import beat, tick
from centaura.basket import Quote, Component, LevelsReader, Guard
from centaura.protocol import State, Params, UNIT, ProtocolError

SPEC = [("USD", .22, .004), ("EUR", .18, .004), ("CNY", .12, .003), ("JPY", .08, .006),
        ("GBP", .06, .005), ("INR", .05, .004), ("CHF", .04, .005), ("BRL", .03, .010),
        ("GOLD", .08, .010), ("OIL", .06, .020), ("WHEAT", .04, .018), ("COPPER", .04, .015)]
COMPS = [Component(n, w, 1.0) for n, w, _ in SPEC]
VOL = {n: v for n, _, v in SPEC}

READER = dict(AGREE=0.02, CAP=0.20, TRIM=0.25, JUMP=0.01, BROAD=0.75, CONFIRM=3, WINDOW=5)
STAB = dict(ref_step_ppm=50_000, price_window=5, g_ppm_per_day=20_000)


def set_reader(cfg):
    for k in ("AGREE", "CAP", "TRIM", "JUMP", "BROAD"):
        setattr(bk, k, cfg[k])
    bk.Guard.CONFIRM, bk.Guard.WINDOW = cfg["CONFIRM"], cfg["WINDOW"]


def _walk(rng):
    lp = {n: 0.0 for n in VOL}
    while True:
        for n in lp:
            lp[n] += rng.gauss(0, VOL[n])
        yield {n: exp(v) for n, v in lp.items()}


def _q(prices, push=(), f=1.0, fail=(), issuers=5):
    out = []
    for n, p in prices.items():
        for i in range(issuers):
            for c in range(3):
                x = p * (f if (n in push and i < 3) else 1.0) * (0.5 if i in fail else 1.0)
                out.append(Quote(n, f"i{i}", f"c{c}", x, 1e6))
    return out


def _pair(seed, epochs, attack):
    """Run attacked and honest readers on the same prices; attack(t, prices) -> quotes."""
    rng = random.Random(seed)
    w = _walk(rng)
    ra, rh, ga, gh = LevelsReader(COMPS), LevelsReader(COMPS), Guard(), Guard()
    pa = ph = None
    errs, safe = [], 0
    for t in range(epochs):
        pr = next(w)
        ih, infh = rh.step(_q(pr))
        if gh.check(ph[0] if ph else None, ih, {"rel": ph[1]["price"]} if ph else None, dict(infh, rel=infh.get("price", {}))) is not None:
            rh.commit(); ph = (ih, infh)
        ia, infa = ra.step(attack(t, pr))
        acc = ga.check(pa[0] if pa else None, ia, {"rel": pa[1]["price"]} if pa else None,
                       dict(infa, rel=infa.get("price", {}))) if ia is not None else None
        if acc is not None:
            ra.commit(); pa = (ia, infa)
            if ph:                       # error of a price actually used (safe-mode epochs use none)
                errs.append((t, abs(pa[0] / ph[0] - 1)))
        else:
            safe += 1
    return errs, safe


def reader_metrics(cfg, seeds=6):
    set_reader(cfg)
    push = sorted(next((e for t, e in _pair(s, 201, lambda t, p: _q(p, {"GBP", "INR", "CHF", "BRL"}, 1.3) if t == 200 else _q(p))[0] if t == 200), 0.0)
                  for s in range(seeds))   # 0.0 when the guard refused the pushed epoch (no price used)
    creep = max(max([e for t, e in _pair(s, 300, lambda t, p: _q(p, {"GOLD", "OIL", "WHEAT", "INR"}, 1.005 ** max(0, t - 100)))[0] if t >= 100] or [0])
                for s in range(seeds))
    false_safe = sum(_pair(s, 300, lambda t, p: _q(p))[1] for s in range(seeds)) / seeds
    c2 = max(max([e for t, e in _pair(s, 120, lambda t, p: _q(p, fail=(0, 1) if t >= 40 else ()))[0] if t >= 40] or [0]) for s in range(seeds))
    c3 = max(max([e for t, e in _pair(s, 120, lambda t, p: _q(p, fail=(0, 1, 2) if t >= 40 else ()))[0] if t >= 40] or [0]) for s in range(seeds))
    return dict(push_err=push[len(push) // 2], creep_err=creep, false_safe=false_safe, custody2=c2, custody3=c3)


def stab_metrics(cfg):
    p = Params(ref_step_ppm=cfg["ref_step_ppm"], price_window=cfg["price_window"], g_ppm_per_day=cfg["g_ppm_per_day"])
    # pump: one self-cross at 10x, then entries for 6 epochs at 1% premium
    st = State(p=p)
    st.genesis({"att": 10**8 * UNIT, "mm": 10**10 * UNIT}, {"att": 10**7 * UNIT, "mm": 10**8 * UNIT}, price=Fr(10))
    fair = got = 0
    for e in range(7):
        b0 = st.B["att"]                 # before its orders: escrow returned is not a gain
        st.order_buy_S("mm", 10**5 * UNIT, Fr(99, 10)); st.order_sell_S("mm", 10**5 * UNIT, Fr(101, 10))
        beat(st, "mm", Fr(10))
        if e == 0:
            st.order_buy_S("att", 2 * 10**5 * UNIT, Fr(100)); st.order_sell_S("att", 2 * 10**5 * UNIT, Fr(100))
        if e >= 1:
            s_in = min(st.S["att"], 10**6 * UNIT)
            st.request_entry("att", s_in)
        rec = st.close_epoch_auction(101 * UNIT // 100)
        burned = rec.get("entry_burned_S", 0)
        if burned:
            got += st.B["att"] - b0
            fair += burned * 10          # S at its true 10 B; B minted at the peg (an honest entrant at a 1% premium gains ~1%)
    pump_gain = got / fair - 1 if fair else 0.0
    # crash lag: S falls from 10 to 5 in one day and stays; exits paid at the lagging reference
    st = State(p=p)
    st.genesis({"x": 10**8 * UNIT, "mm": 10**10 * UNIT}, {"mm": 10**8 * UNIT}, price=Fr(10))
    st.request_exit("x", 10**6 * UNIT)
    paid_val = 0.0; paid_B = 0
    for e in range(45):                # v0.9: claims are paid in daily tranches; value each at the true price
        P = Fr(10) if e == 0 else Fr(5)
        st.order_buy_S("mm", 10**5 * UNIT, tick(P * Fr(99, 100))); st.order_sell_S("mm", 10**5 * UNIT, tick(P * Fr(101, 100)))
        beat(st, "mm", P)
        rec = st.close_epoch_auction(UNIT * 99 // 100)
        paid_B += rec.get("claim_paid_B", 0); paid_val += rec["s_minted"] * float(P)
    filled = paid_B
    crash_lag = paid_val / filled - 1 if filled else 0.0
    return dict(pump_gain=pump_gain, crash_lag=crash_lag)


def main():
    out = {"baseline": {**reader_metrics(READER), **stab_metrics(STAB)}}
    grid = dict(AGREE=[0.01, 0.05], CAP=[0.15, 0.30], TRIM=[0.15, 0.35], JUMP=[0.005, 0.02], BROAD=[0.6, 0.9],
                CONFIRM=[2, 4])
    for k, vals in grid.items():
        for v in vals:
            cfg = dict(READER, **{k: v})
            if k == "CONFIRM":
                cfg["WINDOW"] = {2: 3, 4: 7}[v]
            out[f"{k}={v}"] = reader_metrics(cfg)
    for k, vals in dict(ref_step_ppm=[20_000, 100_000, 200_000], price_window=[3, 9], g_ppm_per_day=[10_000, 50_000]).items():
        for v in vals:
            out[f"{k}={v}"] = stab_metrics(dict(STAB, **{k: v}))
    rng = random.Random(7)
    joint = []
    for j in range(25):
        cfg = dict(AGREE=rng.choice([0.01, 0.02, 0.03]), CAP=rng.choice([0.15, 0.2, 0.25]), TRIM=rng.choice([0.2, 0.25, 0.3]),
                   JUMP=rng.choice([0.0075, 0.01, 0.015]), BROAD=rng.choice([0.7, 0.75, 0.8]), CONFIRM=3, WINDOW=5)
        joint.append((cfg, reader_metrics(cfg, seeds=4)))
    set_reader(READER)
    out["joint"] = joint
    return out


if __name__ == "__main__":
    res = main()
    json.dump(res, open("results_sweep.json", "w"), indent=1, default=str)
    for k, v in res.items():
        if k != "joint":
            print(f"{k:22s} " + "  ".join(f"{m}={x:.4f}" for m, x in v.items()))
    j = res["joint"]
    worst = {m: max(r[m] for _, r in j) for m in j[0][1]}
    print("joint (25 random configs near defaults): worst " + "  ".join(f"{m}={x:.4f}" for m, x in worst.items()))
