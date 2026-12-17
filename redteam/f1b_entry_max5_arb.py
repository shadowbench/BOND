"""F1b: no manipulation at all. S falls from 10 to 7 over 4 epochs while B sits 1% above peg.
Entries are priced at max(last 5 auction prices) = 10, so anyone buying S at 7 in the auction
and entering gets 10 B-of-REF per S: a riskless 40%+ return per epoch, up to the B cap."""
from common import *
PB = 101 * UNIT // 100
st = mk(extra_B={"arb": 10**8 * UNIT})
path = [10, 9, 8, 7.5, 7, 7, 7, 7]
tot_paid = tot_got = 0
for e, p in enumerate(path):
    P = Fr(p).limit_denominator(100)
    honest_book(st, P, size=10**6)
    if e >= 1:
        rp = st.reference_price()
        cap_b = st.supply_B() * st.p.e_ppm_per_day // 10**6
        q = int(Fr(cap_b) / (rp * Fr(PB, UNIT)))
        b_before = st.B["arb"]; s_before = st.S.get("arb", 0)
        st.order_buy_S("arb", q, P * Fr(101, 100))  # buy S at market
        pi = st.run_auction()
        bought = st.S.get("arb", 0) - s_before
        paid = b_before - st.B["arb"]
        st.request_entry("arb", bought)
        # close with the auction already run this epoch
        price_S = max(1, int(st.reference_price() * PB))
        b1 = st.B["arb"]
        rec = st.close_epoch(price_S, PB)
        got = st.B["arb"] - b1
        tot_paid += paid; tot_got += got
        print(f"epoch {e}: S trades {float(pi):5.2f}, entry priced at max5 {float(st.reference_price()):5.2f}: "
              f"paid {paid/UNIT:12,.0f} B for {bought/UNIT:10,.0f} S -> minted to arb {got/UNIT:12,.0f} B  ({got/paid-1:+.1%})")
    else:
        st.close_epoch_auction(PB)
print(f"total: paid {tot_paid/UNIT:,.0f} B, received {tot_got/UNIT:,.0f} B, profit {(tot_got-tot_paid)/UNIT:,.0f} B")
