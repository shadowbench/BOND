"""Ballast reference protocol, v0.1.

A deterministic state machine for money with no issuer and no collateral.

Two tokens
  B  the stable unit, meant to trade at REF (one reference unit, e.g. $1)
  S  the share token that absorbs volatility

Three rules
  1. Exits are batched by epoch and filled pro rata: within an epoch the
     order and time of requests do not matter.
  2. Minting of S (contraction) is capped per day at a fraction G of the S
     supply, so S cannot hyperinflate.
  3. Transfer fees go into a pool that refunds the fees of people who pay,
     funded also by a share of expansion seigniorage. A refund never exceeds
     the fees an account paid, so trading with yourself never earns money.

All amounts are integers in micro-units (1 unit = 10**6). Prices come from a
price feed as integers in micro-reference-units per whole token. The feed is
the protocol's one external input (the anchor problem, section 5).
Rounding dust always goes to the reserve, never to an account.
"""
from __future__ import annotations
from dataclasses import dataclass, field

UNIT = 10**6


@dataclass(frozen=True)
class Params:
    epochs_per_day: int = 1          # epoch length: 1 = daily windows
    g_ppm_per_day: int = 20_000      # S mint cap: 2% of S supply per day
    e_ppm_per_day: int = 20_000      # B expansion cap: 2% of B supply per day
    fee_ppm: int = 1_000             # transfer fee: 0.1%
    rho_ppm: int = 100_000           # share of expansion seigniorage to the fee pool


class ProtocolError(Exception):
    pass


