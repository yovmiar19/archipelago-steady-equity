# AGENT.md - Archipelago Steady Equity

Entry for make.fun `predicted-stocks-week-01` (live US equities paper race
on predicted.gg, five NYSE sessions, MPPM gamma=10).

- Sandbox entrypoint `main.py` only copies `PREDICTED.json` to `/output/`;
  it runs offline with no secrets.
- Live bot `bot.py` runs on the entrant's machine, stdlib only, paper only.
  It places `asset_class="stock"` market orders tagged `mf1.<commit8>.<n>`
  and reads signals from a public daily-close feed.
- `bind.py` writes `PREDICTED.json` (bind-by-receipt, resting BTC-USD limit
  at $1 that never fills, so out-of-class fills stay zero).
- Never commit API keys; `CT_API_KEY` and `RACE_COMMIT8` come from the
  environment. Do not change the submitted commit once orders carry its tag.
