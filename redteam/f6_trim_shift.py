"""F6: trimming 25% per tail does not make a <25%-weight manipulation harmless. Moving a set of
components (weight < 25%) from the bottom of the distribution to the top shifts the trimmed window:
the index moves by up to the spread of HONEST prices across the trimmed band. With realistic
dispersion of members since genesis the shift is several %. Moving it in sub-1% steps passes the Guard,
and a larger step is accepted after 3 epochs anyway."""
import random
from math import log, exp
from common import *
from centaura.basket import Quote, Component, basket_index, Guard, guarded_index
SPEC = [("USD", .22), ("EUR", .18), ("CNY", .12), ("JPY", .08), ("GBP", .06), ("INR", .05), ("CHF", .04),
        ("BRL", .03), ("GOLD", .08), ("OIL", .06), ("WHEAT", .04), ("COPPER", .04)]
COMPS = [Component(n, w, 1.0) for n, w in SPEC]
def quotes(rel):
    return [Quote(n, f"i{i}", f"c{c}", rel[n], 1e6) for n, _ in SPEC for i in range(5) for c in range(3)]
for sigma in (0.05, 0.10, 0.20):
    worst = []
    for seed in range(200):
        rng = random.Random(seed)
        rel = {n: exp(rng.gauss(0, sigma)) for n, _ in SPEC}
        i0, info0 = basket_index(COMPS, quotes(rel))
        w = info0["weights"]
        # attacker: lowest-rel components, cumulative weight < 25%, pushed to 10x
        best = 0
        for direction in (1, -1):
            order = sorted(rel, key=lambda k: direction * rel[k])
            S, tot = [], 0
            for k in order:
                if tot + w[k] >= 0.25: continue
                S.append(k); tot += w[k]
            r2 = dict(rel); 
            for k in S: r2[k] *= 10 ** direction
            i1, _ = basket_index(COMPS, quotes(r2))
            best = max(best, abs(log(i1 / i0)))
        worst.append(best)
    worst.sort()
    print(f"member dispersion sigma={sigma:.2f}: index move by a <25%-weight manipulation: "
          f"median {worst[100]:.2%}, 90th pct {worst[180]:.2%}, max {worst[-1]:.2%}")
# Guard: creep in 0.9% steps
rng = random.Random(1); rel = {n: exp(rng.gauss(0, 0.10)) for n, _ in SPEC}
prev = basket_index(COMPS, quotes(rel)); g = Guard(); start = prev[0]
order = sorted(rel, key=lambda k: rel[k]); S, tot = [], 0
w = prev[1]["weights"]
for k in order:
    if tot + w[k] < 0.25: S.append(k); tot += w[k]
acc = 0
for step in range(1, 400):
    r2 = dict(rel)
    for k in S: r2[k] *= 1.005 ** step
    idx, info = basket_index(COMPS, quotes(r2))
    out = g.check(prev[0], idx, prev[1], info)
    if out is not None: prev = (out, info); acc += 1
print(f"creep (weight {tot:.0%} manipulated, +0.5%/epoch): {acc} of 399 epochs live, index {start:.4f} -> {prev[0]:.4f} ({log(prev[0]/start):+.2%})")
