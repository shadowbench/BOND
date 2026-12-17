"""F1c: after ONE epoch of self-crossing at L, the protocol's own buyback (limit 1.05 x max-of-5)
keeps the auction price at or above L: in the flat volume plateau between the honest seller's limit
and the buyback's limit, the clearing rule picks the price closest to the last price, i.e. the top.
The reserve pays ~10x for S, every epoch, to whoever sells; the max-of-5 reference never decays."""
import sys
from common import *
V = int(sys.argv[1]) if len(sys.argv) > 1 else 10   # organic crossing volume at the true price
P = Fr(10); PB = 101 * UNIT // 100
st = mk(extra_B={"att": 10**7 * UNIT}, extra_S={"att": 10**6 * UNIT})
v0 = val(st, "att", P)
for e in range(20):
    st.order_buy_S("mm", 10**4 * UNIT, P * Fr(99, 100)); st.order_sell_S("mm", 10**4 * UNIT, P * Fr(101, 100))
    st.order_buy_S("mm", V * UNIT, P); st.order_sell_S("mm", V * UNIT, P)
    st.request_entry("h", 10**4 * UNIT)          # honest entries feed seigniorage -> reserve
    if e == 3:
        q = 3 * 10**4 * UNIT
        st.order_buy_S("att", q, Fr(100)); st.order_sell_S("att", q, Fr(100))
    if e > 3:                                     # attacker sells S into the buyback at the top
        st.order_sell_S("att", 2 * 10**4 * UNIT, Fr(100))
    r0 = st.reserve
    rec = st.close_epoch_auction(PB)
    print(f"epoch {e:2d}: reserve at auction {r0/UNIT:12,.0f}  clears {float(rec['auction_price'] or 0):8.2f}  "
          f"ref {float(st.reference_price()):8.2f}  buyback_S {rec['buyback_S']/UNIT:9,.0f}")
print(f"attacker value at true price 10: {v0:,.0f} -> {val(st,'att',P):,.0f}  (gain {val(st,'att',P)-v0:,.0f} B)")
