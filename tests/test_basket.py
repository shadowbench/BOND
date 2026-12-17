"""Bond on the basket: the full protocol with the basket reader as its unit.

BK1 soak: random users, auction, exits and entries; every epoch the unit is read
    from 12 components x 5 issuers x 3 chains of quotes, with chain outages, lying
    issuers, failed proofs and member-currency crashes. All invariants checked.
BK2 bank run during a crisis: a fifth of users exit 80% of their B in the same
    epoch in which the basket's largest member loses 30%.

Run: python3 -m tests.test_basket  (from the repo root)
"""
import random
from fractions import Fraction as Fr
from ballast.protocol import State, Params, UNIT, ProtocolError
from ballast.basket import Quote, Component, close_epoch_basket

SPEC = [("USD", .22, .004), ("EUR", .18, .004), ("CNY", .12, .003), ("JPY", .08, .006),
        ("GBP", .06, .005), ("INR", .05, .004), ("CHF", .04, .005), ("BRL", .03, .010),
        ("GOLD", .08, .010), ("OIL", .06, .020), ("WHEAT", .04, .018), ("COPPER", .04, .015)]
COMPS = [Component(n, w, 1.0) for n, w, _ in SPEC]
VOL = {n: v for n, _, v in SPEC}


class World:
    """Component prices in basket units (a random walk renormalised so the trimmed basket stays ~1),
    and B's true price in basket units, b."""
    def __init__(self, rng):
        self.rng = rng
        self.rel = {n: 1.0 for n in VOL}

    def step(self, crash=None):
        for n in self.rel:
            self.rel[n] *= 2.718281828 ** self.rng.gauss(0, VOL[n])
        if crash:
            self.rel[crash[0]] *= crash[1]
        # prices are in basket units: the trimmed basket of them is 1 by definition
        from math import log, exp
        from ballast.basket import capped, trimmed_mean
        wts = capped({c.name: c.weight for c in COMPS})
        # the unit is the basket (levels definition): its trimmed mean in basket units is 1
        m = trimmed_mean([log(self.rel[k]) for k in self.rel], [wts[k] for k in self.rel])
        self.rel = {k: v / exp(m) for k, v in self.rel.items()}

    def quotes(self, b, liars=(), outage=(), noise=0.001):
        qs = []
        for n, r in self.rel.items():
            for i in range(5):
                for ch in range(3):
                    if (n, ch) in outage:
                        continue
                    p = r / b * 2.718281828 ** self.rng.gauss(0, noise)
                    if (n, i) in liars:
                        p *= 0.5
                    qs.append(Quote(n, f"i{i}", f"c{ch}", p, 1e6, self.rng.random() > 0.03))
        return qs


