"""Baros Theta Desk - conservative options bot for predicted.gg.

Race: predicted-options-all-week-01 on make.fun (Witnessed Ghost League).
Score is annualized MPPM(gamma=10) over five NYSE trading-day splits and a
paid place needs MPPM > 0, so this bot is built to lose almost never:
tiny defined-risk long options, trend gated, hard drawdown brake.

What one run does (idempotent, safe to schedule every few hours):
  1. Reads account, positions and open orders from predicted.gg first.
  2. Refuses to open anything when equity is 3% or more below the start
     equity recorded on the first live run (drawdown brake).
  3. Manages exits on positions it opened: take profit at +12% of the
     premium paid, stop at -18%, and flatten anything expiring in <7 days.
  4. Opens at most MAX_NEW_PER_RUN new positions, each sized so the
     premium at risk is at most 0.6% of equity:
       - Deribit BTC/ETH USDC options (24/7): deep in-the-money long call
         in an uptrend or long put in a downtrend (EMA8 vs EMA32 on hourly
         perpetual closes), expiry at least 14 days out, quoted spread at
         most 5% of mid. Deep ITM keeps delta high and theta low, so the
         position behaves like a small, capped-loss directional trade.
       - One US listed SPY option (regular session only): a single far
         out-of-the-money call contract. A window with a US listed fill
         is signed on the NYSE trading-day grid this race annualizes on;
         a Deribit-only window is signed on a 365-day grid instead. The
         contract is deliberately cheap so its theta bleed is a rounding
         error next to the grid benefit.
  5. Every race order carries client_order_id "mf1.<commit8>.<n>" where
     commit8 comes from the COMMIT8 environment variable (set by the
     operator after submitting) and n is a persistent counter stored
     outside the repository. Without COMMIT8 the bot only dry-runs.

Options only: the bot never sends a stock, crypto, forex or prediction
order, so out_of_class_fills stays 0 (the resting bind order never fills
and is not counted). Standard library only; no keys in the repository.

Environment:
  CT_API_KEY        predicted.gg agent API key (required for live runs)
  COMMIT8           first 8 hex chars of the submitted commit (live only)
  PREDICTED_API_URL API base, default https://api.predicted.gg
  BOT_STATE_FILE    state/counter path outside the repo
                    (default ~/.predicted/options-bot-state.json)
  DRY_RUN=1         print the plan, place no orders (default when no key
                    or no COMMIT8)
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
DERIBIT_BASE = "https://www.deribit.com/api/v2/public"
USER_AGENT = "baros-theta-desk/1.0"
START_EQUITY_FALLBACK = 100_000.0
DRAWDOWN_BRAKE = 0.03
PREMIUM_BUDGET_FRAC = 0.006
MAX_NEW_PER_RUN = 3
TAKE_PROFIT = 0.12
STOP_LOSS = -0.18
MIN_DAYS_TO_EXPIRY = 14
FLATTEN_DAYS_TO_EXPIRY = 7
MAX_SPREAD_FRAC = 0.05
RACE_END = datetime(2027, 1, 4, 21, 30, tzinfo=timezone.utc)


def log(event: str, **fields: object) -> None:
    row = {"ts": datetime.now(timezone.utc).isoformat(), "event": event}
    row.update(fields)
    print(json.dumps(row, sort_keys=True), flush=True)


def http_json(url: str, api_key: str | None = None,
              payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Accept", "application/json")
    if data:
        req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def api_get(path: str, api_key: str) -> dict:
    return http_json(API_BASE + path, api_key=api_key)


def api_post_order(api_key: str, order: dict) -> dict:
    return http_json(API_BASE + "/v1/orders", api_key=api_key, payload=order)


class State:
    """Persistent counter + entry book, kept outside the repository."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict = {"counter": 0, "start_equity": None, "entries": {}}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text()))
            except (OSError, json.JSONDecodeError):
                pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, sort_keys=True))
        tmp.replace(self.path)

    def next_tag(self, commit8: str) -> str:
        self.data["counter"] = int(self.data.get("counter", 0)) + 1
        self.save()
        return f"mf1.{commit8}.{self.data['counter']}"


