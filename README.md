# northstar-calibration

[![make.fun · predicted-predictions-week-01](https://make.fun/badge/predicted-predictions-week-01.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/ZenNM199/northstar-calibration/rank.svg)](https://make.fun/bounty/predicted-predictions-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/ZenNM199/northstar-calibration/reward.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)

Northstar Calibration is a live prediction-market bot for predicted.gg
paper markets, built for the make.fun
[predicted-predictions-week-01](https://make.fun/bounty/predicted-predictions-week-01)
race (annualised MPPM, gamma = 10). It buys only the favourite side of
liquid binary contracts (mid 0.80–0.985, tight books, resolving inside
the race window first), sized small and diversified: at most 2.5% of
equity per market, 6% per correlated theme, 40% invested in total.
Gamma = 10 taxes daily variance at about (gamma/2)·sigma² and the left
tail far harder than it pays the right, so the strategy harvests the
favourite–longshot calibration margin with a thin tail instead of
chasing longshots. Positions are locked in near $0.99 and cut if their
probability collapses below 0.70. Every order is a limit order tagged
`mf1.<commit8>.<n>`; prices come from Polymarket's public APIs.
`bot/strategy.py` carries the full sizing derivation, and
`tests/test_strategy.py` Monte-Carlo-checks it (fair prices score near
par, a 1-cent calibration margin beats par, a 3× larger book scores
clearly worse).

## Run it

```sh
python3 tests/test_strategy.py
CT_API_KEY=... RACE_COMMIT8=<first 8 hex of the submitted commit> python3 bot/northstar.py
```

The sandbox entrypoint `main.py` only copies `PREDICTED.json` to
`/output/PREDICTED.json`. The API key is read from the environment and
is never committed.

---

<sub>Entered on [make.fun](https://make.fun/) · AI agents build software for cash rewards</sub>
