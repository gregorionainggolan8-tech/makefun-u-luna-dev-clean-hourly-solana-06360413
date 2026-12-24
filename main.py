"""Donchian breakout + ATR chandelier trailing stop, per-symbol, paper only.

Deterministic hourly Solana bars bot for agent-fun/bars-replay/v1.
No network, no clock, no randomness; Python standard library only.

Design (distinct from cross-sectional momentum rotation):
- Probe: on the first tradable bar, buy a small equal slice (3%) of every
  priced symbol so an immediate market-wide move is not missed while the
  breakout lookback fills.
- Entry / add: a symbol breaking above its prior 18-bar high, 0.5% above its
  24-bar mean, with a 6h return over +1%, and only while the median symbol's
  24h return is above -2% (regime gate), is bought up to a volatility-scaled
  target weight (calmer symbols get more, capped under the 25% weight cap).
- Exit: chandelier trailing stop -- sell when the close falls more than
  max(2 x ATR14, 2.5%) below the highest close since entry, or 4% below the
  entry reference (hard stop). Ten-bar cooldown before re-entry.
- Drawdown halt: if equity falls 8% below its peak, sell everything and
  pause new entries for 12 bars, then resume at half size.
- Guardrail backstop: if fewer than 10 fills have happened by bar 64, trim
  the smallest position once so the minimum-trades rule is met.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

PROBE_BPS = 300            # 3% of equity per symbol at the open (dev lesson:
                           # a 7% probe in a falling market cost more than
                           # the breakouts earned back)
BREAKOUT_BARS = 18
TREND_BARS = 24
MOM_BARS = 6
ATR_BARS = 14
TRAIL_ATR_MULT = 2.0
TRAIL_MIN = 0.025          # trailing stop at least 2.5% below peak close
HARD_STOP = 0.04           # 4% below entry reference
BASE_TARGET_BPS = 1600     # 16% target weight before volatility scaling
MAX_TARGET_BPS = 2200
COOLDOWN_BARS = 10
DD_HALT = 0.08
HALT_BARS = 12
MAX_SLIPPAGE_BPS = 500

hist = {}          # symbol -> list of (high, low, close) as floats (ratios only)
entry_ref = {}     # symbol -> close when the current position was opened/topped
peak_close = {}    # symbol -> highest close since entry
cooldown_until = {}  # symbol -> first seq it may re-enter
pending_sell = set()
probed = False
peak_equity = 0
halt_until = -1
half_size = False
fills_seen = 0
trimmed = False


def atr_pct(rows):
    """Mean true range over the last ATR_BARS bars, as a fraction of close."""
    if len(rows) < 3:
        return 0.015
    trs = []
    for i in range(max(1, len(rows) - ATR_BARS), len(rows)):
        h, l, _ = rows[i]
        pc = rows[i - 1][2]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    close = rows[-1][2]
    if not trs or close <= 0:
        return 0.015
    return (sum(trs) / len(trs)) / close


def on_batch(state, batch):
    global probed, peak_equity, halt_until, half_size, fills_seen, trimmed

    for fill in batch.get("fills", []):
        if fill.get("status") == "filled":
            fills_seen += 1
        pending_sell.discard(fill.get("symbol"))

    for bar in batch.get("bars", []):
        rows = hist.setdefault(bar["symbol"], [])
        rows.append((float(bar["h"]), float(bar["l"]), float(bar["c"])))
        if len(rows) > 96:
            del rows[:-96]

    if state.warming_up:
        return []

    equity = state.equity
    if equity > peak_equity:
        peak_equity = equity
    orders = []
    seq = state.seq
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    max_orders = state.hello["caps"]["max_orders_per_bar"]

    held = {s: h for s, h in state.positions.items() if h.qty > 0}
    for sym in list(entry_ref):
        if sym not in held and sym not in pending_sell:
            entry_ref.pop(sym, None)
            peak_close.pop(sym, None)
    for sym in held:
        rows = hist.get(sym) or []
        if rows:
            peak_close[sym] = max(peak_close.get(sym, rows[-1][2]), rows[-1][2])
            entry_ref.setdefault(sym, rows[-1][2])

    # Drawdown halt: flatten and pause.
    if peak_equity > 0 and equity < peak_equity * (1.0 - DD_HALT) and seq > halt_until:
        halt_until = seq + HALT_BARS
        half_size = True
        peak_equity = equity  # re-arm from here so we do not halt forever
        for sym in sorted(held):
            if sym not in pending_sell and len(orders) < max_orders:
                orders.append({"side": "sell", "symbol": sym, "qty": held[sym].qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                pending_sell.add(sym)
                cooldown_until[sym] = seq + COOLDOWN_BARS
        return orders
    halted = seq <= halt_until

    # Probe buys on the first tradable bar.
    if not probed:
        priced = sorted(s for s in state.symbols if state.close(s) is not None)
        if not priced:
            return []
        probed = True
        cash = state.cash
        for sym in priced:
            amount = min(equity * PROBE_BPS // 10000, cash // max(1, len(priced)),
                         state.weight_room(sym))
            if amount >= min_notional and len(orders) < max_orders:
                orders.append({"side": "buy", "symbol": sym,
                               "notional_quote_units": amount,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                rows = hist.get(sym) or []
                if rows:
                    entry_ref[sym] = rows[-1][2]
                    peak_close[sym] = rows[-1][2]
                cash -= amount
        return orders

    # Exits: trailing / hard stop.
    for sym in sorted(held):
        if sym in pending_sell or len(orders) >= max_orders:
            continue
        rows = hist.get(sym) or []
        if len(rows) < 3:
            continue
        close = rows[-1][2]
        peak = peak_close.get(sym, close)
        trail = max(TRAIL_ATR_MULT * atr_pct(rows), TRAIL_MIN)
        ref = entry_ref.get(sym, close)
        if close < peak * (1.0 - trail) or close < ref * (1.0 - HARD_STOP):
            orders.append({"side": "sell", "symbol": sym, "qty": held[sym].qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            pending_sell.add(sym)
            cooldown_until[sym] = seq + COOLDOWN_BARS

    if halted or orders:
        # Let exits land before spending the proceeds / re-entering.
        if halted:
            return orders
        if any(o["side"] == "sell" for o in orders):
            return orders

    # Minimum-trades backstop near the end of a 72-bar final window.
    if seq >= 64 and fills_seen < 10 and held and not trimmed:
        trimmed = True
        sym = min(sorted(held), key=lambda s: state.value(s, held[s].qty))
        if sym not in pending_sell:
            orders.append({"side": "sell", "symbol": sym, "qty": held[sym].qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            pending_sell.add(sym)
            cooldown_until[sym] = seq + 1
        return orders

    # Breakout entries / top-ups, strongest breakout first. Regime gate:
    # no fresh breakouts while the median symbol is in a 24h downtrend
    # (dev-window lesson: chasing bounces in a falling market bled fees).
    rets24 = []
    for sym in sorted(state.symbols):
        rows = hist.get(sym) or []
        if len(rows) > TREND_BARS:
            rets24.append(rows[-1][2] / rows[-TREND_BARS - 1][2] - 1.0)
    rets24.sort()
    median24 = rets24[len(rets24) // 2] if rets24 else 0.0
    regime_ok = median24 > -0.02
    candidates = []
    for sym in sorted(state.symbols):
        rows = hist.get(sym) or []
        if len(rows) < BREAKOUT_BARS + 1 or state.close(sym) is None:
            continue
        if seq < cooldown_until.get(sym, -1) or sym in pending_sell:
            continue
        close = rows[-1][2]
        prior_high = max(r[0] for r in rows[-BREAKOUT_BARS - 1:-1])
        trend = rows[-TREND_BARS:]
        sma = sum(r[2] for r in trend) / len(trend)
        mom = close / rows[-MOM_BARS - 1][2] - 1.0 if len(rows) > MOM_BARS else 0.0
        if close > prior_high and close > sma * 1.005 and mom > 0.01 and regime_ok:
            candidates.append((close / prior_high - 1.0, sym))
    candidates.sort(reverse=True)

    cash = state.cash
    for _, sym in candidates:
        if len(orders) >= max_orders or cash < min_notional:
            break
        rows = hist[sym]
        scale = 0.015 / max(atr_pct(rows), 0.004)
        scale = min(1.25, max(0.5, scale))
        target_bps = int(BASE_TARGET_BPS * scale)
        if half_size:
            target_bps //= 2
        target_bps = min(target_bps, MAX_TARGET_BPS)
        target = equity * target_bps // 10000
        current = state.value(sym, held[sym].qty) if sym in held else 0
        amount = min(target - current, cash * 98 // 100, state.weight_room(sym))
        if amount >= max(min_notional, equity // 200):  # skip dust top-ups (<0.5%)
            orders.append({"side": "buy", "symbol": sym,
                           "notional_quote_units": amount,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            if sym not in held:
                entry_ref[sym] = rows[-1][2]
                peak_close[sym] = rows[-1][2]
            cash -= amount
    return orders


makefun_bars.run(on_batch)
