"""Soak test: every part of Bond at once, thousands of random adversarial epochs.

Users pay each other, queue exits and entries, cancel, and trade S in the
auction around a drifting true price; markets on several chains feed the
anchor, with outages, attacked markets and a depegging issuer; the reserve
buys back S. After every action and every epoch close, all invariants are
checked.

Run: python3 -m tests.test_soak  (from the repo root)
"""
import random
from fractions import Fraction as Fr
from ballast.protocol import State, Params, UNIT, ProtocolError
from ballast.anchor import Reading

CHAINS = ["ethereum", "solana", "base", "arbitrum", "tron"]
ISSUERS = ["USDC", "USDT", "PYUSD", "FDUSD"]


def readings(rng, b_price):
    rd = []
    bad_issuer = rng.choice(ISSUERS) if rng.random() < 0.1 else None
    for c in CHAINS:
        if rng.random() < 0.15:
            continue                                        # chain outage
        for i in ISSUERS:
            p = b_price * Fr(rng.randint(9970, 10030), 10000)
            if i == bad_issuer:
                p = p * Fr(100, 80)                         # issuer depeg
            ok = rng.random() > 0.05                        # failed proof
            rd.append(Reading(f"{c}:B/{i}", i, c, p, ok))
    if rng.random() < 0.2:                                  # an attacked market
        rd.append(Reading("evil:B/USDC", "USDC", rng.choice(CHAINS), Fr(rng.randint(1, 10**4), 100), True))
    return rd


def soak(seed, epochs=300, n=8):
    rng = random.Random(seed)
    epd = rng.choice([1, 4])
    st = State(p=Params(epochs_per_day=epd))
    P = Fr(rng.randint(5, 50))
    accts = [f"u{i}" for i in range(n)]
    st.genesis({**{a: rng.randint(10**4, 10**7) * UNIT for a in accts}, "mm": 10**10 * UNIT},
               {**{a: rng.randint(10**3, 10**6) * UNIT for a in accts}, "mm": 10**8 * UNIT}, price=P)
    stats = dict(epochs=0, safe=0, settled=0, minted_S=0, burned_S=0, buyback_S=0, trades=0)
    day_s0, day_minted = st.supply_S(), 0
    for e in range(epochs):
        if e % epd == 0:
            day_s0, day_minted = st.supply_S(), 0
        P = max(Fr(1), P * Fr(rng.randint(97, 103), 100))   # true S price drifts
        b0, s0 = st.supply_B(), st.supply_S()
        for _ in range(rng.randint(5, 30)):
            a, b = rng.sample(accts, 2)
            r = rng.random()
            try:
                if r < 0.35:
                    st.transfer(a, b, rng.randint(1, max(1, st.B[a] // 5)))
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
        assert (st.supply_B(), st.supply_S()) == (b0, s0), (seed, e, "actions created tokens")
        rec = st.close_epoch_anchored(readings(rng, Fr(rng.randint(97, 101), 100)))
        # --- invariants ---
        assert min(st.B.values(), default=0) >= 0 and min(st.S.values(), default=0) >= 0, (seed, e)
        assert st.supply_B() == b0 - rec.get("exit_filled_B", 0) - rec["reserve_burned"] + rec["b_minted"], (seed, e, "B")
        burned = rec.get("entry_burned_S", 0) + rec["s_dust_burned"] + rec["auction_dust_S"] + rec["buyback_S"]
        assert st.supply_S() == s0 + rec["s_minted"] - burned, (seed, e, "S")
        day_minted += rec["s_minted"]
        assert day_minted <= day_s0 * st.p.g_ppm_per_day // 10**6, (seed, e, "S cap")
        if rec["anchor"] is None:
            assert rec["s_minted"] == 0 and rec["b_minted"] == 0, (seed, e, "safe mode minted")
        for who, (r, c, paid) in rec["refund_by"].items():
            assert r <= c, (seed, e, "refund above refund rights")
        assert rec["refunded"] <= sum(paid for r, c, paid in rec["refund_by"].values()), (seed, e, "refunds above fees")
        stats["epochs"] += 1
        stats["safe"] += rec["anchor"] is None
        stats["settled"] += "episode_settled" in rec
        stats["minted_S"] += rec["s_minted"]; stats["burned_S"] += burned; stats["buyback_S"] += rec["buyback_S"]
        stats["trades"] += rec["auction_price"] is not None
    return stats


def test_soak(seeds=40):
    tot = {}
    for seed in range(seeds):
        for k, v in soak(seed).items():
            tot[k] = tot.get(k, 0) + v
    return (f"SOAK all invariants held: {tot['epochs']} epochs over {seeds} worlds; "
            f"{tot['trades']} auctions cleared, {tot['settled']} episodes settled, "
            f"{tot['safe']} safe-mode epochs, {tot['buyback_S'] / UNIT:,.0f} S bought back and burned")


if __name__ == "__main__":
    print(test_soak())
