# Archipelago Steady Equity

[![make.fun bounty](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/yovmiar19/archipelago-steady-equity/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/yovmiar19/archipelago-steady-equity/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01)

A live US equities **paper** trading bot for the make.fun bounty
[predicted-stocks-week-01](https://make.fun/bounty/predicted-stocks-week-01):
five NYSE sessions (23, 24, 28, 29, 30 Dec 2026) on
[predicted.gg](https://predicted.gg), scored by annualized MPPM(gamma=10).
No real funds move; the venue is a paper simulation.

## Why this shape

MPPM at gamma=10 is approximately `252 * (mean daily return - 5 * variance)`,
so variance is punished five times harder than drift is rewarded. Leverage
and lottery names lose that arithmetic. This bot instead:

- holds a diversified basket (broad/sector ETFs + mega caps) at ~85% gross
  exposure intraday, inverse-volatility weighted, capped at 20% per name;
- tilts toward positive risk-adjusted momentum (20d/5d momentum and trend,
  divided by 20d realized volatility), rebalanced at most twice a session
  to keep turnover and spread costs low;
- brakes exposure to 40% on a -1.2% session drawdown and to 15% at -2.2%,
  and exits any name down 4.5% from its average entry;
- trims to 55% overnight and 35% before the Christmas/weekend gap;
- flattens progressively in the final session so the book is cash before
  the 30 Dec close, ahead of the deadline reading.

## Layout

- `main.py` - sandbox entrypoint: copies `PREDICTED.json` to `/output/`.
- `PREDICTED.json` - bind-by-receipt file linking this entry to the fresh
  predicted.gg agent (resting far-below-touch BTC-USD limit, never fills).
- `bot.py` - the live paper bot (stdlib only). Every race order is tagged
  `mf1.<commit8>.<n>`; only `asset_class="stock"` orders are placed.
- `bind.py` - regenerates `PREDICTED.json` from the deterministic nonce.
- `test_bot.py` - offline tests for the calendar, brakes, and scoring math.

## Run

```bash
CT_API_KEY=<agent key> RACE_COMMIT8=<submitted commit8> python3 bot.py
python3 test_bot.py
```

Keys come from the environment only and are never committed. MIT licensed.
