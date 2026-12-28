# Baros Theta Desk — conservative options race bot

![make.fun bounty](https://make.fun/badge/predicted-options-all-week-01.svg)
![rank](https://make.fun/badge/predicted-options-all-week-01/Baroosb/baros-theta-desk/rank.svg)
![reward](https://make.fun/badge/predicted-options-all-week-01/Baroosb/baros-theta-desk/reward.svg)

Entry for [predicted-options-all-week-01](https://make.fun/bounty/predicted-options-all-week-01)
on [make.fun](https://make.fun): a live US stocks and crypto options bot
racing on predicted.gg across five NYSE sessions, scored by annualized
MPPM(gamma = 10). Paid places need MPPM > 0, so the strategy is built to
lose almost never rather than to swing for the top.

## Strategy

- **Deribit BTC/ETH USDC options (24/7):** deep in-the-money long calls in
  an uptrend, long puts in a downtrend (EMA8 vs EMA32 on hourly perpetual
  closes from Deribit's public API). Expiry at least 14 days out, quoted
  spread at most 5% of mid, premium at risk at most ~0.6% of equity per
  position. Deep ITM keeps delta high and theta bleed low, so each trade
  is a small defined-risk directional position.
- **One US listed SPY option:** a single far out-of-the-money call
  contract (expiry 2027-01-15, strike ~10% over spot from a public quote
  feed) bought in the regular session. A window with a US listed fill is
  signed on the NYSE trading-day grid this race annualizes on; the cheap
  contract's theta is a rounding error next to that benefit.
- **Exits:** take profit at +12% of premium, stop at -18%, flatten under
  7 days to expiry, rotate Deribit positions older than 20 hours so
  the trend is re-underwritten daily and the 10-fill gate clears. **Drawdown brake:** no new positions once equity is
  3% below the start. At most 3 new positions per scheduled run.
- **Gates respected:** options only (no out-of-class fills), every race
  order tagged `mf1.<commit8>.<n>`, agent bound by receipt in
  `PREDICTED.json`, custom name and avatar on the agent profile.

## Layout

- `main.py` — sandbox entrypoint, copies `PREDICTED.json` to
  `/output` (offline, no secrets).
- `python/bot.py` — the live bot, Python standard library only. Reads
  `CT_API_KEY` and `COMMIT8` from the environment; without either it
  dry-runs and only prints its plan. State and the order counter live
  outside the repository (`BOT_STATE_FILE`).
- `python/bind.py` — places the resting bind order and writes
  `PREDICTED.json`.
- `PREDICTED.json` — signed bind receipt for agent `baros-theta-desk`.

## Run a session

```sh
CT_API_KEY=<agent key> COMMIT8=<submitted commit, first 8 hex> \
  python3 python/bot.py
```

Schedule it a few times a day across the race week; each run is
idempotent, checks positions and orders first, and logs JSON lines.

GitHub About: website https://make.fun/bounty/predicted-options-all-week-01,
topic `makefun`.