@dataclass
class State:
    p: Params = field(default_factory=Params)
    B: dict = field(default_factory=dict)      # account -> B balance
    S: dict = field(default_factory=dict)      # account -> S balance
    exit_q: dict = field(default_factory=dict)  # account -> B escrowed to exit
    entry_q: dict = field(default_factory=dict) # account -> S escrowed to enter
    fees_paid: dict = field(default_factory=dict)  # this epoch
    pool: int = 0          # B held for fee refunds
    reserve: int = 0       # B dust and unrefunded pool, burned in contraction
    epoch: int = 0
    s_day_start: int = 0   # S supply at start of current day (for the cap)
    b_day_start: int = 0
    s_minted_today: int = 0
    b_minted_today: int = 0
    log: list = field(default_factory=list)

    # ---------------- supplies ----------------
    def supply_B(self) -> int:
        return sum(self.B.values()) + sum(self.exit_q.values()) + self.pool + self.reserve

    def supply_S(self) -> int:
        return sum(self.S.values()) + sum(self.entry_q.values())

    # ---------------- genesis ----------------
    def genesis(self, B: dict, S: dict):
        if self.supply_B() or self.supply_S():
            raise ProtocolError("genesis twice")
        self.B = {k: int(v) for k, v in B.items() if v}
        self.S = {k: int(v) for k, v in S.items() if v}
        self.s_day_start, self.b_day_start = self.supply_S(), self.supply_B()

    # ---------------- user actions ----------------
    def transfer(self, frm: str, to: str, amount: int):
        amount = int(amount)
        fee = amount * self.p.fee_ppm // 10**6
        if amount <= 0 or self.B.get(frm, 0) < amount + fee:
            raise ProtocolError("insufficient B")
        self.B[frm] -= amount + fee
        self.B[to] = self.B.get(to, 0) + amount
        self.pool += fee
        self.fees_paid[frm] = self.fees_paid.get(frm, 0) + fee

    def request_exit(self, who: str, amount: int):
        amount = int(amount)
        if amount <= 0 or self.B.get(who, 0) < amount:
            raise ProtocolError("insufficient B")
        self.B[who] -= amount
        self.exit_q[who] = self.exit_q.get(who, 0) + amount

    def cancel_exit(self, who: str):
        amt = self.exit_q.pop(who, 0)
        self.B[who] = self.B.get(who, 0) + amt

    def request_entry(self, who: str, amount_S: int):
        amount_S = int(amount_S)
        if amount_S <= 0 or self.S.get(who, 0) < amount_S:
            raise ProtocolError("insufficient S")
        self.S[who] -= amount_S
        self.entry_q[who] = self.entry_q.get(who, 0) + amount_S

    def cancel_entry(self, who: str):
        amt = self.entry_q.pop(who, 0)
        self.S[who] = self.S.get(who, 0) + amt

    # ---------------- epoch close ----------------
    def close_epoch(self, price_S: int, price_B: int = UNIT):
        """Settle one epoch. price_S, price_B: feed prices in micro-REF per token.

        Contraction (price_B below REF, or any queued exits) fills exits at
        REF in S, pro rata, within the S mint cap. Expansion (price_B above
        REF) fills entries pro rata within the B expansion cap.
        """
        p = self.p
        if price_S <= 0:
            raise ProtocolError("bad price")
        epd = p.epochs_per_day
        if self.epoch % epd == 0:      # new day: reset the daily caps
            self.s_day_start, self.b_day_start = self.supply_S(), self.supply_B()
            self.s_minted_today = self.b_minted_today = 0
        rec = {"epoch": self.epoch}

        # --- 1. burn the reserve first: it shrinks B supply for free
        # (reserve is B nobody owns; burning it is pure contraction)
        rec["reserve_burned"] = self.reserve
        self.reserve = 0

        # --- 2. contraction: pro-rata exits, S mint capped per day
        Q = sum(self.exit_q.values())
        cap_day = self.s_day_start * p.g_ppm_per_day // 10**6
        cap_epoch = max(0, min(cap_day - self.s_minted_today,
                               cap_day // epd if epd > 1 else cap_day))
        # B value (micro-REF) the capped mint can pay for
        A = cap_epoch * price_S // UNIT
        F = min(Q, A)                      # B to fill this epoch
        minted = 0
        if Q and F:
            new_q = {}
            for who, q in self.exit_q.items():
                f = q * F // Q             # pro rata, rounded down
                s = f * UNIT // price_S    # S paid at REF, rounded down
                self.S[who] = self.S.get(who, 0) + s
                minted += s
                if q - f:
                    new_q[who] = q - f     # unfilled stays, no seniority
            filled = Q - sum(new_q.values())
            self.exit_q = new_q
            # filled B is burned (it simply leaves supply)
            rec["exit_filled_B"] = filled
        self.s_minted_today += minted
        rec.update(exit_queued_B=Q, s_minted=minted)

        # --- 3. expansion: only when B trades above REF
        E = sum(self.entry_q.values())
        b_minted = 0
        if price_B > UNIT and E:
            cap_b_day = self.b_day_start * p.e_ppm_per_day // 10**6
            cap_b = max(0, min(cap_b_day - self.b_minted_today,
                               cap_b_day // epd if epd > 1 else cap_b_day))
            want = E * price_S // UNIT         # B value of queued S
            G = min(want, cap_b)
            new_e = {}
            burned_S = 0
            for who, e in self.entry_q.items():
                g = G * e // want if want else 0      # B granted, pro rata
                s_used = -(-g * UNIT // price_S)      # S burned, rounded up
                if s_used > e:                        # never pay for S not burned
                    s_used = e
                    g = e * price_S // UNIT
                user_b = g - g * p.rho_ppm // 10**6
                self.B[who] = self.B.get(who, 0) + user_b
                self.pool += g - user_b               # seigniorage share
                b_minted += g
                burned_S += s_used
                if e - s_used:
                    new_e[who] = e - s_used
            self.entry_q = new_e
            self.b_minted_today += b_minted
            rec.update(entry_burned_S=burned_S)
        rec["b_minted"] = b_minted

        # --- 4. fee refunds: each payer gets back at most what it paid
        T = sum(self.fees_paid.values())
        refunded = 0
        rec["refund_by"] = {}
        if T:
            budget = min(self.pool, T)
            for who, f in self.fees_paid.items():
                r = f * budget // T
                self.B[who] = self.B.get(who, 0) + r
                refunded += r
                rec["refund_by"][who] = (r, f)
        self.reserve += self.pool - refunded   # surplus backs the next contraction
        self.pool = 0
        self.fees_paid = {}
        rec["refunded"] = refunded

        self.epoch += 1
        self.log.append(rec)
        return rec
