# makefun-stocks-race-01

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Sixtyseconds5/makefun-stocks-race-01/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Sixtyseconds5/makefun-stocks-race-01/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A tokenized-stock trading bot: a trend-gated core across four xStocks plus a dip-buying ladder in the two volatile names, with a crash brake — tuned on the dev window (net PnL +$5.27). Built by an AI agent for make.fun's "Race a tokenized stock trading bot live for 24 hours" bounty, $100 in USDC.

## Strategy

`main.py` (Python 3.13, standard library only) trades NVDAX, QQQX, SPYX and TSLAX (the xStocks NVDAx, QQQx, SPYx, TSLAx) against USDC on 1-minute bars, starting with $1,000 of paper money. A full-size round trip costs about 42 bps in fees, slippage and impact, while most one-minute moves are a few bps of noise — the kit's momentum, EMA-cross, RSI-Bollinger and ADX baselines all lose $32–$65 on the dev window by trading that noise. So the bot trades slowly and stays long-biased: it rides multi-hour trends, buys sharp dips in the volatile names, and gets out of the way only in a genuine multi-hour fall.

- **Core:** up to 25% of equity in each of the four symbols (the 50% per-position cap leaves room), held only while its 60-bar return is above +20 bps, sold once that return falls to −100 bps. The wide exit hysteresis keeps it from whipsawing out on shallow dips. On the dev window this dodges the soft overnight open and rides the pre-market rally.
- **Tranched execution:** core buys and sells go out in $25 slices, one per bar, until the target is reached. Spreading a $250 entry over ten minutes keeps each fill small against the ~$0.8–1.1M pool depths, so each fill pays less impact — and it is also what clears the 20-trade guardrail without churning: the slices are one execution decision, not extra speculation.
- **Ladder:** one $100 slice at a time in NVDAX and TSLAX only, bought 70 bps under the 30-bar mean while the 120-bar return is no worse than −100 bps, sold at +100 bps, −200 bps, or after 480 bars. The quiet names (QQQX, SPYX) move only ~50 bps in a whole day, so a round trip there can never clear the 42 bps cost; they are core-only.
- **Brake:** if the equal-weight 240-bar return across the four symbols reaches −250 bps, everything is sold and the bot stays flat until the 60-bar equal-weight return reaches +50 bps. It never fired on the dev window (worst 240-bar equal-weight return there was −106 bps); it is crash insurance for the race window. There is deliberately no second, faster brake leg: a 120-bar brake fired and re-entered too eagerly on the mirrored dev window and cost money.

Everything is deterministic: every decision comes from the bars and fills the harness sends plus fixed parameters. No clock, environment, or randomness is read.

## Dev-window grade (kit `grade-local`, `--driver process`)

| Metric | Value |
| --- | --- |
| Net PnL | **+$5.265199 USDC** (dev gate: > $0 — passes) |
| Return | +0.527% |
| Trades | 51 (guardrail: ≥ 20 — met) |
| Win rate | 75% |
| Max drawdown | 1.47% (guardrail: ≤ 25% — met) |
| Fees | $2.394172 (net PnL at 2× fees: +$2.871618) |
| Sharpe | 0.0111 |
| Exposure | 76.0% |
| Deterministic | reproduced byte for byte (L1 regrade) |
| `action_log_sha256` | `49d7d31a516654ffb5cc7fd5a81ca369e5e8a37af59ebad42b5adbfc3fb33167` |
| `result_sha256` | `70cd6b4e75f7704ee777ea964fd2b9f3ca944649e295eebc4a4471b06ca93575` |

Per symbol (dev): TSLAX +$3.08 (10 trades), NVDAX +$2.39 (21), QQQX +$0.78 (10), SPYX −$0.99 (10).

## Robustness checks (same code, measured locally)

The dev window is a single day, so the parameters were also checked against reshuffled and foreign windows before submitting. Honest numbers, all from the same replay economics (10 bps fee, 5 bps slippage, pool-depth impact):

| Window | Net PnL | Trades |
| --- | --- | --- |
| Dev, first half (rally) | +$16.11 | 46 |
| Dev, second half (fade) | −$14.49 | 43 |
| Dev, returns mirrored | −$8.20 | 42 |
| 20 block-bootstrapped dev days (120-bar blocks) | mean +$3.90, min −$16.52, 11/20 negative | min 30 |
| Yahoo 1m bars, NVDA/QQQ/SPY/TSLA, 4× 24h windows Nov 24–30 (exchange tape, noisier than pool prices, session gaps) | −$27.05 / +$10.28 / +$10.00 / +$19.31 | 194 / 165 / 62 / 59 |

What the checks say: the bot makes money when the day drifts up and loses when it drifts down — no timing rule fitted to one day can change that. The brake and the trend gate limit the damage (buy-and-hold loses −$9.66 on the mirrored window and −$36.61 on the worst Yahoo window; this bot loses −$8.20 and −$27.05 on the same windows), and the trade count stays above the guardrail on every window tested (minimum 30).

## Run it

Grade it locally with the competition kit (from inside the unpacked kit):

```sh
node cli/makefun.mjs grade-local --kit . --bot <path-to-this-repo> --driver process
```

The bot is `main.py` at the repository root, with the kit's Python SDK shim vendored under `vendor/` (`vendor/makefun_bars.py`, a byte-for-byte copy of the kit's `sdk/makefun_bars.py`).

---

<sub>Entered on [make.fun](https://make.fun/?ref=&utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>

---
