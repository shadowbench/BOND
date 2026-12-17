"""Property tests for Ballast's four guarantees, on random adversarial runs.

Run: python3 -m tests.test_guarantees  (from the repo root)
Each test runs many random scenarios and asserts the guarantee every epoch.
"""
import random, copy
from ballast.protocol import State, Params, UNIT, ProtocolError

N_RUNS = 300


def random_state(rng, n=8, epd=None):
    p = Params(epochs_per_day=epd or rng.choice([1, 4, 24]))
    st = State(p=p)
    st.genesis({f"a{i}": rng.randint(1, 10**6) * UNIT for i in range(n)},
               {f"a{i}": rng.randint(1, 10**5) * UNIT for i in range(n)})
    return st


def random_actions(rng, st, k):
    accts = list(st.B)
    for _ in range(k):
        a, b = rng.sample(accts, 2)
        r = rng.random()
        try:
            if r < 0.5:
                st.transfer(a, b, rng.randint(1, max(1, st.B.get(a, 0) // 3)))
            elif r < 0.75:
                st.request_exit(a, rng.randint(1, max(1, st.B.get(a, 0) // 2)))
            elif r < 0.85:
                st.request_entry(a, rng.randint(1, max(1, st.S.get(a, 0) // 2)))
            elif r < 0.92:
                st.cancel_exit(a)
            else:
                st.cancel_entry(a)
        except ProtocolError:
            pass


def random_prices(rng):
    # adversarial feed: S can crash by 99%, B can sit anywhere in [0.5, 1.5]
    return rng.randint(UNIT // 100, 100 * UNIT), rng.randint(UNIT // 2, 3 * UNIT // 2)


# ---------- T1: bounded dilution ----------
def test_bounded_dilution():
    worst = 0.0
    for seed in range(N_RUNS):
        rng = random.Random(seed)
        st = random_state(rng)
        epd, g = st.p.epochs_per_day, st.p.g_ppm_per_day
        for day in range(10):
            s0 = st.supply_S()
            for _ in range(epd):
                random_actions(rng, st, 20)
                st.close_epoch(*random_prices(rng))
            s1 = st.supply_S()
            assert s1 <= s0 + s0 * g // 10**6, (seed, day, s0, s1)
            worst = max(worst, s1 / s0 - 1)
    return f"T1 bounded dilution: max daily S growth {worst:.4%} (cap 2%)"


# ---------- T2: order and timing inside an epoch do not matter ----------
def test_order_independence():
    for seed in range(N_RUNS):
        rng = random.Random(10_000 + seed)
        base = random_state(rng, epd=1)
        reqs = [(a, rng.randint(1, base.B[a] // 4)) for a in base.B
                for _ in range(rng.randint(0, 3))]
        price = random_prices(rng)
        outcomes = []
        for trial in range(4):
            st = copy.deepcopy(base)
            order = reqs[:]
            random.Random(trial).shuffle(order)
            for a, x in order:
                try:
                    st.request_exit(a, x)
                except ProtocolError:
                    pass
            st.close_epoch(*price)
            outcomes.append((st.S, st.B, st.exit_q))
        assert all(o == outcomes[0] for o in outcomes), seed
    return "T2 order independence: identical outcome under 4 shuffles, all runs"


# ---------- T2b: equal treatment across the queue ----------
def test_equal_fill_ratio():
    worst = 0.0
    for seed in range(N_RUNS):
        rng = random.Random(20_000 + seed)
        st = random_state(rng, epd=1)
        for a in st.B:
            st.request_exit(a, rng.randint(1, st.B[a]))
        q0 = dict(st.exit_q)
        st.close_epoch(rng.randint(UNIT // 100, UNIT), UNIT)   # S crashed: scarce fills
        ratios = [(q0[a] - st.exit_q.get(a, 0)) / q0[a] for a in q0]
        Q = sum(q0.values())
        spread = max(ratios) - min(ratios)
        # rounding gives at most 1 micro-unit per account
        assert spread <= max(1 / q for q in q0.values()) + 1e-12, (seed, spread)
        worst = max(worst, spread)
    return f"T2b equal treatment: max fill-ratio spread {worst:.2e} (rounding only)"


# ---------- T3: conservation ----------
def test_conservation():
    for seed in range(N_RUNS):
        rng = random.Random(30_000 + seed)
        st = random_state(rng)
        for _ in range(30):
            b0, s0 = st.supply_B(), st.supply_S()
            random_actions(rng, st, 20)
            assert (st.supply_B(), st.supply_S()) == (b0, s0), seed  # actions move, never create
            b0, s0 = st.supply_B(), st.supply_S()
            rec = st.close_epoch(*random_prices(rng))
            assert st.supply_B() == b0 - rec.get("exit_filled_B", 0) - rec["reserve_burned"] + rec["b_minted"], seed
            assert st.supply_S() == s0 + rec["s_minted"] - rec.get("entry_burned_S", 0), seed
            assert min(st.B.values(), default=0) >= 0 and min(st.S.values(), default=0) >= 0
    return "T3 conservation: every B and S unit accounted for, every epoch"


# ---------- T4: trading with yourself never earns ----------
def test_no_wash_profit():
    """One actor controls three accounts and wash-trades among them while
    honest users pay fees and expansion pays seigniorage into the pool.
    The actor's wash trading changes its B by -fees + refund, and every
    refund is at most the fees that account paid, so the net is <= 0."""
    worst_net = None
    for seed in range(N_RUNS):
        rng = random.Random(40_000 + seed)
        st = random_state(rng, n=10, epd=1)
        mine = ["a0", "a1", "a2"]
        for _ in range(15):
            for _ in range(rng.randint(1, 40)):
                a, b = rng.sample(mine, 2)
                try:
                    st.transfer(a, b, rng.randint(1, max(1, st.B[a] // 2)))
                except ProtocolError:
                    pass
            for o in [f"a{i}" for i in range(3, 10)]:
                try:
                    st.transfer(o, rng.choice([x for x in st.B if x != o and x not in mine]),
                                rng.randint(1, max(1, st.B[o] // 5)))
                    st.request_entry(o, rng.randint(1, max(1, st.S[o] // 3)))
                except ProtocolError:
                    pass
            rec = st.close_epoch(rng.randint(UNIT, 10 * UNIT), 6 * UNIT // 5)
            for who, (r, f) in rec["refund_by"].items():
                assert r <= f, (seed, who, r, f)
            net = sum(r - f for w, (r, f) in rec["refund_by"].items() if w in mine)
            assert net <= 0, (seed, net)
            worst_net = net if worst_net is None else max(worst_net, net)
    return f"T4 no wash profit: actor's best net from wash trading {worst_net} micro-B (<= 0)"


if __name__ == "__main__":
    for t in [test_bounded_dilution, test_order_independence, test_equal_fill_ratio,
              test_conservation, test_no_wash_profit]:
        print(t())
