"""F2: pumping the auction once (self-cross at 10x) makes exits price S at max-of-5 = 10x for the next
5 epochs: queued exiters are filled at 1/10 of fair value, and because the B fill capacity A = cap*price_S
also rises 10x, the queue is drained fast at the bad price. Who gains: S holders (less dilution)."""
from common import *
import sys
pump = len(sys.argv) > 1
P = Fr(10); PB = 97 * UNIT // 100
st = mk(extra_B={"att": 10**7 * UNIT, "ex": 5 * 10**7 * UNIT}, extra_S={"att": 10**6 * UNIT})
st.p = Params(epochs_per_day=1, vest_days=1)
st.request_exit("ex", 5 * 10**7 * UNIT)
S0 = st.supply_S()
for e in range(40):
    honest_book(st, P)
    if pump and e == 0:
        q = 3 * 10**4 * UNIT
        st.order_buy_S("att", q, Fr(100)); st.order_sell_S("att", q, Fr(100))
    rec = st.close_epoch_auction(PB)
    if "episode_settled" in rec and not st.exit_q:
        break
for _ in range(3): st.close_epoch_auction(PB) if False else None
print(f"pump={pump}: exiter queued 50,000,000 B; S minted {(st.supply_S()-S0)/UNIT:,.0f} (incl. pending vest); "
      f"exiter value at true S=10: {val(st,'ex',P):,.0f} B  (fair ~ 50,000,000 * 0.97/... = REF value)")
print(f"attacker cost (value change at S=10): {val(st,'att',P) - (10**7 + 10**7):,.0f} B")
