from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

try:
    # Use the OS certificate store so corporate proxy/self-signed roots are trusted.
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
STATE_FILE = Path(os.getenv("STATE_FILE", "")).resolve() if os.getenv("STATE_FILE") else BASE_DIR / "state.json"
# In --once mode, only treat a candle as closed this long after its close so the exchange has published final values.
SETTLE_SECONDS = 5
# Cap catch-up after a long outage so stale candles are not alerted in bulk.
MAX_CATCHUP_CANDLES = 8

DELTA_API_BASE = os.getenv("DELTA_API_BASE", "https://api.india.delta.exchange").rstrip("/")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
SYMBOLS = [x.strip().upper() for x in os.getenv("SYMBOLS", "BTCUSD,ETHUSD").split(",") if x.strip()]
TIMEFRAME_SECONDS = {"15m": 900, "30m": 1800, "1h": 3600, "4h": 14400}
TIMEFRAMES = [x.strip() for x in os.getenv("TIMEFRAMES", "15m,30m,1h,4h").split(",") if x.strip()]
POLL_DELAY_SECONDS = max(1, int(os.getenv("POLL_DELAY_SECONDS", "2")))
IST = ZoneInfo("Asia/Kolkata")
LOWER_TIMEFRAMES = {
    "15m": [],
    "30m": ["15m"],
    "1h": ["30m", "15m"],
    "4h": ["1h", "30m", "15m"],
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
log = logging.getLogger("no-wick-alert")
session = requests.Session()
session.headers.update({"Accept": "application/json", "User-Agent": "no-wick-telegram-alert/1.0"})


def load_state() -> dict[str, int]:
    if not STATE_FILE.exists():
        return {}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return {str(k): int(v) for k, v in data.items()}
    except (OSError, ValueError, TypeError):
        log.exception("Could not read state.json; starting with empty state")
        return {}


def save_state(state: dict[str, int]) -> None:
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2), encoding="utf-8")
    temporary.replace(STATE_FILE)


def telegram_send(message: str) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env first.")
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    response = session.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": message, "disable_web_page_preview": True}, timeout=20)
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API returned an error: {payload}")


