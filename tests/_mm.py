"""Shared test helpers (v0.9): limits are integer micro-B per whole S, and a
trade counts as a price only above a notional floor, so the market maker's
heartbeat trade is sized to 0.2% of S supply."""
from fractions import Fraction as Fr

UNIT = 10**6


def tick(x):
    """Round a price to the protocol's tick: 1 micro-B per whole S."""
    return Fr(max(1, round(Fr(x) * UNIT)), UNIT)


def beat(st, who, P):
    """The market maker's honest heartbeat: buy and sell at P, 0.2% of S supply."""
    q = max(10 * UNIT, st.supply_S() // 500)
    P = tick(P)
    if st.B.get(who, 0) >= -(-(q * P.numerator) // P.denominator) and st.S.get(who, 0) >= q:
        st.order_buy_S(who, q, P); st.order_sell_S(who, q, P)
