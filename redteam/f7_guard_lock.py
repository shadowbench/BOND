"""F7: Guard lock. After a real non-broad level change (here: the 20% USD member rallies 40%, which with
dispersed members moves the trimmed index > 1%), the Guard needs 3 consecutive epochs within 1% of
the pending level. An attacker who perturbs the index by > 1% in ONE epoch out of every three (using a
<25%-weight set, see F6) resets the count forever: permanent safe mode at 1/3 of the manipulation cost.
Without a real event, toggling every epoch between two manipulated levels does the same."""
import random
from math import exp, log
from common import *
from centaura.basket import Quote, Component, basket_index, Guard
SPEC = [("USD", .22), ("EUR", .18), ("CNY", .12), ("JPY", .08), ("GBP", .06), ("INR", .05), ("CHF", .04),
        ("BRL", .03), ("GOLD", .08), ("OIL", .06), ("WHEAT", .04), ("COPPER", .04)]
COMPS = [Component(n, w, 1.0) for n, w in SPEC]
q = lambda rel: [Quote(n, f"i{i}", f"c{c}", rel[n], 1e6) for n, _ in SPEC for i in range(5) for c in range(3)]
rng = random.Random(3)
rel = {n: exp(rng.gauss(0, 0.10)) for n, _ in SPEC}
prev = basket_index(COMPS, q(rel)); g = Guard()
rel["USD"] *= 1.4    # real event
i_new, info_new = basket_index(COMPS, q(rel))
print(f"real event moves index {log(i_new/prev[0]):+.2%}")
w = info_new["weights"]; lo = sorted((k for k in rel if k != "USD"), key=lambda k: rel[k]); S, t = [], 0
for k in lo:
    if t + w[k] < 0.25: S.append(k); t += w[k]
for attack in (False, True):
    g = Guard(); p = prev; safe = 0; manip = 0
    for e in range(90):
        r = dict(rel)
        if attack and e % 3 == 2:
            for k in S: r[k] *= 1.3; 
            manip += 1
        idx, info = basket_index(COMPS, q(r))
        out = g.check(p[0], idx, p[1], info)
        if out is None: safe += 1
        else: p = (out, info)
    print(f"attack={attack}: {safe}/90 safe-mode epochs (attacker manipulated {manip} epochs, weight {t:.0%})")
# no real event: attacker alternates two levels every epoch
g = Guard(); p = prev; safe = 0
hi = sorted(rel, key=lambda k: -rel[k]); H, th = [], 0
for k in hi:
    if th + w[k] < 0.25: H.append(k); th += w[k]
rel0 = {k: v for k, v in rel.items()}; rel0["USD"] /= 1.4
for e in range(90):
    r = dict(rel0)
    if e % 2:
        for k in S: r[k] *= 1.3
    else:
        for k in H: r[k] /= 1.3
    idx, info = basket_index(COMPS, q(r))
    out = g.check(p[0], idx, p[1], info)
    safe += out is None
    if out is not None: p = (out, info)
print(f"no real event, attacker alternates bottom set x1.3 / top set /1.3 (each <25% weight) every epoch: {safe}/90 safe-mode epochs")
