"""Finding 5 against the rebasing LevelsReader: realistic random walks, then
(a) a one-epoch push of a <25%-weight set, (b) a slow creep of a 23%-weight set
for 200 epochs and its release. Compared with an honest twin fed the same
prices without manipulation."""
import sys, random, math
sys.path.insert(0, __import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__file__)), ".."))
from centaura.basket import Quote, Component, LevelsReader, Guard

SPEC = [("USD", .22, .004), ("EUR", .18, .004), ("CNY", .12, .003), ("JPY", .08, .006), ("GBP", .06, .005),
        ("INR", .05, .004), ("CHF", .04, .005), ("BRL", .03, .010), ("GOLD", .08, .010), ("OIL", .06, .020),
        ("WHEAT", .04, .018), ("COPPER", .04, .015)]
COMPS = [Component(n, w, 1.0) for n, w, _ in SPEC]
VOL = {n: v for n, _, v in SPEC}

def quotes(prices, push=None, factor=1.0):
    return [Quote(n, f"i{i}", f"c{c}", prices[n] * (factor if push and n in push and i < 3 else 1.0), 1e6)
            for n in prices for i in range(5) for c in range(3)]

def run(seed, mode):
    rng = random.Random(seed)
    lp = {n: 0.0 for n in VOL}
    honest, att = LevelsReader(COMPS), LevelsReader(COMPS)
    gh, ga = Guard(), Guard()
    ph = pa = None
    worst = 0.0
    out = None
    for t in range(600):
        for n in lp:
            lp[n] += rng.gauss(0, VOL[n])
        prices = {n: math.exp(v) for n, v in lp.items()}
        if mode == "push":                      # one-epoch push at t=400 on bottom-ranked set < 25% weight
            push, f = ({"GBP", "INR", "CHF", "BRL"}, 1.30) if t == 400 else (None, 1.0)   # 18% weight
        else:                                   # creep: 23% weight, +0.5%/epoch for t in [200, 400), released at 400
            push = {"GOLD", "OIL", "WHEAT", "INR"}
            f = 1.005 ** (t - 200) if 200 <= t < 400 else 1.0
        ih, infh = honest.step(quotes(prices))
        ia, infa = att.step(quotes(prices, push, f))
        acc_h = gh.check(ph[0] if ph else None, ih, {"rel": ph[1]["price"]} if ph else None, dict(infh, rel=infh["price"]))
        acc_a = ga.check(pa[0] if pa else None, ia, {"rel": pa[1]["price"]} if pa else None, dict(infa, rel=infa["price"]))
        if acc_h is not None:
            honest.commit(); ph = (ih, infh)
        if acc_a is not None:
            att.commit(); pa = (ia, infa)
        if ph and pa:
            d = pa[0] / ph[0] - 1
            if mode == "push" and t == 400:
                out = (ia / ih - 1, acc_a is not None)
            if mode == "creep" and t < 400:
                worst = max(worst, abs(d))
            if mode == "creep" and t == 599:
                out = (worst, d)
    return out

pushes = [run(s, "push") for s in range(100)]
moves = sorted(abs(m) for m, _ in pushes)
print(f"one-epoch push x1.3 on 18% weight, rebasing reader, 100 worlds: index move median {100*moves[50]:.2f}%, "
      f"90th pct {100*moves[90]:.2f}%, max {100*moves[-1]:.2f}%; accepted by guard in {sum(a for _, a in pushes)} of 100")
creeps = [run(s, "creep") for s in range(100)]
w = sorted(c[0] for c in creeps); after = sorted(abs(c[1]) for c in creeps)
print(f"creep +0.5%/epoch on 23% weight for 200 epochs: largest gap to honest twin median {100*w[50]:.2f}%, max {100*w[-1]:.2f}%; "
      f"gap 200 epochs after release median {100*after[50]:.2f}%, max {100*after[-1]:.2f}%")