def soak(seed, epochs=200, n=8, chained=False):
    rng = random.Random(seed)
    st = State(p=Params(epochs_per_day=1))
    P = Fr(rng.randint(5, 50))
    accts = [f"u{i}" for i in range(n)]
    st.genesis({**{a: rng.randint(10**4, 10**7) * UNIT for a in accts}, "mm": 10**10 * UNIT},
               {**{a: rng.randint(10**3, 10**6) * UNIT for a in accts}, "mm": 10**8 * UNIT}, price=P)
    w = World(rng)
    prev = None
    b = 1.0
    from ballast.basket import ChainedReader, LevelsReader, Guard
    reader = ChainedReader(COMPS) if chained else LevelsReader(COMPS)
    twin = LevelsReader(COMPS)          # same rules, fed clean quotes: the truth to compare with
    guard = Guard()
    stats = dict(epochs=0, safe=0, crashes=0, liars=0)
    day_s0 = st.supply_S()
    for e in range(epochs):
        day_s0 = st.supply_S()
        P = max(Fr(1), P * Fr(rng.randint(97, 103), 100))
        b0, s0 = st.supply_B(), st.supply_S()
        for _ in range(rng.randint(5, 30)):
            a, c = rng.sample(accts, 2)
            r = rng.random()
            try:
                if r < 0.35:
                    st.transfer(a, c, rng.randint(1, max(1, st.B[a] // 5)))
                elif r < 0.5:
                    st.request_exit(a, rng.randint(1, max(1, st.B[a] // 4)))
                elif r < 0.58:
                    st.request_entry(a, rng.randint(1, max(1, st.S[a] // 4)))
                elif r < 0.63:
                    st.cancel_exit(a)
                elif r < 0.66:
                    st.cancel_entry(a)
                elif r < 0.83:
                    st.order_buy_S(a, rng.randint(1, max(1, st.S.get(a, 0) // 10 + 1)),
                                   P * Fr(rng.randint(80, 110), 100))
                else:
                    st.order_sell_S(a, rng.randint(1, max(1, st.S[a] // 6)),
                                    P * Fr(rng.randint(90, 130), 100))
            except ProtocolError:
                pass
        st.order_buy_S("mm", 10**4 * UNIT, P * Fr(99, 100))
        st.order_sell_S("mm", 10**4 * UNIT, P * Fr(101, 100))
        st.order_buy_S("mm", 10 * UNIT, P); st.order_sell_S("mm", 10 * UNIT, P)
        assert (st.supply_B(), st.supply_S()) == (b0, s0)
        crash = None
        if rng.random() < 0.05:
            crash = (rng.choice(list(VOL)), rng.choice([0.5, 0.7, 1.4]))
            stats["crashes"] += 1
        w.step(crash)
        liars = set()
        if rng.random() < 0.2:
            comp = rng.choice(list(VOL)); liars = {(comp, i) for i in rng.sample(range(5), 2)}
            stats["liars"] += 1
        outage = {(n, ch) for n in VOL for ch in range(3) if rng.random() < 0.05}
        b = max(0.95, min(1.02, b * 2.718281828 ** rng.gauss(0, 0.003)))
        t_idx, _ = twin.step(w.quotes(b, noise=0))
        rec, live = close_epoch_basket(st, COMPS, w.quotes(b, liars, outage), prev, reader=reader, guard=guard)
        idx = live[0] if live else None
        if live:
            prev = live
            twin.commit()
        assert min(st.B.values(), default=0) >= 0 and min(st.S.values(), default=0) >= 0
        assert st.supply_B() == b0 - rec.get("exit_filled_B", 0) - rec["reserve_burned"] + rec["b_minted"]
        burned = rec.get("entry_burned_S", 0) + rec["s_dust_burned"] + rec["auction_dust_S"] + rec["buyback_S"]
        assert st.supply_S() == s0 + rec["s_minted"] - burned
        assert rec["s_minted"] <= day_s0 * st.p.g_ppm_per_day // 10**6
        if idx is None:
            assert rec["s_minted"] == 0 and rec["b_minted"] == 0
        else:
            # the reader, under noise, lies and outages, matches its clean twin
            assert abs(idx / t_idx - 1) < 0.02, (seed, e, idx, t_idx)
        stats["epochs"] += 1
        stats["safe"] += idx is None
    return stats


def test_soak_basket(seeds=20):
    tot = {}
    for s in range(seeds):
        for k, v in soak(s).items():
            tot[k] = tot.get(k, 0) + v
    return (f"BK1 all invariants held: {tot['epochs']} epochs over {seeds} worlds, "
            f"{tot['crashes']} member crashes, {tot['liars']} epochs with 2/5 lying issuers, "
            f"{tot['safe']} safe-mode epochs; reader within 2% of a clean twin reader in every live epoch")


def test_bank_run_in_crisis(seed=1, chained=False):
    rng = random.Random(seed)
    st = State(p=Params(epochs_per_day=1))
    users = [f"u{i}" for i in range(50)]
    st.genesis({**{u: 10_000 * UNIT for u in users}, "mm": 10**7 * UNIT},
               {**{u: 100 * UNIT for u in users}, "mm": 10**6 * UNIT}, price=Fr(10))
    w = World(rng)
    prev, log = None, []
    from ballast.basket import ChainedReader, LevelsReader, Guard
    reader = ChainedReader(COMPS) if chained else LevelsReader(COMPS)
    twin = LevelsReader(COMPS)          # same rules, fed clean quotes: the truth to compare with
    guard = Guard()
    for e in range(30):
        st.order_buy_S("mm", 10**4 * UNIT, Fr(99, 10)); st.order_sell_S("mm", 10**4 * UNIT, Fr(101, 10))
        st.order_buy_S("mm", 10 * UNIT, Fr(10)); st.order_sell_S("mm", 10 * UNIT, Fr(10))
        crash = None
        if e == 10:
            for u in users[:10]:
                st.request_exit(u, 8_000 * UNIT)
            crash = ("USD", 0.7)
        w.step(crash)
        b = 0.97 if 10 <= e < 15 else 1.0
        rec, live = close_epoch_basket(st, COMPS, w.quotes(b), prev, reader=reader, guard=guard)
        if live:
            prev = live
        log.append((e, live is not None, rec.get("exit_filled_B", 0) / UNIT, sum(st.exit_q.values()) / UNIT))
    filled = sum(f for _, _, f, _ in log)
    cleared = next(e for e, _, _, q in log if e >= 10 and q == 0)
    safe = [e for e, live, _, _ in log if not live]
    return (f"BK2 bank run (80,000 B) in the epoch the largest member lost 30%: "
            f"{filled:,.0f} B filled, queue empty at epoch {cleared} (run at 10); "
            f"safe-mode epochs: {safe or 'none'}")


if __name__ == "__main__":
    print(test_soak_basket())
    print(test_bank_run_in_crisis())
