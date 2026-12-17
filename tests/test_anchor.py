"""Property tests for the v0.5 anchor (proven market readings, median, safe mode).

Run: python3 -m tests.test_anchor  (from the repo root)
"""
import random
from fractions import Fraction as Fr
from ballast.anchor import Reading, anchor_price
from ballast.protocol import State, Params, UNIT

N = 2000
CHAINS = ["ethereum", "solana", "base", "arbitrum", "tron", "avalanche", "polygon", "bnb", "proxima"]
ISSUERS = ["USDC", "USDT", "PYUSD", "FDUSD", "USDG"]


def honest(rng, n, p):
    pairs = rng.sample([(c, i) for c in CHAINS for i in ISSUERS], n)
    return [Reading(f"{c}:B/{i}", i, c, p * Fr(rng.randint(9950, 10050), 10000), True) for c, i in pairs]


def market(rng, chains, issuers, p):
    return [Reading(f"{c}:B/{i}", i, c, p * Fr(rng.randint(9950, 10050), 10000), True)
            for c in chains for i in issuers]


def test_minority_cannot_move():
    """AN1. An attacker controls a minority of the dollar issuers (any price
    on every chain), or a minority of the chains (any price for every
    issuer there), with valid proofs. The anchor is either safe mode or lies
    between the honest readings."""
    inside = safe = 0
    for seed in range(N):
        rng = random.Random(seed)
        p = Fr(rng.randint(90, 110), 100)
        chains = rng.sample(CHAINS, rng.randint(3, 9))
        issuers = rng.sample(ISSUERS, rng.randint(3, 5))
        rd = market(rng, chains, issuers, p)
        if rng.random() < 0.5:   # broken issuers (fewer than half)
            bad = set(rng.sample(issuers, (len(issuers) - 1) // 2))
            lie = lambda r: r.issuer in bad
        else:                    # broken chains (fewer than half)
            bad = set(rng.sample(chains, (len(chains) - 1) // 2))
            lie = lambda r: r.chain in bad
        hon = [r for r in rd if not lie(r)]
        rd = [Reading(r.source, r.issuer, r.chain, Fr(rng.choice([1, 10**6]), rng.choice([1, 1000])), True)
              if lie(r) else r for r in rd]
        a, _ = anchor_price(rd)
        if a is None:
            safe += 1
            continue
        assert min(r.price for r in hon) <= a <= max(r.price for r in hon), seed
        inside += 1
    return f"AN1 minority cannot move it: {inside} anchors all inside the honest range, {safe} safe-mode epochs"


def test_bad_proofs_and_clones_ignored():
    """AN2. Readings whose proofs fail, and copies of one source, change nothing."""
    for seed in range(N):
        rng = random.Random(10_000 + seed)
        p = Fr(rng.randint(90, 110), 100)
        hon = honest(rng, rng.randint(3, 9), p)
        a0 = anchor_price(hon)
        fakes = [Reading("x", "USDC", "ethereum", Fr(rng.randint(1, 10**6), 1000), False) for _ in range(20)]
        clones = [hon[0]] * 20
        assert anchor_price(hon + fakes) == a0, seed
        assert anchor_price(hon + clones) == a0, seed
    return "AN2 failed proofs and cloned sources ignored in every run"


def test_issuer_depeg():
    """AN3. One dollar issuer loses its own peg (its tokens trade at 0.80).
    With enough other issuers the anchor holds; otherwise safe mode."""
    held = safe = 0
    for seed in range(N):
        rng = random.Random(20_000 + seed)
        hon = honest(rng, rng.randint(3, 12), Fr(1))
        bad = rng.choice(ISSUERS)
        rd = [Reading(r.source, r.issuer, r.chain, r.price * Fr(100, 80), True) if r.issuer == bad else r
              for r in hon]
        a, _ = anchor_price(rd)
        if a is None:
            safe += 1
        else:
            others = [r.price for r in hon if r.issuer != bad]
            assert others and min(others) <= a <= max(others) or abs(a - 1) <= Fr(1, 50), seed
            held += 1
    return f"AN3 issuer depeg: anchor held {held} times, safe mode {safe} times, never followed the broken issuer"


def test_safe_mode_mints_nothing():
    """AN4. In safe mode the epoch mints no S and no B, whatever is queued."""
    for seed in range(300):
        rng = random.Random(30_000 + seed)
        st = State(p=Params())
        st.genesis({"a": 10**8 * UNIT, "mm": 10**9 * UNIT}, {"a": 10**6 * UNIT, "mm": 10**6 * UNIT}, price=10)
        st.request_exit("a", rng.randint(1, 10**7) * UNIT)
        st.request_entry("a", rng.randint(1, 10**5) * UNIT)
        st.order_buy_S("mm", 10 * UNIT, 10); st.order_sell_S("mm", 10 * UNIT, 10)
        s0 = st.supply_S()
        readings = honest(rng, rng.randint(0, 2), Fr(1))          # below quorum
        rec = st.close_epoch_anchored(readings)
        assert rec["anchor"] is None and rec["s_minted"] == 0 and rec["b_minted"] == 0, seed
        assert st.supply_S() <= s0, seed
    return "AN4 safe mode: 300 epochs below quorum, no S or B minted"


def test_anchored_end_to_end():
    """AN5. With proven readings, exits settle at the anchor; when a source
    is attacked the system keeps working."""
    rng = random.Random(7)
    st = State(p=Params())
    st.genesis({"a": 10**7 * UNIT, "mm": 10**9 * UNIT}, {"mm": 10**7 * UNIT}, price=10)
    st.request_exit("a", 10**6 * UNIT)
    anchored = 0
    for d in range(40):
        st.order_buy_S("mm", 10 * UNIT, 10); st.order_sell_S("mm", 10 * UNIT, 10)
        rd = market(rng, rng.sample(CHAINS, 4), rng.sample(ISSUERS, 3), Fr(98, 100))
        if d % 3 == 0:                                       # an attacked market
            rd.append(Reading("evil:B/USDC", "USDC", "evil", Fr(1, 100), True))
        rec = st.close_epoch_anchored(rd)
        anchored += rec["anchor"] is not None
    assert not st.exit_q and anchored >= 35
    return f"AN5 end to end: {anchored}/40 epochs anchored despite an attacked market every third epoch; exit queue cleared"



def test_real_disagreement_stops_minting():
    """AN6. When issuers truly disagree (no majority within 2% of the median),
    the anchor refuses to pick a side: safe mode."""
    for seed in range(N):
        rng = random.Random(40_000 + seed)
        issuers = rng.sample(ISSUERS, rng.randint(4, 5))
        k = len(issuers) // 2
        prices = {i: (Fr(1) if j < k else Fr(90, 100)) for j, i in enumerate(issuers)}
        if len(issuers) % 2:   # odd count: the middle issuer sits between both camps
            prices[issuers[-1]] = Fr(95, 100)
        rd = [Reading(f"{c}:B/{i}", i, c, prices[i], True) for c in rng.sample(CHAINS, 3) for i in issuers]
        a, why = anchor_price(rd)
        assert a is None, (seed, a)
    return "AN6 real disagreement: issuers split 10% apart always gave safe mode"



def test_stale_auction_mints_nothing():
    """AN7. If the auction has not cleared for 5 epochs, the price of S is
    unknown: the protocol mints nothing until trading resumes."""
    rng = random.Random(9)
    st = State(p=Params())
    st.genesis({"a": 10**8 * UNIT, "mm": 10**9 * UNIT}, {"mm": 10**7 * UNIT}, price=10)
    st.request_exit("a", 10**6 * UNIT)
    states = []
    for d in range(12):
        if d >= 6:                                    # trading resumes on day 6
            st.order_buy_S("mm", 10 * UNIT, 10); st.order_sell_S("mm", 10 * UNIT, 10)
        rd = market(rng, rng.sample(CHAINS, 4), rng.sample(ISSUERS, 3), Fr(1))
        rec = st.close_epoch_anchored(rd)
        states.append(rec["anchor"] is not None)
        if rec["anchor"] is None:
            assert rec["s_minted"] == 0 and rec["b_minted"] == 0
    assert states[:4] == [True] * 4 and not any(states[4:6]) and all(states[6:]), states
    return "AN7 stale auction: minting stopped in the 5th epoch without trades and resumed as soon as trading did"


if __name__ == "__main__":
    for t in [test_minority_cannot_move, test_bad_proofs_and_clones_ignored, test_issuer_depeg,
              test_safe_mode_mints_nothing, test_anchored_end_to_end, test_real_disagreement_stops_minting, test_stale_auction_mints_nothing]:
        print(t())
