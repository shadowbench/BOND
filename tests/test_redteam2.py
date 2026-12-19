"""Regression tests for the second red-team round (v0.9). Each test is the
smallest form of an attack that worked against v0.8.

R1  thin duplicate pools cannot outvote a deep pool (reader 1)
R2  knocking members out does not move the index (reader 2)
R3  a member missing for many epochs is imputed with all the drift since (reader 3)
R4  the buyback cannot pin the price above the market (auction 1)
R5  dust trades do not keep a price alive (auction 3)
R6  limits are tick integers; huge fractions are refused (code 5)
R7  no buyer pays above its limit, no trade without S changing hands (code 3, 9)
R8  an exit request cannot be cancelled during its lock (econ 8)
R9  entries cannot be bought at a stale high price after a fall (auction 1, entry loop)
"""
import math
import random
from fractions import Fraction as Fr
from centaura.protocol import State, Params, UNIT, ProtocolError
from centaura.auction import clear
from centaura.basket import Quote, Component, component_price, LevelsReader

NAMES = [f"m{i}" for i in range(10)]
COMPS = [Component(n, 0.1, 1.0) for n in NAMES]


def quotes(prices, skip=(), depth=1e6):
    return [Quote(n, f"i{i}", f"c{c}", prices[n], depth)
            for n in NAMES if n not in skip for i in range(5) for c in range(3)]


def test_pool_sybil():
    honest = [Quote("USD", f"i{i}", f"c{c}", 1.0, 1e8) for i in range(5) for c in range(3)]
    thin = [Quote("USD", f"i{i}", f"c{c}", 1.5, 1e3) for i in range(3) for c in range(2) for _ in range(2)]
    p, depth, _, _ = component_price(honest + thin)
    assert p == 1.0, p
    return "R1 pool sybil: two thin pools per chain at x1.5 leave USD at 1.000 (the deep pool sets price and depth)"


def test_deletion_does_not_move_index():
    rng = random.Random(3)
    lp = {n: rng.gauss(0, 0.10) for n in NAMES}           # members years apart
    rd = LevelsReader(COMPS)
    worst = 0.0
    for t in range(30):
        drift = 0.003 * t
        true = {n: math.exp(lp[n] + drift) for n in NAMES}
        skip = {"m0", "m1", "m2"} if t >= 10 else ()      # knock out 30% of the weight
        idx, _ = rd.step(quotes(true, skip))
        ref, _ = LevelsReader(COMPS).step(quotes(true))   # what a clean read gives today
        if idx is not None:
            rd.commit()
            if t >= 10:
                worst = max(worst, abs(math.log(idx / ref)))
    assert worst < 1e-9, worst
    return f"R2 deletion: 30% of the weight knocked out for 20 epochs, index within {worst:.1e} of a clean read"


def test_long_missing_member_imputed():
    rd = LevelsReader(COMPS)
    errs = []
    for t in range(40):
        true = {n: math.exp(0.005 * t) for n in NAMES}
        idx, info = rd.step(quotes(true, skip={"m0"} if t >= 5 else ()))
        if idx is not None:
            rd.commit()
            if t >= 5:
                errs.append(abs(info["price"]["m0"] / true["m0"] - 1))
    assert max(errs) < 1e-9, max(errs)
    return f"R3 long outage: a member missing 35 epochs is imputed within {max(errs):.1e} of its true price"


def test_buyback_cannot_pin():
    st = State(p=Params())
    st.genesis({"mm": 10**9 * UNIT, "h": 10**9 * UNIT}, {"mm": 10**8 * UNIT, "h": 10**7 * UNIT}, price=10)
    st.reserve = 10**8 * UNIT                             # a large reserve
    for _ in range(5):
        q = st.supply_S() // 400
        st.order_buy_S("mm", q, Fr(5)); st.order_sell_S("h", q, Fr(5))   # the market is at 5
        pi = st.run_auction()
        assert pi == 5, pi
    return "R4 buyback: with a 100M B reserve and the market at 5, every auction cleared at 5"


