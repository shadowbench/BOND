"""F5: action_scale prices the attack as moving half of each component's agreeing depth. But medians
are by COUNT, not depth: to move a component the attacker moves the median chain of a majority of
issuers, i.e. the 2 shallowest of 3 chains in the 3 shallowest of 5 issuers. With uneven depth the
true cost is a small fraction of the modelled one, so the profit bound (0.1% of E) is off by that factor.
Uses action_scale's own cost model (V*x^2/8 per block) for both sides."""
from common import *
from centaura.basket import Quote, Component, basket_index, action_scale, TRIM, SAFETY
SPEC = [("USD", .22), ("EUR", .18), ("CNY", .12), ("JPY", .08), ("GBP", .06), ("INR", .05), ("CHF", .04),
        ("BRL", .03), ("GOLD", .08), ("OIL", .06), ("WHEAT", .04), ("COPPER", .04)]
COMPS = [Component(n, w, 1.0) for n, w in SPEC]
def run(issuer_split, chain_split, label):
    qs = []
    for n, _ in SPEC:
        for i, iw in enumerate(issuer_split):
            for c, cw in enumerate(chain_split):
                qs.append(Quote(n, f"i{i}", f"c{c}", 1.0, 1e7 * iw * cw))
    idx, info = basket_index(COMPS, qs)
    w, dep = info["weights"], info["depth"]
    E = 1e9
    s = action_scale(info, E)
    allowed = s * E
    # model's a (re-derived exactly as in action_scale)
    order = sorted(w, key=lambda k: dep[k] / w[k]); a_m = got = 0
    for k in order:
        a_m += 7200 * (dep[k] / 2) / 8; got += w[k]
        if got > TRIM: break
    a_model = a_m / got**2            # before SAFETY
    # true cheapest: per component, cheapest majority of issuers, each its cheapest majority of chains
    nI, nC = len(issuer_split), len(chain_split)
    per_issuer = sorted(issuer_split)  # relative depth
    chain_cost = sum(sorted(chain_split)[: nC // 2 + 1])
    def true_cost(k):
        return sum(sorted(1e7 * iw * chain_cost for iw in issuer_split)[: nI // 2 + 1])
    order = sorted(w, key=lambda k: true_cost(k) / w[k]); a_t = got = 0
    for k in order:
        a_t += 7200 * true_cost(k) / 8; got += w[k]
        if got > TRIM: break
    a_true = a_t / got**2
    profit = allowed**2 / (4 * a_true)
    print(f"{label:45s} scale {s:.4f}  model cost/true cost {a_model/a_true:6.1f}x  "
          f"max attack profit {profit/allowed:.3%} of E (bound {0.001:.1%})")
run([1, 1, 1, 1, 1], [1, 1, 1], "even depth")
run([0.96, .01, .01, .01, .01], [1, 1, 1], "one deep issuer, 4 thin")
run([1, 1, 1, 1, 1], [0.98, .01, .01], "one deep chain per issuer")
run([0.96, .01, .01, .01, .01], [0.98, .01, .01], "both")