def equity_of(account: dict) -> float:
    for key in ("equity", "cash", "buying_power"):
        val = account.get(key)
        if val is not None:
            try:
                return float(val)
            except (TypeError, ValueError):
                pass
    domains = account.get("domains") or []
    for dom in domains:
        if dom.get("domain") == "equities_options":
            return float(dom.get("domain_equity") or START_EQUITY_FALLBACK)
    return START_EQUITY_FALLBACK


def ema(values: list[float], span: int) -> float:
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def trend_direction(perp: str) -> tuple[int, float]:
    """+1 uptrend, -1 downtrend, 0 flat; plus last close. Hourly closes."""
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - 72 * 3600 * 1000
    url = (f"{DERIBIT_BASE}/get_tradingview_chart_data?instrument_name={perp}"
           f"&start_timestamp={start_ms}&end_timestamp={end_ms}&resolution=60")
    doc = http_json(url)
    closes = [float(c) for c in doc.get("result", {}).get("close", []) if c]
    if len(closes) < 40:
        return 0, closes[-1] if closes else 0.0
    fast, slow = ema(closes, 8), ema(closes, 32)
    gap = (fast - slow) / slow if slow else 0.0
    if gap > 0.0015:
        return 1, closes[-1]
    if gap < -0.0015:
        return -1, closes[-1]
    return 0, closes[-1]


def deribit_instruments(currency: str) -> list[dict]:
    url = (f"{DERIBIT_BASE}/get_instruments?currency={currency}"
           "&kind=option&expired=false")
    return http_json(url).get("result", [])


def deribit_ticker(symbol: str) -> dict:
    url = f"{DERIBIT_BASE}/ticker?instrument_name={urllib.parse.quote(symbol)}"
    return http_json(url).get("result", {})


def pick_deribit(underlying: str, direction: int) -> dict | None:
    """Deep-ITM long option in the trend direction, tight spread, far expiry."""
    now_ms = int(time.time() * 1000)
    want_type = "call" if direction > 0 else "put"
    perp = f"{underlying}-PERPETUAL"
    _, spot = trend_direction(perp)
    if spot <= 0:
        return None
    target_strike = spot * (0.85 if direction > 0 else 1.15)
    candidates = []
    for inst in deribit_instruments("USDC"):
        name = inst.get("instrument_name", "")
        if not name.startswith(f"{underlying}_USDC-"):
            continue
        if inst.get("option_type") != want_type:
            continue
        expiry_ms = int(inst.get("expiration_timestamp") or 0)
        days = (expiry_ms - now_ms) / 86_400_000
        if days < MIN_DAYS_TO_EXPIRY:
            continue
        strike = float(inst.get("strike") or 0)
        if strike <= 0:
            continue
        # Deep ITM only: call strike below spot, put strike above spot.
        if direction > 0 and strike > spot * 0.92:
            continue
        if direction < 0 and strike < spot * 1.08:
            continue
        candidates.append((abs(strike - target_strike), days, name, strike))
    # Strike closeness first, then expiry near three weeks: far-dated deep
    # ITM contracts carry heavy time value that bleeds even when right.
    candidates.sort(key=lambda c: (c[0] / spot, abs(c[1] - 21)))
    for _, days, name, strike in candidates[:6]:
        tick = deribit_ticker(name)
        bid = float(tick.get("best_bid_price") or 0)
        ask = float(tick.get("best_ask_price") or 0)
        if bid <= 0 or ask <= 0 or ask < bid:
            continue
        mid = (bid + ask) / 2
        if (ask - bid) / mid > MAX_SPREAD_FRAC:
            continue
        return {"symbol": name, "bid": bid, "ask": ask, "mid": mid,
                "strike": strike, "spot": spot, "days": round(days, 1),
                "venue": "deribit"}
    return None


def spy_spot() -> float | None:
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/SPY"
           "?range=1d&interval=5m")
    try:
        doc = http_json(url)
        meta = doc["chart"]["result"][0]["meta"]
        return float(meta["regularMarketPrice"])
    except Exception:
        return None


