"""Bond reference protocol, v0.8 (after the red-team review).

A deterministic state machine for money with no issuer and no collateral.

Two tokens
  B  the stable unit, meant to trade at REF (one reference unit, e.g. $1)
  S  the share token that absorbs volatility

Three rules
  1. Exits are batched by epoch and filled pro rata. All S minted during a
     contraction episode is pooled and settled at its end, the same amount
     per B exited, then vested linearly: when inside an episode you asked to
     leave does not matter.
  2. Minting of S (contraction) is capped per day at a fraction G of the S
     supply, so S cannot hyperinflate.
  3. Transfer fees go into a pool. Each fee's refund right is split between
     payer and payee, so both sides of real commerce are rewarded; no payment
     earns back more than its own fee, so paying yourself never profits.
     Surplus buys back and burns S.

All amounts are integers in micro-units (1 unit = 10**6). Prices come from a
price feed as integers in micro-reference-units per whole token. The feed is
the protocol's one external input (the anchor problem, section 5).
Rounding dust always goes to the reserve, never to an account.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from fractions import Fraction
from .auction import clear
from .anchor import anchor_price

UNIT = 10**6


@dataclass(frozen=True)
class Params:
    epochs_per_day: int = 1          # epoch length: 1 = daily windows
    g_ppm_per_day: int = 20_000      # S mint cap: 2% of S supply per day
    e_ppm_per_day: int = 20_000      # B expansion cap: 2% of B supply per day
    fee_ppm: int = 1_000             # transfer fee: 0.1%
    rho_ppm: int = 100_000           # share of expansion seigniorage to the fee pool
    episode_max_days: int = 90       # backstop: settle an episode after this long
    episode_dust_ppm: int = 1_000    # settle once the queue left is below 0.1% of what was filled
    payee_share_ppm: int = 500_000   # half of each fee's refund right goes to the payee
    stale_epochs: int = 5            # no auction trade for this long -> safe mode
    vest_days: int = 30              # settled S unlocks linearly over this long
    price_window: int = 5            # the reference price of S is the median of the last K auction prices
    exit_price_rule: str = "ref"     # kept for old tests: "max" prices exits at the window max (v0.7, unsafe)
    ref_step_ppm: int = 50_000       # the reference price of S moves at most 5% per epoch
    min_order: int = 1_000           # smallest auction order (micro-S): no free junk orders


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
    credits: dict = field(default_factory=dict)    # refund rights this epoch (payer and payee)
    epochs_since_trade: int = 0
    pool: int = 0          # B held for fee refunds
    reserve: int = 0       # B dust and unrefunded pool, burned in contraction
    epoch: int = 0
    s_day_start: int = 0   # S supply at start of current day (for the cap)
    b_day_start: int = 0
    s_minted_today: int = 0
    b_minted_today: int = 0
    ep_pool: int = 0       # S minted in the current episode, held in escrow
    ep_filled: dict = field(default_factory=dict)  # account -> B filled this episode
    ep_start: int = -1     # epoch the current episode began (-1: none)
    vest: list = field(default_factory=list)  # [account, total, released, start_epoch]
    buys: list = field(default_factory=list)  # (who, S wanted, max B per S, B escrowed)
    sells: list = field(default_factory=list) # (who, S escrowed, min B per S)
    last_price: Fraction = Fraction(0)        # last auction price, B per S
    ref: Fraction = Fraction(0)               # reference price of S: step-limited median of the window
    prices: list = field(default_factory=list) # recent auction prices (window)
    log: list = field(default_factory=list)

    # ---------------- supplies ----------------
    def supply_B(self) -> int:
        return (sum(self.B.values()) + sum(self.exit_q.values()) + self.pool + self.reserve
                + sum(e for _, _, _, e in self.buys))

    def supply_S(self) -> int:
        return (sum(self.S.values()) + sum(self.entry_q.values()) + self.ep_pool
                + sum(t - r for _, t, r, _ in self.vest) + sum(x for _, x, _ in self.sells))

    # ---------------- genesis ----------------
    def genesis(self, B: dict, S: dict, price=None):
        if self.supply_B() or self.supply_S():
            raise ProtocolError("genesis twice")
        self.B = {k: int(v) for k, v in B.items() if v}
        self.S = {k: int(v) for k, v in S.items() if v}
        self.s_day_start, self.b_day_start = self.supply_S(), self.supply_B()
        if price is not None:
            self.last_price = Fraction(price)   # opening reference, B per S
            self.prices = [self.last_price] * self.p.price_window   # seed the window
            self.ref = self.last_price

    # ---------------- user actions ----------------
    def transfer(self, frm: str, to: str, amount: int):
        amount = int(amount)
        fee = -(-amount * self.p.fee_ppm // 10**6)    # rounded up: no free transfers (finding 10)
        if amount <= 0 or self.B.get(frm, 0) < amount + fee:
            raise ProtocolError("insufficient B")
        self.B[frm] -= amount + fee
        self.B[to] = self.B.get(to, 0) + amount
        self.pool += fee
        self.fees_paid[frm] = self.fees_paid.get(frm, 0) + fee
        # the refund right of this fee is split between payer and payee:
        # merchants earn from customers, but no payment ever earns more back
        # than its own fee, so paying yourself never profits
        to_payee = fee * self.p.payee_share_ppm // 10**6
        self.credits[frm] = self.credits.get(frm, 0) + fee - to_payee
        self.credits[to] = self.credits.get(to, 0) + to_payee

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

    def order_buy_S(self, who: str, q: int, max_price):
        q, lim = int(q), Fraction(max_price)
        esc = -(-(q * lim).numerator // (q * lim).denominator)
        if q < max(1, self.p.min_order) or lim <= 0 or self.B.get(who, 0) < esc:
            raise ProtocolError("bad buy order")
        self.B[who] -= esc
        self.buys.append((who, q, lim, esc))

    def order_sell_S(self, who: str, s: int, min_price):
        s = int(s)
        if s < max(1, self.p.min_order) or self.S.get(who, 0) < s or Fraction(min_price) <= 0:
            raise ProtocolError("bad sell order")
        self.S[who] -= s
        self.sells.append((who, s, Fraction(min_price)))

    def run_auction(self):
        """Clear the epoch's batch auction; unfilled escrow goes back.
        Returns the price (B per S) or None if nothing crossed.

        Buyback: B in the reserve (unrefunded fees, rounding dust) bids for S
        at up to the reference price (not above it: a bid above the reference
        held a one-off pump in place, finding 2); S bought is burned.

        After clearing, the reference price moves toward the median of the
        last K auction prices by at most ref_step_ppm (findings 1-3): one
        epoch of self-trading can neither set it nor move it far."""
        PROT = "__protocol__"
        self.buyback_S = 0
        ref = self.reference_price()
        if self.reserve > 0 and ref > 0:
            lim = ref
            q = int(Fraction(self.reserve) / lim)
            if q > 0:
                esc = -(-(q * lim).numerator // (q * lim).denominator)
                esc = min(esc, self.reserve)
                self.reserve -= esc
                self.buys.append((PROT, q, lim, esc))
        pi, fills = clear([(w, q, l) for w, q, l, _ in self.buys], self.sells, ref if ref > 0 else self.last_price)
        for who, _, _, esc in self.buys:
            self.B[who] = self.B.get(who, 0) + esc
        for who, x, _ in self.sells:
            self.S[who] = self.S.get(who, 0) + x
        db_tot = ds_tot = 0
        for who, (db, ds) in fills.items():
            self.B[who] = self.B.get(who, 0) + db
            self.S[who] = self.S.get(who, 0) + ds
            db_tot += db; ds_tot += ds
        self.reserve += -db_tot          # B dust: paid by buyers, not received by sellers
        self.auction_dust_S = -ds_tot    # S dust: burned
        self.buys, self.sells = [], []
        self.reserve += self.B.pop(PROT, 0)        # unspent buyback B goes back
        self.buyback_S = self.S.pop(PROT, 0)       # bought S is burned
        self.epochs_since_trade = 0 if pi is not None else self.epochs_since_trade + 1
        if pi is not None:
            self.last_price = pi
        if self.last_price > 0:            # an epoch without trades repeats the last price
            self.prices = (self.prices + [self.last_price])[-self.p.price_window:]
            xs = sorted(self.prices)
            target = xs[(len(xs) - 1) // 2]
            if self.ref <= 0:
                self.ref = target
            else:
                step = Fraction(self.p.ref_step_ppm, 10**6)
                self.ref = min(max(target, self.ref * (1 - step)), self.ref * (1 + step))
        return pi

    def reference_price(self):
        """Price of S for exits: the step-limited median (v0.8). "max" keeps
        v0.7's highest-of-window rule for old tests only."""
        if self.p.exit_price_rule == "max" and self.prices:
            return max(self.prices)
        return self.ref if self.ref > 0 else self.last_price

    def entry_price(self):
        """Price of S for entries: the lower of the reference and every price
        in the window. A pump must hold for the whole window to raise it, and a
        real fall lowers it at once, so entering never buys B at a stale high."""
        xs = list(self.prices) + ([self.ref] if self.ref > 0 else [])
        return min(xs) if xs else self.last_price

    def _close_safe(self, pi, reason):
        """Safe mode: the auction has run; settle refunds and vesting, mint nothing."""
        saved = (self.p.g_ppm_per_day, self.p.e_ppm_per_day)
        object.__setattr__(self.p, "g_ppm_per_day", 0)
        object.__setattr__(self.p, "e_ppm_per_day", 0)
        try:
            rec = self.close_epoch(max(1, int(self.reference_price() * UNIT)), UNIT)
        finally:
            object.__setattr__(self.p, "g_ppm_per_day", saved[0])
            object.__setattr__(self.p, "e_ppm_per_day", saved[1])
        rec.update(anchor=None, anchor_reason=reason, auction_price=pi,
                   auction_dust_S=self.auction_dust_S, buyback_S=self.buyback_S)
        return rec

    def _close_live(self, pi, price_B: int):
        """Live close after the auction has run: exits at the reference price,
        entries at the entry price, both times B's price in REF."""
        if self.last_price <= 0:
            raise ProtocolError("no auction price yet")
        price_S = max(1, int(self.reference_price() * price_B))
        price_S_entry = max(1, int(self.entry_price() * price_B))
        rec = self.close_epoch(price_S, price_B, price_S_entry)
        rec["auction_price"] = pi
        rec["auction_dust_S"] = self.auction_dust_S
        rec["buyback_S"] = self.buyback_S
        return rec

    def close_epoch_anchored(self, readings):
        """v0.5 close: B's price in REF comes from proven market readings.
        In safe mode (no quorum, or sources disagree) the epoch settles the
        auction and refunds but mints nothing: no S for exits, no new B."""
        price, reason = anchor_price(readings)
        pi = self.run_auction()          # first, so this epoch's trade (or not) counts
        if price is not None and self.epochs_since_trade >= self.p.stale_epochs:
            price, reason = None, f"safe mode: no auction trade for {self.epochs_since_trade} epochs"
        if price is None:
            return self._close_safe(pi, reason)
        rec = self._close_live(pi, int(price * UNIT))
        rec.update(anchor=price, anchor_reason=reason)
        return rec

    def close_epoch_auction(self, price_B: int = UNIT):
        """v0.3 close: the S price comes from the protocol's own auction,
        times the one external input, B's price in REF."""
        pi = self.run_auction()
        return self._close_live(pi, price_B)

    # ---------------- epoch close ----------------
    def close_epoch(self, price_S: int, price_B: int = UNIT, price_S_entry: int = None):
        """Settle one epoch. price_S, price_B: feed prices in micro-REF per token.

        Contraction (price_B below REF, or any queued exits) fills exits at
        REF in S, pro rata, within the S mint cap. Expansion (price_B above
        REF) fills entries pro rata within the B expansion cap.
        """
        p = self.p
        if price_S <= 0:
            raise ProtocolError("bad price")
        pe = price_S if price_S_entry is None else price_S_entry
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
            filled = 0
            for who, q in self.exit_q.items():
                f = q * F // Q             # pro rata, rounded down
                s_i = f * UNIT // price_S  # S at this epoch's reference price
                if s_i:
                    self.vest.append([who, s_i, 0, self.epoch + 1])
                minted += s_i
                filled += f
                if q - f:
                    new_q[who] = q - f     # unfilled stays, no seniority
            self.exit_q = new_q
            rec["exit_filled_B"] = filled       # filled B is burned
        self.s_minted_today += minted
        rec.update(exit_queued_B=Q, s_minted=minted)

        # --- 2b. (v0.8) no episode pool: each fill is paid at its own epoch's
        # reference price and starts vesting at once. Pooling let a late joiner,
        # filled after S recovered, take S minted at the crash price from early
        # exiters (red-team finding 7). Paid at its own price, nobody can take
        # from anybody, and in a falling market a later fill gets more S per B,
        # so running first never pays.
        rec["s_dust_burned"] = 0

        # --- 3. expansion: only when B trades above REF
        E = sum(self.entry_q.values())
        b_minted = 0
        if price_B > UNIT and E:
            cap_b_day = self.b_day_start * p.e_ppm_per_day // 10**6
            cap_b = max(0, min(cap_b_day - self.b_minted_today,
                               cap_b_day // epd if epd > 1 else cap_b_day))
            want = E * pe // UNIT              # B value of queued S, at the entry price
            G = min(want, cap_b)
            new_e = {}
            burned_S = 0
            for who, e in self.entry_q.items():
                g = G * e // E                        # B granted, pro rata by S escrowed
                s_used = -(-g * UNIT // pe)           # S burned, rounded up
                if s_used > e:                        # never pay for S not burned
                    s_used = e
                    g = e * pe // UNIT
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

        # --- 4. fee refunds: by refund rights (payer and payee share each fee);
        #        total refunds never exceed total fees paid
        T = sum(self.credits.values())
        refunded = 0
        rec["refund_by"] = {}
        if T:
            budget = min(self.pool, T)
            for who, c in self.credits.items():
                r = c * budget // T
                self.B[who] = self.B.get(who, 0) + r
                refunded += r
                rec["refund_by"][who] = (r, c, self.fees_paid.get(who, 0))
        self.reserve += self.pool - refunded   # surplus buys back S next epoch
        self.pool = 0
        self.fees_paid = {}
        self.credits = {}
        rec["refunded"] = refunded

        # --- 5. release vested S linearly
        span = max(1, p.vest_days * epd)
        keep = []
        for v in self.vest:
            who, total, rel, start = v
            due = total * min(span, max(0, self.epoch + 1 - start)) // span
            if due > rel:
                self.S[who] = self.S.get(who, 0) + due - rel
                v[2] = due
            if v[2] < total:
                keep.append(v)
        self.vest = keep

        self.epoch += 1
        self.log.append(rec)
        return rec
