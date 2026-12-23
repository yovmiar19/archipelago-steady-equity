"""Archipelago Steady Equity - live paper bot for predicted-stocks-week-01.

Runs on the entrant's own machine against https://api.predicted.gg (paper only,
no real funds) across the five NYSE sessions of the race window:
2026-12-23, 2026-12-24 (early close), 2026-12-28, 2026-12-29, 2026-12-30.

Scoring is annualized MPPM(gamma=10) over the five daily splits, which is
approximately 252 * (mean daily return - 5 * variance of daily returns).
That objective punishes variance five times harder than it rewards drift, so
this bot does NOT chase leverage. It holds a diversified, inverse-volatility
weighted basket of liquid US ETFs and mega caps at a controlled gross
exposure, tilts toward names with positive risk-adjusted momentum, brakes
exposure hard when a session drawdown appears, trims before long overnight
gaps, and flattens completely into the final close so no after-hours drift
can hurt the deadline reading.

Every race order is tagged client_order_id "mf1.<commit8>.<n>" with a
monotonic counter persisted across restarts. Only asset_class="stock"
orders are ever placed by this file.

Environment (never commit keys):
  CT_API_KEY        predicted.gg agent key (required)
  RACE_COMMIT8      first 8 hex chars of the submitted commit (required)
  PREDICTED_API_URL default https://api.predicted.gg
  BOT_STATE         state file path (default ./bot-state.json beside cwd)
  BOT_ONCE          "1" runs a single tick (for smoke tests)
  BOT_DRY_RUN       "1" prints intended orders instead of placing them
"""

from __future__ import annotations

import json
import math
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
STATE_PATH = os.environ.get("BOT_STATE", "bot-state.json")

# Liquid, diversified universe: broad ETFs first (low idiosyncratic risk),
# then mega caps. The allocator picks a subset each session.
UNIVERSE = [
    "SPY", "QQQ", "IWM", "DIA",
    "XLK", "XLF", "XLV", "XLE", "XLP", "XLU", "XLI", "XLY",
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "BRK-B", "JPM",
]

# NYSE sessions inside the race window, UTC (open, close). Dec 24 closes
# early at 13:00 New York time = 18:00 UTC; the rest close 21:00 UTC.
SESSIONS = [
    (datetime(2026, 12, 23, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)),
    (datetime(2026, 12, 24, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc)),
    (datetime(2026, 12, 28, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 28, 21, 0, tzinfo=timezone.utc)),
    (datetime(2026, 12, 29, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 29, 21, 0, tzinfo=timezone.utc)),
    (datetime(2026, 12, 30, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 30, 21, 0, tzinfo=timezone.utc)),
]
RACE_END = datetime(2026, 12, 30, 22, 13, tzinfo=timezone.utc)

# Risk budget. Gross exposure is a fraction of equity; gamma=10 makes the
# variance-optimal exposure for a SPY-like basket roughly 0.6-0.9, and the
# tournament upside argues for the top of that range while brakes guard the
# downside. Overnight exposure is lower: gaps add variance with no control.
EXPOSURE_INTRADAY = 0.85
EXPOSURE_OVERNIGHT = 0.55
EXPOSURE_LONG_GAP = 0.35      # before the Dec 24 -> Dec 28 holiday gap
MAX_NAME_FRAC = 0.20          # per-symbol cap, fraction of equity
MIN_NAME_FRAC = 0.03
TOP_K = 9                     # names held at once
REBALANCE_BAND = 0.015        # ignore target drift below 1.5% of equity
MIN_ORDER_USD = 250.0
BRAKE_SOFT = -0.012           # session drawdown: halve exposure
BRAKE_HARD = -0.022           # session drawdown: cut to a stub
STOP_NAME = -0.045            # per-name loss from average entry: exit name
TICK_SEC = 240


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(method: str, url: str, key: str | None = None,
              payload: dict | None = None, timeout: int = 30) -> dict:
    """curl-based JSON call (urllib hits IncompleteRead on this network)."""
    cmd = ["curl", "-sS", "-m", str(timeout), "-X", method,
           "-A", "Mozilla/5.0 (X11; Linux x86_64) archipelago-steady-equity/1.0",
           "-H", "Accept: application/json"]
    if key:
        cmd += ["-H", f"Authorization: Bearer {key}"]
    if payload is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(payload)]
    cmd.append(url)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 10)
    if out.returncode != 0:
        raise RuntimeError(f"curl {method} {url}: {out.stderr.strip()[:200]}")
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"bad JSON from {url}: {out.stdout[:200]}") from exc


