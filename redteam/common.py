import sys
sys.path.insert(0, __import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__file__)), ".."))
from fractions import Fraction as Fr
from centaura.protocol import State, Params, UNIT, ProtocolError

def mk(Bsup=10**9, Ssup=10**8, price=10, extra_B=None, extra_S=None):
    st = State(p=Params(epochs_per_day=1))
    B = {"mm": Bsup * UNIT // 2, "h": Bsup * UNIT // 2}
    S = {"mm": Ssup * UNIT // 2, "h": Ssup * UNIT // 2}
    for k, v in (extra_B or {}).items(): B[k] = v
    for k, v in (extra_S or {}).items(): S[k] = v
    st.genesis(B, S, price=Fr(price))
    return st

def honest_book(st, P, size=10**4):
    """an honest market maker quoting around true price P each epoch"""
    st.order_buy_S("mm", size * UNIT, P * Fr(99, 100))
    st.order_sell_S("mm", size * UNIT, P * Fr(101, 100))
    st.order_buy_S("mm", 10 * UNIT, P); st.order_sell_S("mm", 10 * UNIT, P)

def val(st, who, P):
    """value in B at true S price P (incl. escrow, vesting)"""
    b = st.B.get(who, 0) + st.exit_q.get(who, 0)
    s = st.S.get(who, 0) + st.entry_q.get(who, 0) + sum(t - r for w, t, r, _ in st.vest if w == who)
    return (b + s * P) / UNIT
