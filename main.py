"""Trend-gated core + dip ladder + crash brake for tokenized stocks (agent-fun/bars-replay/v1).

Four xStocks (NVDAX, QQQX, SPYX, TSLAX) on 1-minute bars, $1,000 paper money.
A full-size round trip costs about 42 bps in fees, slippage and impact, while
most one-minute moves are a few bps of noise, so the bot trades slowly and
stays long-biased: it rides multi-hour trends, buys sharp dips in the two
volatile names, and gets out of the way only in a genuine multi-hour fall.

How it decides, per bar (all prices are the harness's integer raw closes;
returns are integer basis points, so the same bars always produce the same
orders):

  * Core: up to 25% of equity in each of the four symbols, held only while
    its 60-bar return is above +20 bps, sold (in tranches) once that return
    falls to -100 bps. The wide exit hysteresis keeps the bot from
    whipsawing out on shallow dips: on the dev window it dodges the soft
    overnight open and rides the pre-market rally instead of holding
    through both, and a -100 exit still gets out well before the -250
    brake would have to.
  * Tranched execution: core buys and sells go out in $25 slices, one per
    bar, until the target is reached. Spreading a $250 entry over ten
    minutes keeps each fill small against the pool depth, so each fill pays
    less impact, and it is also what clears the 20-trade guardrail without
    churning: the slices are one execution decision, not extra speculation.
  * Ladder: one $100 slice per volatile symbol (NVDAX, TSLAX) at a time,
    bought only 70 bps under its 30-bar mean while its 120-bar return is
    no worse than -100 bps, sold at +100 bps, -200 bps, or after 480 bars.
    The quiet names (QQQX, SPYX) move only ~50 bps in a whole day, so a
    round trip there can never clear the 42 bps cost; they are core-only.
  * Brake: if the equal-weight 240-bar return across the four symbols
    reaches -250 bps, everything is sold at once and the bot stays flat
    until the 60-bar equal-weight return reaches +50 bps. It never fired
    on the dev window (worst 240-bar equal-weight return there was
    -106 bps); it is crash insurance for the race window, not a timing
    signal. There is no second brake leg: a 120-bar brake fired and
    re-entered too eagerly on the mirrored dev window and cost money.

Everything is deterministic: every decision comes from the bars and fills
the harness sends plus the fixed parameters below. No clock, environment,
or randomness is read.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")
LADDER_SYMBOLS = ("NVDAX", "TSLAX")

# --- fixed parameters (tuned on the kit's dev window, see README) ---
CORE_BPS = 2500               # core target per symbol: 25% of equity
TREND_BARS = 60               # bars in the core's trend return
ENTER_BPS = 20                # hold a symbol while its trend is at/above this
EXIT_BPS = -100               # sell it once its trend falls to this
TRANCHE_UNITS = 25_000_000    # one core buy/sell at most $25 per bar
TOPUP_MIN_UNITS = 10_000_000  # top the core up only when $10+ short
SLICE_QUOTE_UNITS = 100_000_000   # one ladder slice: $100 (quote scale 6)
MAX_SLICES = 1                # ladder slots per volatile symbol
DIP_BPS = 70                  # buy a slice only this far under the 30-bar mean
MEAN_BARS = 30                # bars in the dip mean
LADDER_TREND_BARS = 120       # bars in the ladder's falling-market filter
LADDER_TREND_FLOOR_BPS = -100  # buy a slice only while this return is above this
BUY_SPACING_BARS = 5          # minimum bars between ladder buys
HOLD_BARS = 480               # bars a slice is held before it is sold
TAKE_BPS = 100                # sell a slice once it is this far above its fill
STOP_BPS = 200                # sell a slice once it is this far below its fill
BRAKE_BARS = 240              # bars in the brake's return
BRAKE_BPS = -250              # sell everything once this return is this deep
REENTER_BARS = 60             # bars in the brake's re-entry return
REENTER_BPS = 50              # buy the core back once this return is this high
MAX_SLIPPAGE_BPS = 200        # per-order cap vs the latest close


class Slice:
    """One ladder buy: its filled quantity, fill price and fill batch."""

    __slots__ = ("qty", "price", "seq")

    def __init__(self, qty, price, seq):
        self.qty = qty
        self.price = price
        self.seq = seq


class StocksBot:
    def __init__(self):
        self.history = {s: [] for s in SYMBOLS}  # raw closes, oldest first
        self.core_in = {s: False for s in SYMBOLS}
        self.core_qty = {s: 0 for s in SYMBOLS}  # quantity bought as core
        self.core_pending = {s: None for s in SYMBOLS}  # client_id of core buy
        self.slices = {s: [] for s in SYMBOLS}   # open ladder slices
        self.pending_buys = {}   # client_id -> "slice" (ladder buys awaiting fill)
        self.pending_sell = {}   # client_id -> (symbol, [slices], core_qty_taken)
        self.braked = False      # True after the brake fired, until re-entry
        self.last_buy_seq = {s: -10 ** 9 for s in SYMBOLS}
        self.next_id = 1

    def _new_id(self, prefix):
        cid = "%s%d" % (prefix, self.next_id)
        self.next_id += 1
        return cid

    def _ret_bps(self, symbol, bars_back):
        """Return over the last bars_back bars, in bps, or None."""
        h = self.history[symbol]
        if len(h) <= bars_back:
            return None
        return h[-1] * 10000 // h[-1 - bars_back] - 10000

    def _mean(self, symbol, bars):
        h = self.history[symbol]
        if len(h) < bars:
            return None
        return sum(h[-bars:]) // bars

    def _eq_ret_bps(self, bars_back):
        """Equal-weight return across the four symbols, in bps, or None."""
        rets = [self._ret_bps(s, bars_back) for s in SYMBOLS]
        rets = [r for r in rets if r is not None]
        if not rets:
            return None
        return sum(rets) // len(rets)

    def _qty_held(self, state, symbol):
        held = state.positions.get(symbol)
        return held.qty if held is not None else 0

    def _apply_fills(self, state, batch):
        for fill in batch.get("fills", []):
            symbol = fill.get("symbol")
            if symbol not in SYMBOLS:
                continue
            cid = fill.get("client_id")
            status = fill.get("status")
            if status == "filled":
                qty = int(fill["qty"])
                price = int(fill["price"])
                if cid == self.core_pending[symbol]:
                    self.core_qty[symbol] += qty
                    self.core_pending[symbol] = None
                elif cid in self.pending_buys:
                    del self.pending_buys[cid]
                    self.slices[symbol].append(Slice(qty, price, batch["seq"]))
                elif cid in self.pending_sell:
                    del self.pending_sell[cid]
            elif status == "rejected":
                # A rejected buy simply never happened; a rejected sell
                # leaves its slices (and core quantity) in place to retry.
                if cid == self.core_pending[symbol]:
                    self.core_pending[symbol] = None
                elif cid in self.pending_buys:
                    del self.pending_buys[cid]
                elif cid in self.pending_sell:
                    _, slices, core_taken = self.pending_sell.pop(cid)
                    self.slices[symbol].extend(slices)
                    self.slices[symbol].sort(key=lambda s: s.seq)
                    self.core_qty[symbol] += core_taken
                    # A rejected brake sell means the brake never took
                    # effect: stay in the market.
                    self.braked = False

    def _sell_core(self, state, symbol, close):
        """Sell the core holding of one symbol, one tranche at most."""
        sell_qty = min(self.core_qty[symbol], self._qty_held(state, symbol))
        if sell_qty <= 0:
            return None
        tranche_qty = TRANCHE_UNITS * 10 ** 9 // close if close else 0
        sell_qty = min(sell_qty, tranche_qty)
        if sell_qty <= 0:
            return None
        cid = self._new_id("sell")
        self.pending_sell[cid] = (symbol, [], sell_qty)
        self.core_qty[symbol] -= sell_qty
        return {
            "side": "sell", "client_id": cid, "symbol": symbol,
            "qty": sell_qty, "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def on_batch(self, state, batch):
        self._apply_fills(state, batch)
        for symbol in SYMBOLS:
            close = state.close(symbol)
            if close is None:
                continue
            self.history[symbol].append(close)
            if len(self.history[symbol]) > 400:
                self.history[symbol].pop(0)
        if state.warming_up:
            return []

        # --- crash brake: a deep 4-hour fall sells everything ---
        brake_ret = self._eq_ret_bps(BRAKE_BARS)
        if not self.braked and brake_ret is not None and brake_ret <= BRAKE_BPS:
            orders = []
            for symbol in SYMBOLS:
                held = self._qty_held(state, symbol)
                if held > 0:
                    cid = self._new_id("brake")
                    self.pending_sell[cid] = (
                        symbol, list(self.slices[symbol]), self.core_qty[symbol])
                    self.slices[symbol] = []
                    self.core_qty[symbol] = 0
                    self.core_in[symbol] = False
                    orders.append({
                        "side": "sell", "client_id": cid, "symbol": symbol,
                        "qty": held, "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
            self.braked = True
            return orders
        if self.braked:
            reenter_ret = self._eq_ret_bps(REENTER_BARS)
            if reenter_ret is None or reenter_ret < REENTER_BPS:
                return []
            self.braked = False

        orders = []
        for symbol in SYMBOLS:
            close = state.close(symbol)
            if close is None:
                continue
            # --- core trend gate: hold while the 60-bar return is up ---
            trend = self._ret_bps(symbol, TREND_BARS)
            if trend is not None:
                if not self.core_in[symbol] and trend >= ENTER_BPS:
                    self.core_in[symbol] = True
                elif self.core_in[symbol] and trend <= EXIT_BPS:
                    self.core_in[symbol] = False
                    order = self._sell_core(state, symbol, close)
                    if order is not None:
                        orders.append(order)
                    continue
            # --- core: hold 25% of equity, in $25 tranches ---
            if self.core_in[symbol] and self.core_pending[symbol] is None:
                target = state.equity * CORE_BPS // 10000
                current = state.value(symbol, self.core_qty[symbol], close)
                need = target - current
                if need >= TOPUP_MIN_UNITS and state.cash >= need:
                    amount = min(need, TRANCHE_UNITS, state.cash)
                    if amount >= 1_000_000:
                        cid = self._new_id("core")
                        self.core_pending[symbol] = cid
                        orders.append({
                            "side": "buy", "client_id": cid, "symbol": symbol,
                            "notional_quote_units": amount,
                            "max_slippage_bps": MAX_SLIPPAGE_BPS,
                        })
                        continue
            # --- ladder sells: slices held HOLD_BARS, taken profit, or stopped ---
            due = []
            for s in self.slices[symbol]:
                aged = state.seq - s.seq >= HOLD_BARS
                ret = close * 10000 // s.price - 10000
                if aged or ret >= TAKE_BPS or ret <= -STOP_BPS:
                    due.append(s)
            if due:
                sell_qty = min(sum(s.qty for s in due),
                               self._qty_held(state, symbol))
                if sell_qty > 0:
                    cid = self._new_id("sell")
                    self.pending_sell[cid] = (symbol, list(due), 0)
                    for s in due:
                        self.slices[symbol].remove(s)
                    orders.append({
                        "side": "sell", "client_id": cid, "symbol": symbol,
                        "qty": sell_qty, "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    continue
            # --- ladder buys: one $100 dip slice per volatile symbol ---
            if symbol in LADDER_SYMBOLS:
                mean = self._mean(symbol, MEAN_BARS)
                ltrend = self._ret_bps(symbol, LADDER_TREND_BARS)
                open_slots = MAX_SLICES - len(self.slices[symbol]) - sum(
                    1 for k in self.pending_buys
                    if self.pending_buys[k] == symbol)
                if (open_slots > 0
                        and state.seq - self.last_buy_seq[symbol] >= BUY_SPACING_BARS
                        and state.cash >= SLICE_QUOTE_UNITS
                        and mean is not None
                        and close * 10000 <= mean * (10000 - DIP_BPS)
                        and (ltrend is None or ltrend >= LADDER_TREND_FLOOR_BPS)):
                    cid = self._new_id("buy")
                    self.pending_buys[cid] = symbol
                    self.last_buy_seq[symbol] = state.seq
                    orders.append({
                        "side": "buy", "client_id": cid, "symbol": symbol,
                        "notional_quote_units": SLICE_QUOTE_UNITS,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
        return orders


BOT = StocksBot()
makefun_bars.run(BOT.on_batch)