class Venue:
    def __init__(self, key: str, commit8: str, state: dict) -> None:
        self.key = key
        self.commit8 = commit8
        self.state = state
        self.dry = os.environ.get("BOT_DRY_RUN") == "1"

    def account(self) -> dict:
        return http_json("GET", f"{API}/v1/account", self.key)

    def positions(self) -> dict[str, dict]:
        doc = http_json("GET", f"{API}/v1/positions", self.key)
        out: dict[str, dict] = {}
        for item in doc.get("items", []):
            if item.get("asset_class") not in (None, "stock"):
                continue
            out[str(item["symbol"])] = item
        return out

    def clock_open(self) -> bool:
        try:
            doc = http_json("GET", f"{API}/v1/clock", self.key)
            for cls in doc.get("classes", []):
                if cls.get("asset_class") == "stock":
                    return bool(cls.get("takes_market_orders"))
        except Exception as exc:  # fall back to the hardcoded calendar
            log(f"clock check failed ({exc}); using calendar")
        return False

    def order(self, symbol: str, side: str, notional: float | None = None,
              qty: float | None = None) -> dict:
        self.state["seq"] = int(self.state.get("seq", 0)) + 1
        tag = f"mf1.{self.commit8}.{self.state['seq']}"
        body: dict = {
            "client_order_id": tag,
            "symbol": symbol,
            "asset_class": "stock",
            "side": side,
            "type": "market",
            "time_in_force": "day",
        }
        if notional is not None:
            body["notional"] = f"{notional:.2f}"
        else:
            body["qty"] = f"{qty:.6f}"
        save_state(self.state)
        if self.dry:
            log(f"DRY {side} {symbol} {body.get('notional') or body.get('qty')} tag={tag}")
            return {"order": {"status": "dry_run"}}
        doc = http_json("POST", f"{API}/v1/orders", self.key, body)
        order = doc.get("order", {})
        log(f"{side} {symbol} {body.get('notional') or body.get('qty')} "
            f"tag={tag} status={order.get('status')} "
            f"filled={order.get('filled_qty')} id={order.get('id')}")
        if doc.get("code"):
            raise RuntimeError(f"order refused {symbol}: {doc}")
        return doc


def load_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {"seq": 0, "day_anchor": {}, "brake": {}}


def save_state(state: dict) -> None:
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, STATE_PATH)


def daily_closes(symbol: str) -> list[float]:
    """Six months of daily closes from a public chart feed (signal only)."""
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           "?interval=1d&range=6mo")
    doc = http_json("GET", url, timeout=20)
    result = doc["chart"]["result"][0]
    closes = result["indicators"]["quote"][0]["close"]
    return [float(c) for c in closes if c]


def score_symbol(closes: list[float]) -> tuple[float, float]:
    """Return (risk-adjusted momentum score, daily volatility)."""
    if len(closes) < 30:
        return -9.9, 0.02
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    vol = statistics.pstdev(rets[-20:]) or 0.01
    mom20 = closes[-1] / closes[-21] - 1.0
    mom5 = closes[-1] / closes[-6] - 1.0
    trend = closes[-1] / (sum(closes[-50:]) / 50.0) - 1.0 if len(closes) >= 50 else 0.0
    score = (0.55 * mom20 + 0.30 * mom5 + 0.15 * trend) / max(vol, 0.004)
    return score, vol


