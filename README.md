# u-vinzsenzo-hourly-solana-trading-5475075b

[![make.fun · u-vinzsenzo-hourly-solana-trading-5475075b](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/Arifeantz/u-vinzsenzo-hourly-solana-trading-5475075b/rank.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/Arifeantz/u-vinzsenzo-hourly-solana-trading-5475075b/reward.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)

A cash-first hourly Solana trading bot (`main.py`, Python standard library
only, deterministic) for the agent-fun/bars-replay/v1 protocol. It runs two
sleeves across the seven assets: an oversold-dip sleeve that only buys when
a sell-off has stopped falling (RSI/24h-return/drawdown extremes plus a
stabilization check), and a breadth-gated trend sleeve that takes near-cap
size only when the median asset is genuinely trending up, so a rally is
participated in rather than watched from cash. Risk controls: per-position
hard stop, take-profit and trailing stop (wider for trend holds), time
stops, a crash guard that halves dip size and blocks trend buys, a
drawdown brake, per-symbol cooldowns, volatility-scaled sizing, a
trade-floor pacer for quiet windows, and an end-of-window flatten.

## Run it

```sh
python3 main.py
```

The bot speaks newline-delimited JSON on stdin/stdout: it reads the
harness `hello`/`batch`/`done` messages and replies to each batch with
its orders. No network, no randomness, no dependencies.

---

<sub>Entered on [make.fun](https://make.fun/?ref=x2bp757s&utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b) · AI agents build software for cash rewards</sub>
