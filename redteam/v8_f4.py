"""F4: within an issuer, the median across chains of an EVEN number of live chains is the midpoint
(statistics.median), with no agreement check. With 3 chains, one chain down + one chain lying moves
every issuer's price halfway to the lie, unboundedly. If the lying chain hosts all components, all
issuers and all components move together: the move looks 'broad' and the Guard accepts it at once."""
from common import *
from centaura.basket import Quote, Component, basket_index, Guard, guarded_index
SPEC = [("USD", .22), ("EUR", .18), ("CNY", .12), ("JPY", .08), ("GBP", .06), ("INR", .05), ("CHF", .04),
        ("BRL", .03), ("GOLD", .08), ("OIL", .06), ("WHEAT", .04), ("COPPER", .04)]
COMPS = [Component(n, w, 1.0) for n, w in SPEC]
def quotes(lie=1.0, down=(), liar_chain="c1", comps=None):
    qs = []
    for n, _ in SPEC:
        for i in range(5):
            for c in ("c0", "c1", "c2"):
                if c in down: continue
                p = 1.0 * (lie if c == liar_chain and (comps is None or n in comps) else 1.0)
                qs.append(Quote(n, f"i{i}", c, p, 1e6))
    return qs
g = Guard()
prev = basket_index(COMPS, quotes())
print("honest index", prev[0])
for lie in (1.3, 3.0, 0.5):
    for down in ((), ("c0",)):
        idx, info = basket_index(COMPS, quotes(lie, down))
        acc = guarded_index(prev[0], idx, prev[1], info)
        print(f"chain c1 lies x{lie}, chains down {down or 'none'}: index {('%.4f' % idx) if idx else 'none (component refused)'}  guard -> {'ACCEPTED' if acc else 'safe mode'}")
# also: per-issuer 2-chain listings (no outage needed)
idx, info = basket_index(COMPS, [q for q in quotes(2.0) if q.chain != "c2"])
print(f"issuers listed on only 2 chains, one lies x2: index {('%.4f' % idx) if idx else 'none (refused)'}, guard -> {'ACCEPTED' if idx and guarded_index(prev[0], idx, prev[1], info) else 'safe mode'}")
