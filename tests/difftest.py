"""Differential test: the Rust port of Centaura (Proxima testnet, src/centaura) against this
Python reference. Random operation logs are replayed through both; the full state digest
after every epoch close must be identical.

Run: python3 -m tests.difftest <path to centaura_replay binary> [worlds] [epochs]
"""
import json, random, subprocess, sys
from fractions import Fraction as Fr
from centaura.protocol import State, Params, UNIT, ProtocolError
from centaura.anchor import Reading
from tests._mm import tick

CHAINS = ["ethereum", "solana", "base", "arbitrum", "tron"]
ISSUERS = ["USDC", "USDT", "PYUSD", "FDUSD"]


def digest(st, rec):
    m = lambda d: {k: str(v) for k, v in d.items() if v}
    fs = lambda x: f"{Fr(x).numerator}/{Fr(x).denominator}"
    return {
        "epoch": str(st.epoch), "supply_B": str(st.supply_B()), "supply_S": str(st.supply_S()),
        "B": m(st.B), "S": m(st.S), "exit_q": m(st.exit_q), "entry_q": m(st.entry_q),
        "ep_filled": m(st.ep_filled), "ep_pool": str(st.ep_pool), "ep_start": str(st.ep_start),
        "reserve": str(st.reserve),
        "vest": sorted([w, str(t), str(r), str(s)] for w, t, r, s in st.vest),
        "last_price": fs(st.last_price), "ref": fs(st.ref), "prices": [fs(p) for p in st.prices],
        "since_trade": str(st.epochs_since_trade),
        "anchored": rec["anchor"] is not None, "s_minted": str(rec["s_minted"]),
        "b_minted": str(rec["b_minted"]), "refunded": str(rec["refunded"]),
        "buyback_S": str(rec["buyback_S"]), "settled": "episode_settled" in rec,
        "exit_t": m(st.exit_t), "long_prices": [fs(p) for p in st.long_prices],
        "epoch_price": fs(st.epoch_price) if getattr(st, "epoch_price", None) is not None else None,
        "claim_paid": str(rec.get("claim_paid_B", 0)), "entry_burned": str(rec.get("entry_burned_S", 0)),
        "exit_filled": str(rec["exit_filled_B"]),
    }


def gen(seed, epochs):
    """Generate an operation log (and the Python digests) with soak-like randomness."""
    rng = random.Random(seed)
    epd = rng.choice([1, 4])
    P = Fr(rng.randint(5, 50))
    accts = [f"u{i}" for i in range(8)]
    B0 = {**{a: rng.randint(10**4, 10**7) * UNIT for a in accts}, "mm": 10**10 * UNIT}
    S0 = {**{a: rng.randint(10**3, 10**6) * UNIT for a in accts}, "mm": 10**8 * UNIT}
    st = State(p=Params(epochs_per_day=epd))
    st.genesis(B0, S0, price=P)
    log = [dict(op="genesis", epd=epd, B={k: str(v) for k, v in B0.items()},
                S={k: str(v) for k, v in S0.items()}, pn=str(P.numerator), pd=str(P.denominator))]
    dig = []

    def do(op, f, *args, **kw):
        log.append(dict(op=op, **kw))
        try:
            f(*args)
        except ProtocolError:
            pass

    for e in range(epochs):
        P = max(Fr(1), P * Fr(rng.randint(97, 103), 100))
        for _ in range(rng.randint(5, 30)):
            a, b = rng.sample(accts, 2)
            r = rng.random()
            if r < 0.35:
                x = rng.randint(1, max(1, st.B.get(a, 0) // 5)); do("transfer", st.transfer, a, b, x, a=a, b=b, x=str(x))
            elif r < 0.5:
                x = rng.randint(1, max(1, st.B.get(a, 0) // 4)); do("exit", st.request_exit, a, x, a=a, x=str(x))
            elif r < 0.52:
                x = rng.choice([0, 1, 10**18, 10**18 + 1, 2**63]); do("exit", st.request_exit, a, x, a=a, x=str(x))
            elif r < 0.58:
                x = rng.randint(1, max(1, st.S.get(a, 0) // 4)); do("entry", st.request_entry, a, x, a=a, x=str(x))
            elif r < 0.63:
                do("cancel_exit", st.cancel_exit, a, a=a)
            elif r < 0.66:
                do("cancel_entry", st.cancel_entry, a, a=a)
            elif r < 0.83:
                x = rng.randint(1, max(1, st.S.get(a, 0) // 10 + 1)); l = tick(P * Fr(rng.randint(80, 110), 100))
                do("buy", st.order_buy_S, a, x, l, a=a, x=str(x), n=str(l.numerator), d=str(l.denominator))
            else:
                x = rng.randint(1, max(1, st.S.get(a, 0) // 6)); l = tick(P * Fr(rng.randint(90, 130), 100))
                do("sell", st.order_sell_S, a, x, l, a=a, x=str(x), n=str(l.numerator), d=str(l.denominator))
        hb = max(10 * UNIT, st.supply_S() // 500) if rng.random() < 0.9 else 10 * UNIT   # sometimes too small to count
        for (x, l, kind) in [(10**4 * UNIT, tick(P * Fr(99, 100)), "buy"), (10**4 * UNIT, tick(P * Fr(101, 100)), "sell"),
                             (hb, tick(P), "buy"), (hb, tick(P), "sell")]:
            f = st.order_buy_S if kind == "buy" else st.order_sell_S
            do(kind, f, "mm", x, l, a="mm", x=str(x), n=str(l.numerator), d=str(l.denominator))
        bp = Fr(rng.randint(97, 101), 100)
        rd = []
        bad = rng.choice(ISSUERS) if rng.random() < 0.1 else None
        for c in CHAINS:
            if rng.random() < 0.15:
                continue
            for i in ISSUERS:
                p = bp * Fr(rng.randint(9970, 10030), 10000) * (Fr(100, 80) if i == bad else 1)
                rd.append(Reading(f"{c}:B/{i}", i, c, p, rng.random() > 0.05))
        if rng.random() < 0.2:
            rd.append(Reading("evil", "USDC", rng.choice(CHAINS), Fr(rng.randint(1, 10**4), 100), True))
        if rng.random() < 0.05:
            rd = rd[:4]                                      # sometimes below quorum
        log.append(dict(op="close", readings=[dict(c=r.chain, i=r.issuer, n=str(r.price.numerator),
                                                    d=str(r.price.denominator), ok=r.proof_ok) for r in rd]))
        rec = st.close_epoch_anchored(rd)
        dig.append(digest(st, rec))
    return log, dig


def main():
    binary = sys.argv[1]
    worlds = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    epochs = int(sys.argv[3]) if len(sys.argv) > 3 else 200
    total = 0
    for seed in range(worlds):
        log, dig = gen(seed, epochs)
        out = subprocess.run([binary], input="\n".join(json.dumps(x) for x in log), capture_output=True,
                             text=True, check=True).stdout.splitlines()
        rust = [json.loads(l) for l in out]
        assert len(rust) == len(dig), (seed, len(rust), len(dig))
        for e, (a, b) in enumerate(zip(dig, rust)):
            if a != b:
                diff = {k: (a[k], b.get(k)) for k in a if a[k] != b.get(k)}
                raise SystemExit(f"MISMATCH world {seed} epoch {e}: {json.dumps(diff)[:1500]}")
        total += len(dig)
    print(f"DIFFTEST identical: {total} epoch closes over {worlds} random worlds, Python reference == Rust port")


if __name__ == "__main__":
    main()