def test_dust_does_not_keep_price():
    st = State(p=Params())
    st.genesis({"a": 10**9 * UNIT}, {"a": 10**8 * UNIT}, price=10)
    for e in range(8):
        st.order_buy_S("a", 1000, Fr(1, 1000)); st.order_sell_S("a", 1000, Fr(1, 1000))
        st.close_epoch_auction(UNIT)
    assert st.ref == 10 and st.epochs_since_trade == 8 and st.log[-1].get("anchor_reason", "").startswith("safe")
    return "R5 dust: 0.001-S self-crosses for 8 epochs never moved the reference; the protocol paused"


def test_limits_are_ticks():
    st = State(p=Params())
    st.genesis({"a": 10**9 * UNIT}, {"a": 10**8 * UNIT}, price=10)
    for lim in (Fr(10) + Fr(1, 10**100000), Fr(1, 3), Fr(0), Fr(10**19)):
        try:
            st.order_buy_S("a", 1000, lim)
            assert False, lim
        except ProtocolError:
            pass
    try:
        st.order_buy_S("a", 2**64, Fr(2**64))
        assert False
    except ProtocolError:
        pass
    return "R6 limits: off-tick, zero, oversized and 100,000-digit limits refused"


def test_no_pay_above_limit():
    worst = 0
    rng = random.Random(5)
    for _ in range(2000):
        buys = [(f"b{k}", rng.randint(1, 3000), Fr(rng.randint(1, 30), 10)) for k in range(rng.randint(1, 6))]
        sells = [(f"s{k}", rng.randint(1, 3000), Fr(rng.randint(1, 30), 10)) for k in range(rng.randint(1, 6))]
        pi, fills, given = clear(buys, sells, Fr(rng.randint(1, 30), 10), detail=True)
        if pi is None:
            assert not fills
            continue
        assert sum(given) > 0
        for who, q, l in buys:
            db, ds = fills.get(who, (0, 0))
            if ds:
                assert -db <= ds * l, (who, db, ds, l)
        assert sum(ds for _, (db, ds) in fills.items()) == 0      # S given = S received
        worst += 1
    return f"R7 limits respected: {worst} random auctions, no buyer above its limit, S exactly conserved"


def test_exit_lock():
    st = State(p=Params())
    st.genesis({"a": 10**9 * UNIT}, {"a": 10**8 * UNIT}, price=10)
    st.request_exit("a", 10**6 * UNIT)
    try:
        st.cancel_exit("a")
        assert False
    except ProtocolError:
        pass
    return "R8 exit lock: a fresh exit request cannot be cancelled"


def test_no_stale_entry_price():
    st = State(p=Params())
    st.genesis({"mm": 10**9 * UNIT, "att": 10**9 * UNIT}, {"mm": 10**8 * UNIT, "att": 10**8 * UNIT}, price=10)
    st.request_entry("att", 10**7 * UNIT)
    minted = 0
    for e in range(10):
        st.order_buy_S("mm", 10 * UNIT, Fr(5)); st.order_sell_S("mm", 10 * UNIT, Fr(5))   # thin trades at 5
        rec = st.close_epoch_auction(UNIT * 102 // 100)
        if rec["b_minted"]:
            minted += rec["b_minted"]
            assert rec["b_minted"] <= rec.get("entry_burned_S", 0) * Fr(5 * 102, 100) + 1, rec   # S valued at 5 B, B at 1.02 REF
    return f"R9 entry price: after a fall to 5 seen only in thin trades, entries were priced at 5 or less ({minted / UNIT:,.0f} B minted)"


if __name__ == "__main__":
    for t in [test_pool_sybil, test_deletion_does_not_move_index, test_long_missing_member_imputed,
              test_buyback_cannot_pin, test_dust_does_not_keep_price, test_limits_are_ticks,
              test_no_pay_above_limit, test_exit_lock, test_no_stale_entry_price]:
        print(t())