def fetch_candles(symbol: str, timeframe: str, start_ts: int, end_ts: int) -> list[dict]:
    response = session.get(
        f"{DELTA_API_BASE}/v2/history/candles",
        params={"resolution": timeframe, "symbol": symbol, "start": start_ts, "end": end_ts},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("success"):
        raise RuntimeError(f"Delta candle API returned success=false: {payload}")
    return sorted(payload.get("result") or [], key=lambda item: int(item["time"]))


def fetch_candle_at(symbol: str, timeframe: str, exact_open_ts: int) -> dict | None:
    """Return only the candle whose opening timestamp exactly matches the parent."""
    candles = fetch_candles(symbol, timeframe, exact_open_ts, exact_open_ts + TIMEFRAME_SECONDS[timeframe])
    return next((c for c in candles if int(c["time"]) == exact_open_ts), None)


def decimal_value(value) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid OHLC price: {value!r}") from exc


def candle_is_closed(candle: dict, timeframe: str, now_ts: int) -> bool:
    return int(candle["time"]) + TIMEFRAME_SECONDS[timeframe] <= now_ts


def no_wick_conditions(candle: dict) -> list[str]:
    op, hi = decimal_value(candle["open"]), decimal_value(candle["high"])
    lo, cl = decimal_value(candle["low"]), decimal_value(candle["close"])
    conditions = []
    if hi == op:
        conditions.append("No upper wick (High = Open)")
    if lo == cl:
        conditions.append("No lower wick (Low = Close)")
    return conditions


def candle_status(candle: dict) -> str:
    conditions = no_wick_conditions(candle)
    return " + ".join(conditions) if conditions else "Has wick(s) — neither condition met"


def format_ist(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M")


def get_same_start_comparison(symbol: str, parent_timeframe: str, parent_candle: dict, now_ts: int) -> list[tuple[str, str]]:
    """Inspect one candle per smaller timeframe, with exactly the parent's open timestamp."""
    parent_open_ts = int(parent_candle["time"])
    results = []
    for lower_tf in LOWER_TIMEFRAMES[parent_timeframe]:
        lower_candle = fetch_candle_at(symbol, lower_tf, parent_open_ts)
        if lower_candle is None:
            status = "Matching start-time candle not returned by API"
        elif not candle_is_closed(lower_candle, lower_tf, now_ts):
            status = "Matching candle is not closed yet"
        else:
            status = candle_status(lower_candle)
        results.append((lower_tf, status))
    return results


def make_alert(symbol: str, timeframe: str, candle: dict, conditions: list[str], comparisons: list[tuple[str, str]]) -> str:
    op, hi = decimal_value(candle["open"]), decimal_value(candle["high"])
    lo, cl = decimal_value(candle["low"]), decimal_value(candle["close"])
    candle_ts = int(candle["time"])
    direction = "Bullish" if cl > op else "Bearish" if cl < op else "Doji"
    lines = [
        "🔔 NO-WICK CANDLE DETECTED", f"Contract: {symbol}", f"Timeframe: {timeframe}",
        f"Condition: {' + '.join(conditions)}", f"Direction: {direction}",
        f"Open: {op}", f"High: {hi}", f"Low: {lo}", f"Close: {cl}",
        f"Candle open (IST): {format_ist(candle_ts)}",
    ]
    if comparisons:
        lines += ["", "🔎 SAME-START-TIME CHECK", f"Reference candle open: {format_ist(candle_ts)} IST"]
        lines += [f"{tf}: {status}" for tf, status in comparisons]
    else:
        lines += ["", "No smaller timeframe configured for comparison."]
    lines += ["", "Source: Delta Exchange India"]
    return "\n".join(lines)


def inspect_candle(symbol: str, timeframe: str, candle: dict) -> bool:
    conditions = no_wick_conditions(candle)
    if not conditions:
        return False
    comparisons = get_same_start_comparison(symbol, timeframe, candle, int(time.time()))
    telegram_send(make_alert(symbol, timeframe, candle, conditions, comparisons))
    log.info("Alert sent: %s %s at %s | %s", symbol, timeframe, format_ist(int(candle["time"])), " + ".join(conditions))
    return True


def key_for(symbol: str, timeframe: str) -> str:
    return f"{symbol}|{timeframe}"


def latest_closed_candle(candles: list[dict], timeframe: str, now_ts: int) -> dict | None:
    closed = [c for c in candles if candle_is_closed(c, timeframe, now_ts)]
    return closed[-1] if closed else None


def next_check_time(now_ts: float, interval: int) -> float:
    return float((int(now_ts) // interval + 1) * interval + 2)


def validate_config() -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in your .env file first.")
    if not SYMBOLS or not TIMEFRAMES:
        raise SystemExit("SYMBOLS and TIMEFRAMES cannot be empty.")
    invalid = [tf for tf in TIMEFRAMES if tf not in TIMEFRAME_SECONDS]
    if invalid:
        raise SystemExit(f"Unsupported timeframe(s): {invalid}. Use only 15m, 30m, 1h, and 4h.")
    if len(set(TIMEFRAMES)) != len(TIMEFRAMES):
        raise SystemExit("TIMEFRAMES contains duplicate entries.")


def run_once() -> int:
    """Check every symbol/timeframe once and exit (for schedulers such as GitHub Actions)."""
    validate_config()
    state = load_state()
    now_ts = int(time.time()) - SETTLE_SECONDS
    failures = 0
    log.info("Single run | symbols=%s | timeframes=%s", SYMBOLS, TIMEFRAMES)
    for symbol in SYMBOLS:
        for tf in TIMEFRAMES:
            key, interval = key_for(symbol, tf), TIMEFRAME_SECONDS[tf]
            try:
                last_seen = state.get(key)
                if last_seen is None:
                    candles = fetch_candles(symbol, tf, now_ts - interval * 3, now_ts)
                    latest = latest_closed_candle(candles, tf, now_ts)
                    if latest is not None:
                        state[key] = int(latest["time"])
                        log.info("Baseline set: %s %s at %s (no alert)", symbol, tf, format_ist(state[key]))
                    continue
                start_ts = max(last_seen + interval, now_ts - interval * MAX_CATCHUP_CANDLES)
                candles = fetch_candles(symbol, tf, start_ts, now_ts)
                for candle in candles:
                    candle_ts = int(candle["time"])
                    if candle_ts <= last_seen or not candle_is_closed(candle, tf, now_ts):
                        continue
                    inspect_candle(symbol, tf, candle)
                    state[key] = last_seen = candle_ts
                    save_state(state)
            except Exception:
                failures += 1
                log.exception("Check failed for %s %s; will retry on next run", symbol, tf)
    save_state(state)
    return 1 if failures else 0


def main() -> None:
    validate_config()
    state = load_state()
    jobs = [(symbol, tf) for symbol in SYMBOLS for tf in TIMEFRAMES]
    next_checks: dict[str, float] = {}
    log.info("Starting no-wick monitor | symbols=%s | timeframes=%s", SYMBOLS, TIMEFRAMES)
    log.info("Comparisons use only exact matching candle opening timestamps.")

    now_ts = int(time.time())
    for symbol, tf in jobs:
        key, interval = key_for(symbol, tf), TIMEFRAME_SECONDS[tf]
        try:
            candles = fetch_candles(symbol, tf, now_ts - interval * 3, now_ts)
            latest = latest_closed_candle(candles, tf, now_ts)
            if latest is not None and key not in state:
                state[key] = int(latest["time"])
                log.info("Baseline set: %s %s at %s (no startup alert)", symbol, tf, format_ist(int(latest["time"])))
            next_checks[key] = next_check_time(time.time(), interval)
        except Exception:
            log.exception("Initial data check failed for %s %s", symbol, tf)
            next_checks[key] = time.time() + 10
    save_state(state)
    log.info("Monitoring is running. Press Ctrl+C to stop.")

    while True:
        now = time.time()
        for symbol, tf in jobs:
            key = key_for(symbol, tf)
            if now < next_checks.get(key, 0):
                continue
            interval = TIMEFRAME_SECONDS[tf]
            try:
                last_seen = state.get(key)
                start_ts = last_seen + interval if last_seen is not None else int(now - interval * 3)
                candles = fetch_candles(symbol, tf, start_ts, int(now))
                closed = [c for c in candles if candle_is_closed(c, tf, int(time.time()))]
                for candle in closed:
                    candle_ts = int(candle["time"])
                    if last_seen is not None and candle_ts <= last_seen:
                        continue
                    # Do not advance state if sending/comparison raises an error; retry next poll.
                    inspect_candle(symbol, tf, candle)
                    state[key] = candle_ts
                    last_seen = candle_ts
                    save_state(state)
                next_checks[key] = next_check_time(time.time(), interval)
            except Exception:
                log.exception("Check failed for %s %s; retrying in 10 seconds", symbol, tf)
                next_checks[key] = time.time() + 10
        time.sleep(POLL_DELAY_SECONDS)


if __name__ == "__main__":
    try:
        if "--test" in sys.argv:
            telegram_send("✅ No-wick monitor: Telegram test message (cloud setup works).")
            sys.exit(0)
        if "--once" in sys.argv or os.getenv("RUN_ONCE") == "1":
            sys.exit(run_once())
        main()
    except KeyboardInterrupt:
        log.info("Stopped by user.")
