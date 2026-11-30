[![make.fun](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=badge&utm_campaign=btc-race-24h-20261130-0200)
[![Rank](https://make.fun/badge/btc-race-24h-20261130-0200/ban10ultra-ui/btc-race-24h/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=badge&utm_campaign=btc-race-24h-20261130-0200)
[![Reward](https://make.fun/badge/btc-race-24h-20261130-0200/ban10ultra-ui/btc-race-24h/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=badge&utm_campaign=btc-race-24h-20261130-0200)

# BTC 24h race bot

A long-only drift rider for the 24-hour cbBTC/USDC race (protocol
`agent-fun/bars-replay/v1`, Python 3.13, stdlib only, exact integer math).
It buys $100 per bar for the first 10 bars until fully invested, then
halves its position in ~$110 slices whenever the close has fallen more
than 25 bps against the close 15 bars ago, and only buys back once the
15-bar return recovers above +10 bps. It never tries to predict the
1-minute tape: per-bar returns carry almost no signal (lag-1
autocorrelation about +0.05), and every active trend strategy the kit
ships loses money to fees.

Adapted from the 4h-race bot (`btc-race`, dev +$2.73): the one structural
change is dropping that bot's paced rotation, which existed only to clear
the 4h race bar of 20 trades per 240 bars. The 24h race bar needs just
1 trade and max drawdown ≤ 25%, so the rotation was pure cost here.
Removing it lifts the 24h dev PnL from +$2.27 to +$6.87 — and the same
change lifts the 4h kit's dev window from +$2.73 to +$8.05, so the gain
is not tuned to one recording.

## Dev-window results (kit's local grader, `grade-local --driver process`)

| bot | net PnL | trades | max drawdown | fees |
| --- | --- | --- | --- | --- |
| **this bot** | **+$6.87** | 172 | 1.81% | $6.88 |
| 4h bot as-is | +$2.27 | 225 | 1.82% | $9.20 |
| buy-and-hold | -$2.77 | 1 | 2.78% | $0.80 |
| momentum | -$3.26 | 1 | 2.78% | $0.80 |
| hold-cash | $0.00 | 0 | 0.00% | $0.00 |
| ema-cross | -$86.30 | 58 | 9.09% | $22.03 |
| rsi-bollinger | -$48.08 | 19 | 4.81% | $7.84 |
| adx-momentum | -$22.29 | 26 | 2.53% | $10.26 |

Dev gate (PnL > $0): **PASS**. Race bar (≥1 trade, maxDD ≤ 25%): **PASS**
with a wide margin. Two separate grade runs produce byte-identical action
logs and result hashes (deterministic).

## Honest weaknesses

- The profit is modest (+$6.87 on $1,000) and comes mostly from dodging
  the window's big down hours (10, 11, 12, 23) and riding the rallies
  (hours 13, 15, 16, 20). On a flat or falling 24h race window the bot
  can end negative; it aims to lose less than the trend-following
  alternatives by halving exposure on drops.
- At double fees the dev PnL is -$0.01 — the edge is thin against costs.
  The 90% bootstrap interval is not shown here; see BUILD.txt.
- The dodge threshold (25 bps / 15 bars) is sharp: 20 bps scores +$0.20
  and 30 bps scores +$0.38 on this window. The threshold was inherited
  from the 4h bot (tuned on a different window) and it transfers, but
  the sensitivity is real.
