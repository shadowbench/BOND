"""Property tests for Centaura's four guarantees, on random adversarial runs.

Run: python3 -m tests.test_guarantees  (from the repo root)
Each test runs many random scenarios and asserts the guarantee every epoch.
"""
import random, copy
from centaura.protocol import State, Params, UNIT, ProtocolError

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
        base.p = Params(epochs_per_day=1, vest_days=1)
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
            assert st.supply_S() == s0 + rec["s_minted"] - rec.get("entry_burned_S", 0) - rec["s_dust_burned"], seed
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
            for who, (r, c, paid) in rec["refund_by"].items():
                assert r <= c, (seed, who, r, c)
            net = sum(r - paid for w, (r, c, paid) in rec["refund_by"].items() if w in mine)
            assert net <= 0, (seed, net)
            worst_net = net if worst_net is None else max(worst_net, net)
    return f"T4 no wash profit: actor's best net from wash trading {worst_net} micro-B (<= 0)"



# ---------- T2c (v0.8): every exit is paid at its own epoch's price ----------
def test_own_price_exits():
    """T2c (v0.9). An exit is a claim on B value, paid in daily tranches, each
    converted to S at that epoch's price. Checks, every epoch: the S minted is
    the value paid divided by this epoch's price (rounded down per claim); no
    B value is created or lost (filled = paid + still owed + settled dust worth
    under one micro-S per claim); and no claim is paid ahead of its schedule."""
    worst = 0.0
    checked = 0
    for seed in range(N_RUNS):
        rng = random.Random(60_000 + seed)
        st = random_state(rng, n=8, epd=rng.choice([1, 4]))
        price = rng.randint(5 * UNIT, 50 * UNIT)
        filled_tot = paid_tot = 0
        for _ in range(60):
            for a in rng.sample(list(st.B), rng.randint(0, 3)):
                try:
                    st.request_exit(a, rng.randint(1, max(1, st.B[a] // 3)))
                except ProtocolError:
                    pass
            price = max(UNIT // 100, price * rng.randint(70, 105) // 100)
            n_claims = len(st.vest)
            rec = st.close_epoch(price, UNIT * 9 // 10)
            filled_tot += rec["exit_filled_B"]
            paid_tot += rec["claim_paid_B"]
            owed = st.claims_B()
            dust = filled_tot - paid_tot - owed
            assert 0 <= dust <= (st.epoch + 1) * 8 * (price // UNIT + 1), (seed, dust)
            if rec["claim_paid_B"]:
                exact = rec["claim_paid_B"] * UNIT / price
                assert exact - n_claims - 1 <= rec["s_minted"] <= exact + 1e-9, (seed, rec["s_minted"], exact)
                worst = max(worst, abs(rec["s_minted"] / exact - 1))
                checked += 1
            span = st.p.vest_days * st.p.epochs_per_day
            for who, total, paid, start in st.vest:
                assert paid <= total * min(span, max(0, st.epoch - start)) // span + 1, (seed, "ahead of schedule")
    return (f"T2c own-price tranches: {checked} epochs of payments, each converted at that epoch's price "
            f"(worst rounding {worst:.1e}); value conserved, nothing paid ahead of schedule")


# ---------- T5: exit-time bound ----------
def test_exit_time_bound():
    """If S's price stays >= p_min and the total queue never exceeds Q_max,
    each epoch fills at least a = min(1, cap_epoch*p_min/Q_max) of every
    request, so a request is (1-eps) filled within ln(eps)/ln(1-a) epochs."""
    import math
    worst_ratio = 0.0
    for seed in range(100):
        rng = random.Random(70_000 + seed)
        st = random_state(rng, n=5, epd=1)
        for a in list(st.B):
            st.request_exit(a, st.B[a] // 2)
        Qmax = sum(st.exit_q.values())
        p_min = rng.randint(UNIT // 10, 10 * UNIT)
        S0 = st.supply_S()
        a_bound = min(1.0, (S0 * st.p.g_ppm_per_day // 10**6) * p_min / UNIT / Qmax)
        target = "a0"; q0 = st.exit_q[target]
        eps = 0.01
        bound = math.inf if a_bound <= 0 else (1 if a_bound >= 1 else math.ceil(math.log(eps) / math.log(1 - a_bound)))
        k = 0
        while st.exit_q.get(target, 0) > eps * q0 and k < 10_000:
            st.close_epoch(rng.randint(p_min, 2 * p_min), UNIT)
            k += 1
        assert k <= bound + 1, (seed, k, bound)
        worst_ratio = max(worst_ratio, k / (bound + 1))
    return f"T5 exit-time bound: actual epochs to 99% fill never above the bound (max {worst_ratio:.2f} of it)"


# ---------- T6: a lying price feed can do only bounded harm ----------
def test_feed_damage_bound():
    """Any sequence of feed prices, however false, mints at most G of S supply
    per day and at most E of B supply per day."""
    for seed in range(N_RUNS):
        rng = random.Random(80_000 + seed)
        st = random_state(rng)
        epd = st.p.epochs_per_day
        for day in range(8):
            b0, s0 = st.supply_B(), st.supply_S()
            mb = ms = 0
            for _ in range(epd):
                random_actions(rng, st, 25)
                for a in st.S:
                    try:
                        st.request_entry(a, max(1, st.S[a] // 4))
                    except ProtocolError:
                        pass
                feed = (rng.choice([1, UNIT // 1000, 10**4 * UNIT]), rng.choice([1, 10 * UNIT, UNIT]))
                rec = st.close_epoch(*feed)
                mb += rec["b_minted"]; ms += rec["s_minted"]
            assert ms <= s0 * st.p.g_ppm_per_day // 10**6 + 0, (seed, day)
            assert mb <= b0 * st.p.e_ppm_per_day // 10**6, (seed, day)
    return "T6 feed-damage bound: absurd prices never minted more than the daily caps"



# ---------- T7 (v0.8): nobody's queue delays anybody's payout ----------
def test_no_payout_delay():
    """A whale keeps the exit queue full for hundreds of epochs. A small exiter
    filled in epoch k starts receiving S in epoch k+1 regardless (red-team
    finding 11: under episode pooling it waited for the whole episode)."""
    worst = 0
    for seed in range(100):
        rng = random.Random(90_000 + seed)
        st = random_state(rng, n=6, epd=rng.choice([1, 4]))
        whale, small = list(st.B)[0], list(st.B)[1]
        st.request_exit(whale, st.B[whale])
        st.request_exit(small, max(1, st.B[small] // 10))
        first_fill = first_pay = None
        for k in range(200):
            s0 = st.S.get(small, 0)
            rec = st.close_epoch(rng.randint(UNIT // 100, UNIT), UNIT)
            if first_fill is None and any(v[0] == small for v in st.vest):
                first_fill = k
            if first_fill is not None and st.S.get(small, 0) > s0:
                first_pay = k
                break
        assert first_fill is not None and first_pay is not None, seed
        worst = max(worst, first_pay - first_fill)
        assert first_pay - first_fill <= 1, (seed, first_fill, first_pay)
    return f"T7 no payout delay: S reached a small exiter at most {worst} epoch(s) after its fill, whatever the whale did"


# ---------- T4b: merchants earn, colluders do not ----------
def test_payee_rewards():
    """Each fee's refund right is split between payer and payee. For any group
    of accounts: refunds <= fees the group paid + the payee share of fees
    outsiders paid to it. A group trading only among itself never profits;
    a merchant paid by customers earns."""
    merchant_gain = 0
    for seed in range(N_RUNS):
        rng = random.Random(95_000 + seed)
        st = random_state(rng, n=10, epd=1)
        group = set(rng.sample(list(st.B), rng.randint(1, 4)))
        outsiders = [a for a in st.B if a not in group]
        paid_in = 0
        for _ in range(rng.randint(5, 60)):
            a, b = rng.sample(list(st.B), 2)
            fee_before = st.pool
            try:
                st.transfer(a, b, rng.randint(1, max(1, st.B[a] // 3)))
            except ProtocolError:
                continue
            fee = st.pool - fee_before
            if a not in group and b in group:
                paid_in += fee * st.p.payee_share_ppm // 10**6
        for o in outsiders:                       # seigniorage into the pool
            try:
                st.request_entry(o, max(1, st.S[o] // 3))
            except ProtocolError:
                pass
        rec = st.close_epoch(rng.randint(UNIT, 10 * UNIT), 6 * UNIT // 5)
        got = sum(r for w, (r, c, paid) in rec["refund_by"].items() if w in group)
        paid = sum(paid for w, (r, c, paid) in rec["refund_by"].items() if w in group)
        assert got <= paid + paid_in, (seed, got, paid, paid_in)
        if paid_in == 0:
            assert got <= paid, (seed, "collusion profited")
        merchant_gain = max(merchant_gain, got - paid)
    return f"T4b payee rewards: no group got more than it paid plus its customers' share; best merchant gain {merchant_gain / UNIT:,.0f} B"


if __name__ == "__main__":
    for t in [test_bounded_dilution, test_order_independence, test_equal_fill_ratio,
              test_conservation, test_no_wash_profit, test_own_price_exits,
              test_exit_time_bound, test_feed_damage_bound, test_no_payout_delay, test_payee_rewards]:
        print(t())