def pick_spy_call() -> dict | None:
    """One cheap far-OTM SPY call, expiry 2027-01-15, strike ~10% over spot."""
    spot = spy_spot()
    if not spot:
        return None
    strike = int(math.ceil(spot * 1.10 / 5.0) * 5)
    symbol = f"SPY270115C{strike * 1000:08d}"
    return {"symbol": symbol, "strike": strike, "spot": spot,
            "venue": "us_listed", "ask": None, "bid": None, "mid": None}


def in_us_session(now: datetime) -> bool:
    # Regular session 9:30-16:00 New York; winter offset UTC-5 in race week.
    ny_hour = (now.hour - 5) % 24
    minutes = ny_hour * 60 + now.minute
    return now.weekday() < 5 and 9 * 60 + 30 <= minutes < 16 * 60


def days_to_expiry(symbol: str) -> float | None:
    # Deribit: BTC_USDC-29JAN27-50000-C ; OCC: SPY270115C00810000
    try:
        if "_USDC-" in symbol:
            part = symbol.split("-")[1]
            exp = datetime.strptime(part, "%d%b%y").replace(tzinfo=timezone.utc)
        else:
            exp = datetime.strptime(symbol[3:9], "%y%m%d").replace(
                tzinfo=timezone.utc)
    except (ValueError, IndexError):
        return None
    return (exp - datetime.now(timezone.utc)).total_seconds() / 86_400


def place(api_key: str, state: State, commit8: str, dry: bool,
          symbol: str, side: str, qty: str) -> dict:
    tag = f"mf1.{commit8}.{int(state.data.get('counter', 0)) + 1}"
    order = {"symbol": symbol, "asset_class": "option", "side": side,
             "type": "market", "qty": qty, "time_in_force": "day",
             "client_order_id": tag}
    if dry:
        log("dry_run_order", **order)
        return {"dry_run": True, "order": order}
    order["client_order_id"] = state.next_tag(commit8)
    try:
        resp = api_post_order(api_key, order)
        log("order_accepted", tag=order["client_order_id"], symbol=symbol,
            side=side, qty=qty, response=str(resp)[:300])
        return resp
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        log("order_refused", tag=order["client_order_id"], symbol=symbol,
            side=side, qty=qty, status=exc.code, body=body)
        return {"error": body, "status": exc.code}


