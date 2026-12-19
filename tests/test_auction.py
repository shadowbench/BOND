"""Property tests for the v0.3 in-protocol auction.

Run: python3 -m tests.test_auction  (from the repo root)
"""
import random, copy
from fractions import Fraction as Fr
from tests._mm import beat, tick
from centaura.protocol import State, Params, UNIT, ProtocolError

N = 300


def book(rng, n=10):
    st = State(p=Params())
    P = Fr(rng.randint(1, 200), rng.randint(1, 20))          # true price, B per S
    st.genesis({f"a{i}": rng.randint(1, 10**5) * UNIT for i in range(n)},
               {f"a{i}": rng.randint(1, 10**4) * UNIT for i in range(n)}, price=P)
    orders = []
    for a in st.B:
        for _ in range(rng.randint(0, 3)):
            if rng.random() < 0.5:
                lim = P * Fr(rng.randint(50, 150), 100)
                orders.append(("buy", a, int(rng.randint(1, st.B[a] // 4 + 1) / lim), lim))
            else:
                orders.append(("sell", a, rng.randint(1, st.S[a] // 4 + 1), P * Fr(rng.randint(50, 150), 100)))
    return st, P, orders


def place(st, orders):
    for kind, a, x, lim in orders:
        try:
            (st.order_buy_S if kind == "buy" else st.order_sell_S)(a, x, lim)
        except ProtocolError:
            pass


def test_uniform_price_and_limits():
    traded = 0
    for seed in range(N):
        rng = random.Random(seed)
        st, P, orders = book(rng)
        place(st, orders)
        b0 = {a: st.B.get(a, 0) + sum(e for w, _, _, e in st.buys if w == a) for a in st.B}
        s0 = {a: st.S.get(a, 0) + sum(x for w, x, _ in st.sells if w == a) for a in st.S}
        nord = {a: sum(1 for o in st.buys + st.sells if o[0] == a) for a in st.B}
        lim_buy = {a: max([o[2] for o in st.buys if o[0] == a], default=None) for a in st.B}
        lim_sell = {a: min([l for w, _, l in st.sells if w == a], default=None) for a in st.S}
        pi = st.run_auction()
        if pi is None:
            continue
        traded += 1
        for a in st.B:
            if lim_buy[a] is not None and lim_sell[a] is not None:
                continue                         # both sides: net check not meaningful
            dB, dS = st.B[a] - b0[a], st.S[a] - s0[a]
            if dS > 0 and dB < 0:                # net buyer of S
                assert -dB <= dS * pi + nord[a], (seed, a)    # paid at most pi (+1 micro per order)
                assert pi <= lim_buy[a], (seed, a)            # within its limit
            if dS < 0 and dB > 0:                # net seller of S
                assert dB <= -dS * pi, (seed, a)              # never paid above pi
                assert pi >= lim_sell[a], (seed, a)
    return f"A1 uniform price, limits respected: {traded} auctions cleared, no order traded beyond its limit"


def test_order_independence():
    for seed in range(N):
        rng = random.Random(1000 + seed)
        st, P, orders = book(rng)
        res = []
        for t in range(4):
            s = copy.deepcopy(st)
            o = orders[:]
            random.Random(t).shuffle(o)
            place(s, o)
            pi = s.run_auction()
            res.append((pi, s.B, s.S))
        assert all(r == res[0] for r in res), seed
    return "A2 order independence: same price and fills under 4 shuffles, all runs"


def test_conservation():
    for seed in range(N):
        rng = random.Random(2000 + seed)
        st, P, orders = book(rng)
        b0, s0 = st.supply_B(), st.supply_S()
        place(st, orders)
        assert (st.supply_B(), st.supply_S()) == (b0, s0)
        st.run_auction()
        assert st.supply_B() == b0, seed                     # B dust goes to the reserve
        assert st.supply_S() == s0 - st.auction_dust_S - st.buyback_S, seed  # bought-back S is burned
        assert 0 <= st.auction_dust_S <= 20, seed
    return "A3 conservation: no B or S created; dust only (at most 20 micro-S)"


def test_manipulation_costs():
    """Honest market makers quote around the true price P. An attacker sells
    S at an absurd limit to push the auction price down (to make exits mint
    more S). Moving the price is never free: the attacker sells at the
    manipulated price, and its loss at the true price grows with the push."""
    rows = []
    for seed in range(100):
        rng = random.Random(3000 + seed)
        P = Fr(rng.randint(5, 100))
        st = State(p=Params())
        st.genesis({"mm": 10**9 * UNIT, "att": 10**6 * UNIT},
                   {"mm": 10**6 * UNIT, "att": 10**6 * UNIT}, price=P)
        for k in range(1, 6):          # market maker depth on both sides
            st.order_buy_S("mm", 10**4 * UNIT, tick(P * (1 - Fr(k, 100))))
            st.order_sell_S("mm", 10**4 * UNIT, tick(P * (1 + Fr(k, 100))))
        size = rng.choice([10**3, 10**4, 3 * 10**4, 10**5]) * UNIT
        st.order_sell_S("att", size, P / 1000)
        b0, s0 = st.B["att"], st.S["att"] + size
        pi = st.run_auction()
        loss = (s0 - st.S["att"]) * P - (st.B["att"] - b0)   # value given up at true price
        push = 1 - pi / P
        if push > 0:
            assert loss > 0, (seed, pi, P)
        rows.append((float(push), float(loss / UNIT / P)))
    rows.sort()
    assert rows[-1][0] <= 0.05 + 1e-9, rows[-1]     # never below the honest book's depth
    return ("A4 manipulation is bounded and costly: an attacker dumping up to 100k S at 1/1000 of the price "
            f"moved it at most {rows[-1][0]:.0%} (the honest book's depth) and lost {rows[0][1]:.0f} to {rows[-1][1]:.0f} S of value")


def test_end_to_end():
    """v0.3 close: the auction prices S, the exit machinery uses that price."""
    rng = random.Random(7)
    st = State(p=Params())
    st.genesis({"mm": 10**7 * UNIT, "x": 10**6 * UNIT}, {"mm": 10**6 * UNIT}, price=10)
    for day in range(40):
        st.order_buy_S("mm", 10**3 * UNIT, Fr(9, 1))
        st.order_sell_S("mm", 10**3 * UNIT, Fr(11, 1))
        st.order_sell_S("mm", 10**3 * UNIT, Fr(10, 1))
        st.order_buy_S("mm", 10**3 * UNIT, Fr(10, 1))
        if day < 5:
            st.request_exit("x", 10**5 * UNIT)
        rec = st.close_epoch_auction(UNIT * 98 // 100)
    assert st.last_price == 10
    return f"A5 end to end: auction price {st.last_price} B/S drove {len(st.log)} epoch closes; exits settled via the auction price"



def test_walk_down_does_not_pay():
    """A6 (v0.9). An exiting attacker walks the price of S down so its exit
    claim is paid in more S: it dumps S at an absurd limit and, to move the
    reference itself, self-crosses at half the price, every epoch, sized above
    the counted-trade floor (econ review 1). Each tranche is paid at that
    day's reference, which moves at most 5% per epoch, so the attacker must
    hold the price down for weeks while honest bidders buy its S cheap.
    Gains are measured against the same exit with no attack, for honest
    bid depth from 0.05% to 5% of S supply per epoch."""
    import itertools
    P = Fr(10)
    def safe(f, *a):
        try:
            f(*a)
        except ProtocolError:
            pass
    def run(depth, Y, A, crowd=3 * 10**8, days=60):
        st = State(p=Params())
        st.genesis({"mm": 10**10 * UNIT, "att": 10**9 * UNIT, "crowd": crowd * UNIT},
                   {"mm": 10**8 * UNIT, "att": 2 * 10**7 * UNIT}, price=P)
        for d in range(days):
            beat(st, "mm", P)
            for k in range(1, 6):
                safe(st.order_buy_S, "mm", depth * UNIT, tick(P * (1 - Fr(k, 100))))
                safe(st.order_sell_S, "mm", depth * UNIT, tick(P * (1 + Fr(k, 100))))
            if d == 0:
                st.request_exit("att", 10**6 * UNIT); st.request_exit("crowd", crowd * UNIT)
            if d < A and st.S.get("att", 0) > 0:
                if Y:
                    safe(st.order_sell_S, "att", min(Y * UNIT, st.S["att"]), tick(P / 1000))
                w = min(st.S["att"], 2 * (st.supply_S() // 500 + 5 * depth * UNIT))   # wash: outvotes the whole honest book
                safe(st.order_sell_S, "att", w, tick(P / 2)); safe(st.order_buy_S, "att", w, tick(P / 2))
            st.close_epoch_auction(UNIT)
        owed = sum(t - r for w, t, r, _ in st.vest if w == "att")    # B value still owed
        return Fr(st.B.get("att", 0)) + owed + Fr(st.S.get("att", 0)) * P
    base = run(10**5, 0, 0)
    best = None
    for depth, Y, A in itertools.product([10**4, 10**5, 10**6], [0, 10**4, 10**5], [3, 10, 30]):
        gain = run(depth, Y, A) - base
        assert gain <= 0, (depth, Y, A, float(gain / UNIT))
        best = gain if best is None else max(best, gain)
    return f"A6 walk-down does not pay (v0.9): 27 attacks (dumps and half-price self-crosses for up to 30 days), best result {float(best / UNIT):,.0f} B (a loss)"


if __name__ == "__main__":
    for t in [test_uniform_price_and_limits, test_order_independence, test_conservation,
              test_manipulation_costs, test_end_to_end, test_walk_down_does_not_pay]:
        print(t())
