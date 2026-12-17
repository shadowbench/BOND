"""F9: free state/compute bloat. (a) transfers below 1000 micro pay a fee of 0, so accounts can be
created for free; (b) auction orders of 1 micro at distinct limits escrow ~1 micro each, all returned,
and clear() is O(orders x candidate prices) = quadratic."""
import time
from common import *
st = mk(extra_B={"att": 100 * UNIT}, extra_S={"att": 10 * UNIT})
b0 = st.B["att"]
for i in range(20000):
    st.transfer("att", f"sybil{i}", 999)
print(f"(a) 20,000 transfers of 999 micro: fees paid {sum(st.fees_paid.values())} micro, accounts now {len(st.B)}, "
      f"credits entries {len(st.credits)}")
for n in (1000, 2000, 4000):
    st = mk(extra_B={"att": 10**6 * UNIT}, extra_S={"att": 10**6 * UNIT})
    honest_book(st, Fr(10))
    for i in range(n):
        st.order_buy_S("att", 1, Fr(1, 1000) + Fr(i, 10**7))
        st.order_sell_S("att", 1, Fr(1000) + Fr(i, 10**4))
    b0, s0 = st.B["att"] + sum(e for w,_,_,e in st.buys if w=="att"), st.S["att"] + sum(x for w,x,_ in st.sells if w=="att")
    t = time.time(); st.run_auction(); dt = time.time() - t
    print(f"(b) {2*n:5d} junk orders: clearing took {dt:6.2f} s; attacker net cost {b0-st.B['att']} micro-B, {s0-st.S['att']} micro-S")