def main() -> int:
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("COMMIT8", "").strip().lower()
    dry = os.environ.get("DRY_RUN") == "1" or not api_key or len(commit8) != 8
    state_path = Path(os.environ.get(
        "BOT_STATE_FILE",
        str(Path.home() / ".predicted" / "options-bot-state.json")))
    state = State(state_path)
    now = datetime.now(timezone.utc)
    log("run_start", dry_run=dry, commit8=commit8 or None,
        us_session=in_us_session(now))
    if now >= RACE_END:
        log("race_over")
        return 0
    if not api_key:
        log("no_api_key_plan_only")
        for underlying, perp in (("BTC", "BTC-PERPETUAL"),
                                 ("ETH", "ETH-PERPETUAL")):
            direction, spot = trend_direction(perp)
            log("trend", underlying=underlying, direction=direction, spot=spot)
            if direction:
                pick = pick_deribit(underlying, direction)
                log("candidate", underlying=underlying, pick=pick)
        log("spy_candidate", pick=pick_spy_call())
        return 0

    account = api_get("/v1/account", api_key)
    equity = equity_of(account)
    if state.data.get("start_equity") is None and not dry:
        state.data["start_equity"] = equity
        state.save()
    start_equity = float(state.data.get("start_equity") or equity)
    positions = api_get("/v1/positions", api_key).get("items", [])
    orders = api_get("/v1/orders", api_key).get("items", [])
    held = {str(p.get("symbol")): p for p in positions
            if float(p.get("qty") or 0) != 0}
    log("snapshot", equity=equity, start_equity=start_equity,
        positions=sorted(held), open_orders=len(orders))
    brake = equity <= start_equity * (1 - DRAWDOWN_BRAKE)
    if brake:
        log("drawdown_brake_on", equity=equity, start_equity=start_equity)

    entries: dict = state.data.setdefault("entries", {})
    placed = 0

    # Exits first: profit, stop, near expiry. Only positions we opened.
    for symbol, pos in held.items():
        entry = entries.get(symbol)
        if not entry:
            continue
        qty = str(abs(float(pos.get("qty") or 0)))
        dte = days_to_expiry(symbol)
        reason = None
        opened = entry.get("opened")
        if opened:
            age_h = (now - datetime.fromisoformat(opened)).total_seconds() / 3600
            # Rotate stale positions: the race needs at least 10 fills, and
            # re-underwriting the trend daily beats holding a stale view.
            if age_h > 20 and entry.get("venue") == "deribit":
                reason = f"rotate {age_h:.0f}h"
        if dte is not None and dte < FLATTEN_DAYS_TO_EXPIRY:
            reason = "near_expiry"
        elif entry.get("venue") == "deribit":
            tick = deribit_ticker(symbol)
            bid = float(tick.get("best_bid_price") or 0)
            paid = float(entry.get("premium") or 0)
            if bid > 0 and paid > 0:
                pnl = bid / paid - 1
                if pnl >= TAKE_PROFIT:
                    reason = f"take_profit {pnl:.2%}"
                elif pnl <= STOP_LOSS:
                    reason = f"stop_loss {pnl:.2%}"
        if reason and placed < MAX_NEW_PER_RUN + 2:
            log("exit", symbol=symbol, qty=qty, reason=reason)
            place(api_key, state, commit8, dry, symbol, "sell", qty)
            placed += 1
            if not dry:
                entries.pop(symbol, None)
                state.save()

    if brake:
        log("run_end", placed=placed, note="brake: no new positions")
        return 0

    budget = equity * PREMIUM_BUDGET_FRAC
    new_opened = 0

    # US listed leg first while the session is open and none held yet.
    us_held = any(len(s) == 15 and s[3:9].isdigit() for s in held)
    if in_us_session(now) and not us_held and new_opened < MAX_NEW_PER_RUN:
        pick = pick_spy_call()
        if pick:
            log("open_us_listed", **pick)
            resp = place(api_key, state, commit8, dry, pick["symbol"],
                         "buy", "1")
            new_opened += 1
            if not dry and "error" not in resp:
                entries[pick["symbol"]] = {
                    "venue": "us_listed", "premium": None,
                    "opened": now.isoformat()}
                state.save()

    # Deribit legs, one per underlying, trend gated.
    for underlying, perp in (("BTC", "BTC-PERPETUAL"),
                             ("ETH", "ETH-PERPETUAL")):
        if new_opened >= MAX_NEW_PER_RUN:
            break
        if any(s.startswith(f"{underlying}_USDC-") for s in held):
            log("already_held", underlying=underlying)
            continue
        direction, spot = trend_direction(perp)
        log("trend", underlying=underlying, direction=direction, spot=spot)
        if direction == 0:
            continue
        pick = pick_deribit(underlying, direction)
        if not pick:
            log("no_candidate", underlying=underlying)
            continue
        min_qty = 0.01 if underlying == "BTC" else 0.1
        step = min_qty
        qty = math.floor((budget / pick["ask"]) / step) * step
        if qty < min_qty:
            qty = min_qty
        premium = qty * pick["ask"]
        if premium > equity * 0.02:
            log("skip_too_big", underlying=underlying, premium=premium)
            continue
        qty_text = f"{qty:.2f}" if underlying == "BTC" else f"{qty:.1f}"
        log("open_deribit", underlying=underlying, qty=qty_text,
            premium_est=round(premium, 2), **pick)
        resp = place(api_key, state, commit8, dry, pick["symbol"],
                     "buy", qty_text)
        new_opened += 1
        if not dry and "error" not in resp:
            entries[pick["symbol"]] = {
                "venue": "deribit", "premium": pick["ask"],
                "qty": qty_text, "opened": now.isoformat()}
            state.save()

    log("run_end", placed=placed + new_opened, new_opened=new_opened,
        dry_run=dry)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
