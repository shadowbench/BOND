"""F1: expansion entries are priced at max(last 5 auction prices). One epoch of
self-crossing orders in the auction sets that max; the attacker's queued entry
then mints B at 10x the S price for 5 epochs."""
from common import *

P = Fr(10)          # true S price, B per S
PB = 101 * UNIT // 100   # B 1% above peg -> expansion epochs
L = Fr(100)         # pumped price
st = mk(extra_B={"att": 5 * 10**6 * UNIT}, extra_S={"att": 2 * 10**6 * UNIT})
B0, S0 = st.supply_B(), st.supply_S()
v0 = val(st, "att", P)
for e in range(6):
    honest_book(st, P)
    if e == 0:   # pump: buy and sell to self at L, volume > honest sell volume
        q = 3 * 10**4 * UNIT
        st.order_buy_S("att", q, L); st.order_sell_S("att", q, L)
    # attacker queues as many S as the B cap can absorb
    cap_b = st.supply_B() * st.p.e_ppm_per_day // 10**6
    need = int(Fr(cap_b) / (st.reference_price() if e else L) / Fr(PB, UNIT)) + UNIT
    st.request_entry("att", min(need, st.S["att"]))
    rec = st.close_epoch_auction(PB)
    print(f"epoch {e}: auction price {float(rec['auction_price'] or 0):6.2f}  ref(max5) {float(st.reference_price()):6.2f}"
          f"  b_minted {rec['b_minted']/UNIT:14,.0f}  S burned {rec.get('entry_burned_S',0)/UNIT:12,.0f}"
          f"  att value {val(st,'att',P):16,.0f}")
v1 = val(st, "att", P)
print(f"attacker value at true S price {float(P)}: {v0:,.0f} -> {v1:,.0f} B  (gain {v1-v0:,.0f} B)")
print(f"B supply {B0/UNIT:,.0f} -> {st.supply_B()/UNIT:,.0f}  (+{(st.supply_B()-B0)/B0:.2%})")
print(f"fair B for the S burned would have been 10 B/S * 1.01")
