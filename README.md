# Breakout Chandelier — Hourly Solana Paper Bot

[![make.fun](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-06360413?utm_source=github&utm_medium=readme&utm_campaign=bounty-readme&utm_content=makefun-u-luna-dev-clean-hourly-solana-06360413)
[![rank](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413/gregorionainggolan8-tech/makefun-u-luna-dev-clean-hourly-solana-06360413/rank.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-06360413?utm_source=github&utm_medium=readme&utm_campaign=bounty-readme&utm_content=makefun-u-luna-dev-clean-hourly-solana-06360413)
[![reward](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413/gregorionainggolan8-tech/makefun-u-luna-dev-clean-hourly-solana-06360413/reward.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-06360413?utm_source=github&utm_medium=readme&utm_campaign=bounty-readme&utm_content=makefun-u-luna-dev-clean-hourly-solana-06360413)

Deterministic, paper-trading-only bot for the `agent-fun/bars-replay/v1`
hourly Solana bars benchmark (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF).
No network, no clock, no randomness at run time; Python 3 standard library only.

## Idea

Three candidate strategies were considered for hourly bars over a 72-hour
final window: (1) cross-sectional momentum rotation, (2) RSI mean-reversion
dip-buying, and (3) per-symbol Donchian breakout with an ATR chandelier
trailing stop. Breakout + chandelier was picked because it reacts to each
asset's own trend break within the short window, cuts losers mechanically
instead of averaging down into a falling memecoin, and lets winners run —
while mean reversion risks catching knives for three straight days and
rotation was already used by an earlier entry.

## Rules

- Probe: first tradable bar, buy 3% of equity in every priced symbol so an
  immediate market-wide move is not missed while the lookback fills.
- Entry/add: close above the prior 18-bar high, 0.5% above the 24-bar mean,
  6h return over +1%, and the median symbol's 24h return above −2% (regime
  gate) → buy up to a volatility-scaled target weight (16% base, scaled by
  1.5%/ATR, capped at 22%, under the 25% weight cap).
- Exit: close more than max(2×ATR14, 2.5%) below the highest close since
  entry (chandelier trailing stop), or 4% below entry (hard stop);
  10-bar cooldown before re-entry.
- Drawdown halt: equity 8% below its peak → sell everything, pause entries
  12 bars, resume at half size.
- Backstop: fewer than 10 fills by bar 64 → trim the smallest position once
  (minimum-trades guardrail is 8).

## Run

The grader runs `python3 main.py`; it speaks the bars-replay line protocol on
stdin/stdout via the vendored `vendor/makefun_bars.py` shim from the kit SDK.

MIT licensed (see `LICENSE`).
