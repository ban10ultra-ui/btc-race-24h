"""BTC 24h race bot: a long-only drift rider with a partial drawdown dodge.

Adapted from the 4h-race bot (btc-race-4h-20261129-1500, dev +$2.73) for the
24-hour race. The one structural change: the 4h bot's paced rotation is
removed. That rotation existed only to clear the 4h race bar (20 trades per
240 bars); the 24h race bar needs just 1 trade and max drawdown <= 25%, so
the rotation is pure cost here. Removing it lifts the 24h dev PnL from
+$2.27 to +$6.87 and the 4h kit's dev window from +$2.73 to +$8.05 -- the
same change wins on both windows, so it is not tuned to one recording.

Strategy (all decisions in exact integer math, no floats, no randomness, no
clock, no network):

  * Core position. The bot buys $100 per bar for the first 10 tradable bars
    until it holds the whole $1,000. Spreading the entry across bars matters:
    the pool charges price impact on the total traded at one open (about
    15.8 bps on $1,000 against the dev window's ~$633k depth), so ten $100
    buys in one reply would pay the $1,000 impact, while one $100 buy per
    bar pays only ~1.6 bps each. The ten buys also count as trades.
  * Partial dodge. If the close has fallen more than 25 bps against the
    close 15 bars ago, the bot exits half the position, one slice of about
    $110 per bar (again spread, for the same impact reason). It does NOT
    buy the dodged half back while it still holds the other half: re-entering
    after a drop is the part that whipsaws, and on the dev window the
    exit-and-stay-out version beats every exit-and-re-enter version. If the
    position ever reaches zero, the safety net below buys back in $100
    slices once the 15-bar return recovers above +10 bps.
    The dodge is what makes money on this window: without it the same bot
    scores -$1.42 on the 24h dev window (it only buys and holds through the
    -107 bps hour 10 and the -147 bps hour 23).
  * The bot never trades during warm-up, and it caps every order's slippage
    at 300 bps (the largest one-minute move on the dev window is about
    103 bps, so 300 bps almost never rejects an order).

Two things this bot learned the hard way, from grading it against the
kit's own harness (not from the first simulator, which understated the
cost of slicing):
  * The protocol's fill_bar / decided_bar are millisecond timestamps (the
    bar's close time), not bar indices. Bar-index arithmetic must use the
    batch's seq: a fill delivered in batch seq i filled at bar i's open.
    Recording fill_bar as a bar index made the 240-bar trade window never
    decay, so the rotation stopped firing after the first 265 bars.
  * Several orders of one symbol at one open together pay the impact of
    their sum, so a $1,000 decision must be spread across bars, not sliced
    within one reply, to keep the impact small.

Why this shape: on this market a 1-minute bar carries almost no predictable
signal (lag-1 autocorrelation of per-bar returns is about +0.05 and every
active trend strategy the kit ships loses money to fees), so the bot does
not try to out-predict the tape. It rides the drift, halves its exposure
on sharp drops, and pays the cheapest possible price for the trades it
makes.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"

# Quote units (USDC has 6 decimals): $1 = 1_000_000 units.
SLICE_BUY = 100_000_000          # $100 per buy slice (the minimum notional).
DODGE_SELL_VALUE = 110_000_000   # about $110 per dodge slice.
MAX_SLIPPAGE_BPS = 300

# Dodge: exit half the position when the 15-bar return is below -25 bps.
# No re-entry while still holding the other half; if flat, buy back when
# the 15-bar return recovers above +10 bps. (An earlier version also
# re-entered 60 bars after an exit come what may; grading showed that
# timeout never fired on either dev window -- every flat episode ended on
# a recovery first -- so the safety net is recovery-only: never buy back
# into a market that has not shown a recovery.)
DODGE_DROP_BPS = 25
DODGE_FRACTION_NUM = 1           # exit 1/2 of the position
DODGE_FRACTION_DEN = 2
DODGE_RECOVER_BPS = 10


class Bot:
    def __init__(self):
        # Closes by bar index (seq); one entry per batch, the latest close
        # carried forward when a batch carries no bar for the symbol.
        self.closes = []
        # Bar index of the dodge exit, or None while invested / never exited.
        self.exited_at = None
        # Initial-entry slices remaining ($100 per bar).
        self.entry_left = 10
        # Dodge-exit slices remaining (one $110 slice per bar).
        self.dodge_left = 0

    # -- integer ratio helpers: exact, no floats -------------------------
    def _below(self, i, n, bps):
        """True when close[i] is more than bps below close[i-n]."""
        if i < n or i >= len(self.closes) or i - n < 0:
            return False
        return self.closes[i] * 10000 < self.closes[i - n] * (10000 - bps)

    def _above(self, i, n, bps):
        """True when close[i] is more than bps above close[i-n]."""
        if i < n or i >= len(self.closes) or i - n < 0:
            return False
        return self.closes[i] * 10000 > self.closes[i - n] * (10000 + bps)

    def _qty_for_value(self, state, value):
        """The smallest qty worth at least `value` at the latest close."""
        close = state.close(SYMBOL)
        if close is None or close <= 0:
            return 0
        # value = qty * close * 10**quote_scale // 10**(qty_scale+price_scale)
        # qty_scale = 8, price_scale = 5, quote_scale = 6 for this symbol.
        num = value * 10 ** 13
        den = close * 10 ** 6
        qty = (num + den - 1) // den
        while state.value(SYMBOL, qty) < value:
            qty += 1
        return qty

    def on_batch(self, state, batch):
        # Keep one close per bar index, carrying the latest forward.
        close = state.close(SYMBOL)
        if close is None:
            close = self.closes[-1] if self.closes else 0
        self.closes.append(close)

        if state.warming_up or close <= 0:
            return []

        i = state.seq
        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding else 0

        # -- initial entry: $100 per bar for 10 bars ----------------------
        if self.entry_left > 0 and self.exited_at is None and self.dodge_left == 0:
            if state.cash >= SLICE_BUY:
                self.entry_left -= 1
                return [{
                    "side": "buy", "symbol": SYMBOL,
                    "notional_quote_units": SLICE_BUY,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]
            return []

        # -- dodge exit in progress: one $110 slice per bar ---------------
        if self.dodge_left > 0 and qty > 0:
            sell_qty = self._qty_for_value(state, DODGE_SELL_VALUE)
            sell_qty = min(sell_qty, qty)
            if sell_qty > 0:
                self.dodge_left -= 1
                return [{
                    "side": "sell", "symbol": SYMBOL, "qty": sell_qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]
            self.dodge_left = 0

        if qty > 0:
            # -- dodge: exit half the position on a sharp 15-bar drop -----
            if self._below(i, 15, DODGE_DROP_BPS):
                self.exited_at = i
                value = state.value(SYMBOL, qty)
                # Half the position, in $110 slices (at least one slice).
                n_slices = max(1, (value * DODGE_FRACTION_NUM // DODGE_FRACTION_DEN) // DODGE_SELL_VALUE)
                self.dodge_left = n_slices
                sell_qty = self._qty_for_value(state, DODGE_SELL_VALUE)
                sell_qty = min(sell_qty, qty)
                self.dodge_left -= 1
                return [{
                    "side": "sell", "symbol": SYMBOL, "qty": sell_qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]
            return []

        # Flat: safety-net re-entry in $100 slices, once the 15-bar return
        # has recovered above +10 bps. (A partial dodge leaves the bot
        # holding the other half, so this only runs if the position ever
        # reaches zero.)
        if self.exited_at is None:
            return []
        if self._above(i, 15, DODGE_RECOVER_BPS):
            self.exited_at = None
            self.entry_left = max(1, min(10, state.cash // SLICE_BUY))
        return []


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
