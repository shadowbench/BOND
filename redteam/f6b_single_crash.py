"""F6b: a single member crash (USD, 20% capped weight, -50%) with dispersed members since genesis."""
import random
from math import exp, log
from common import *
from centaura.basket import Quote, Component, basket_index
SPEC = [("USD", .22), ("EUR", .18), ("CNY", .12), ("JPY", .08), ("GBP", .06), ("INR", .05), ("CHF", .04),
        ("BRL", .03), ("GOLD", .08), ("OIL", .06), ("WHEAT", .04), ("COPPER", .04)]
COMPS = [Component(n, w, 1.0) for n, w in SPEC]
q = lambda rel: [Quote(n, f"i{i}", f"c{c}", rel[n], 1e6) for n, _ in SPEC for i in range(5) for c in range(3)]
for sigma in (0.0, 0.05, 0.10, 0.20):
    mv = []
    for seed in range(200):
        rng = random.Random(seed); rel = {n: exp(rng.gauss(0, sigma)) for n, _ in SPEC}
        i0, _ = basket_index(COMPS, q(rel))
        for f in (0.5, 2.0):
            r = dict(rel); r["USD"] *= f
            mv.append(abs(log(basket_index(COMPS, q(r))[0] / i0)))
    mv.sort()
    print(f"sigma {sigma:.2f}: USD x0.5 or x2 moves the index by median {mv[200]:.2%}, max {mv[-1]:.2%}")