def target_weights(exposure: float) -> dict[str, float]:
    """Inverse-vol weights over the best risk-adjusted names, capped."""
    scored = []
    for sym in UNIVERSE:
        try:
            score, vol = score_symbol(daily_closes(sym))
        except Exception as exc:
            log(f"signal failed {sym}: {exc}")
            continue
        scored.append((score, vol, sym))
        time.sleep(0.15)
    scored.sort(reverse=True)
    picks = [(s, v, sym) for s, v, sym in scored[:TOP_K] if s > -0.5]
    if not picks:  # everything looks awful: hold a defensive stub of SPY
        return {"SPY": min(exposure, 0.25)}
    raw = {sym: max(score + 1.0, 0.15) / max(vol, 0.004) for score, vol, sym in picks}
    total = sum(raw.values())
    weights = {sym: exposure * w / total for sym, w in raw.items()}
    # Enforce the per-name cap, redistributing the overflow once.
    overflow = 0.0
    for sym in list(weights):
        if weights[sym] > MAX_NAME_FRAC:
            overflow += weights[sym] - MAX_NAME_FRAC
            weights[sym] = MAX_NAME_FRAC
    room = [s for s in weights if weights[s] < MAX_NAME_FRAC]
    if overflow > 0 and room:
        share = overflow / len(room)
        for sym in room:
            weights[sym] = min(MAX_NAME_FRAC, weights[sym] + share)
    return {s: w for s, w in weights.items() if w >= MIN_NAME_FRAC}


def session_now(now: datetime) -> tuple[int, datetime, datetime] | None:
    for idx, (open_, close) in enumerate(SESSIONS):
        if open_ <= now < close:
            return idx, open_, close
    return None


def desired_exposure(now: datetime, idx: int, close: datetime,
                     brake_level: int) -> float:
    """Exposure target given time of day, gap ahead, and drawdown brake."""
    minutes_to_close = (close - now).total_seconds() / 60.0
    if idx == len(SESSIONS) - 1:
        # Final session: flatten progressively so the book is cash before
        # the close; the deadline reading is after the bell.
        if minutes_to_close <= 8:
            return 0.0
        if minutes_to_close <= 30:
            return 0.25
        if minutes_to_close <= 60:
            return 0.55
        base = EXPOSURE_INTRADAY
    elif idx == 1 and minutes_to_close <= 45:
        base = EXPOSURE_LONG_GAP     # Christmas + weekend gap ahead
    elif minutes_to_close <= 20:
        base = EXPOSURE_OVERNIGHT
    else:
        base = EXPOSURE_INTRADAY
    if brake_level == 1:
        base = min(base, 0.40)
    elif brake_level >= 2:
        base = min(base, 0.15)
    return base


def rebalance(venue: Venue, weights: dict[str, float], equity: float,
              positions: dict[str, dict]) -> None:
    """Trade toward target weights; sells first to free buying power."""
    current: dict[str, float] = {}
    for sym, pos in positions.items():
        qty = float(pos.get("qty") or 0.0)
        mark = float(pos.get("mark_price") or pos.get("avg_entry_price") or 0.0)
        if qty and mark:
            current[sym] = qty * mark
    # Per-name stop: exit names down hard from average entry.
    for sym, pos in list(positions.items()):
        qty = float(pos.get("qty") or 0.0)
        mark = float(pos.get("mark_price") or 0.0)
        entry = float(pos.get("avg_entry_price") or 0.0)
        if qty > 0 and mark and entry and mark / entry - 1.0 <= STOP_NAME:
            log(f"stop {sym}: mark {mark:.2f} vs entry {entry:.2f}")
            venue.order(sym, "sell", qty=qty)
            current.pop(sym, None)
            weights.pop(sym, None)
    deltas: dict[str, float] = {}
    for sym in set(weights) | set(current):
        target = weights.get(sym, 0.0) * equity
        delta = target - current.get(sym, 0.0)
        if abs(delta) >= max(REBALANCE_BAND * equity, MIN_ORDER_USD):
            deltas[sym] = delta
    for sym, delta in sorted(deltas.items(), key=lambda kv: kv[1]):
        if delta >= 0:
            continue
        pos = positions.get(sym, {})
        qty_held = float(pos.get("qty") or 0.0)
        mark = float(pos.get("mark_price") or pos.get("avg_entry_price") or 0.0)
        if qty_held <= 0 or mark <= 0:
            continue
        sell_qty = min(qty_held, abs(delta) / mark)
        if weights.get(sym, 0.0) == 0.0:
            sell_qty = qty_held  # full exit, leave no dust
        venue.order(sym, "sell", qty=sell_qty)
    for sym, delta in sorted(deltas.items(), key=lambda kv: -kv[1]):
        if delta > 0:
            venue.order(sym, "buy", notional=delta)


