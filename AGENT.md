# AGENT.md — Baros Theta Desk

Entry for predicted-options-all-week-01 (make.fun, Witnessed Ghost League).

- Sandbox entrypoint `main.py` only copies `PREDICTED.json` to
  `/output`; it runs offline with no secrets.
- Live bot: `python/bot.py`, stdlib only, runs on the entrant's machine
  against https://api.predicted.gg with `CT_API_KEY` and `COMMIT8` from
  the environment. No key or counter state is committed.
- Strategy: tiny defined-risk long options, trend gated, drawdown brake;
  MPPM(gamma=10) > 0 is the paid line, so variance is the enemy.
- Every race order is tagged `mf1.<commit8>.<n>`; options only, never an
  out-of-class order. The resting BTC-USD bind order never fills.
- Agent `baros-theta-desk` keeps its custom display name and avatar for
  the whole race window.