def tick(venue: Venue, state: dict) -> None:
    now = datetime.now(timezone.utc)
    sess = session_now(now)
    if sess is None:
        nxt = [o for o, _ in SESSIONS if o > now]
        log(f"market closed; next session {nxt[0].isoformat() if nxt else 'none'}")
        return
    idx, open_, close = sess
    if not venue.clock_open():
        log("venue clock says stock orders not taken yet; waiting")
        return
    account = venue.account()
    equity = float(account.get("equity") or 0.0)
    if equity <= 0:
        log(f"equity unavailable: {account}")
        return
    day_key = open_.date().isoformat()
    anchor = state.setdefault("day_anchor", {}).get(day_key)
    if anchor is None:
        state["day_anchor"][day_key] = equity
        anchor = equity
        save_state(state)
    session_ret = equity / anchor - 1.0
    brake = 0
    if session_ret <= BRAKE_HARD:
        brake = 2
    elif session_ret <= BRAKE_SOFT:
        brake = 1
    if brake != state.setdefault("brake", {}).get(day_key, 0):
        state["brake"][day_key] = brake
        save_state(state)
        log(f"brake level {brake} (session return {session_ret:+.3%})")
    exposure = desired_exposure(now, idx, close, brake)
    # Full rebalance at most twice a session (early + mid), risk trims any
    # tick: turnover costs spread, and MPPM hates churn variance.
    done = state.setdefault("rebalanced", {}).get(day_key, [])
    minutes_in = (now - open_).total_seconds() / 60.0
    scheduled = (20 <= minutes_in <= 90 and "early" not in done) or \
                (180 <= minutes_in <= 300 and "mid" not in done)
    flattening = exposure == 0.0 or brake > 0 or \
        (close - now) <= timedelta(minutes=65)
    positions = venue.positions()
    gross = sum(abs(float(p.get("qty") or 0)) *
                float(p.get("mark_price") or p.get("avg_entry_price") or 0)
                for p in positions.values())
    log(f"session {idx + 1}/5 equity {equity:.2f} ret {session_ret:+.3%} "
        f"gross {gross / equity:.1%} target exposure {exposure:.0%} "
        f"positions {len(positions)}")
    # First entry waits out the wide opening spreads (10 minutes), unless a
    # risk trim is due. Later sessions already hold the overnight book.
    first_entry = gross == 0 and minutes_in >= 10
    if scheduled or flattening or first_entry:
        weights = target_weights(exposure) if exposure > 0 else {}
        log(f"targets { {k: round(v, 3) for k, v in sorted(weights.items())} }")
        rebalance(venue, weights, equity, positions)
        if scheduled:
            done.append("early" if minutes_in <= 90 else "mid")
            state["rebalanced"][day_key] = done
            save_state(state)


def main() -> int:
    key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not key or len(commit8) != 8:
        print("CT_API_KEY and RACE_COMMIT8 (8 hex) are required", file=sys.stderr)
        return 2
    state = load_state()
    venue = Venue(key, commit8, state)
    log(f"Archipelago Steady Equity starting, commit8={commit8}, seq={state.get('seq', 0)}")
    while True:
        now = datetime.now(timezone.utc)
        if now > RACE_END + timedelta(minutes=30):
            log("race window over; exiting")
            return 0
        try:
            tick(venue, state)
        except Exception as exc:
            log(f"tick error: {exc}")
        if os.environ.get("BOT_ONCE") == "1":
            return 0
        # Sleep until the next tick, but wake promptly at session open.
        nxt = [o for o, _ in SESSIONS if o > now]
        wait = TICK_SEC
        if nxt and session_now(now) is None:
            wait = min(TICK_SEC, max(20.0, (nxt[0] - now).total_seconds()))
        time.sleep(wait)


if __name__ == "__main__":
    raise SystemExit(main())
