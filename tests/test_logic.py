import unittest
from unittest.mock import patch
import main


def candle(ts, open_price="100", high="100", low="95", close="98"):
    return {"time": ts, "open": open_price, "high": high, "low": low, "close": close}


class NoWickTests(unittest.TestCase):
    def test_upper_wick_condition(self):
        self.assertEqual(main.no_wick_conditions(candle(1000)), ["No upper wick (High = Open)"])

    def test_lower_wick_condition(self):
        c = candle(1000, "100", "105", "98", "98")
        self.assertEqual(main.no_wick_conditions(c), ["No lower wick (Low = Close)"])

    def test_both_conditions(self):
        c = candle(1000, "100", "100", "98", "98")
        self.assertEqual(len(main.no_wick_conditions(c)), 2)

    def test_fetch_candle_requires_exact_open_timestamp(self):
        start = 43200
        returned = [candle(start + 900), candle(start), candle(start + 1800)]
        with patch.object(main, "fetch_candles", return_value=returned) as mocked:
            result = main.fetch_candle_at("BTCUSD", "15m", start)
        self.assertEqual(int(result["time"]), start)
        mocked.assert_called_once_with("BTCUSD", "15m", start, start + 900)

    def test_hierarchy(self):
        self.assertEqual(main.LOWER_TIMEFRAMES["4h"], ["1h", "30m", "15m"])
        self.assertEqual(main.LOWER_TIMEFRAMES["1h"], ["30m", "15m"])
        self.assertEqual(main.LOWER_TIMEFRAMES["30m"], ["15m"])
        self.assertEqual(main.LOWER_TIMEFRAMES["15m"], [])

    def test_comparisons_use_same_timestamp_and_independent_ohlc(self):
        start = 43200
        now = start + 14400
        fake = {
            "1h": candle(start, "100", "100", "98", "99"),
            "30m": candle(start, "100", "102", "98", "99"),
            "15m": candle(start, "100", "101", "97", "97"),
        }
        with patch.object(main, "fetch_candle_at", side_effect=lambda _s, tf, _ts: fake[tf]) as mocked:
            result = main.get_same_start_comparison("BTCUSD", "4h", candle(start), now)
        self.assertEqual(result, [
            ("1h", "No upper wick (High = Open)"),
            ("30m", "Has wick(s) — neither condition met"),
            ("15m", "No lower wick (Low = Close)"),
        ])
        self.assertEqual([call.args[2] for call in mocked.call_args_list], [start, start, start])


class RunOnceTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            patch.object(main, "STATE_FILE", Path(self.tmp.name) / "state.json"),
            patch.object(main, "TELEGRAM_BOT_TOKEN", "t"),
            patch.object(main, "TELEGRAM_CHAT_ID", "c"),
            patch.object(main, "SYMBOLS", ["BTCUSD"]),
            patch.object(main, "TIMEFRAMES", ["15m"]),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_baseline_then_alert_for_new_candle(self):
        now = 1_000_000 * 900 + 60
        base = 1_000_000 * 900 - 900
        with patch.object(main.time, "time", return_value=now), \
             patch.object(main, "fetch_candles", return_value=[candle(base - 900), candle(base)]), \
             patch.object(main, "telegram_send") as send:
            self.assertEqual(main.run_once(), 0)
            send.assert_not_called()
        self.assertEqual(main.load_state(), {"BTCUSD|15m": base})

        new = base + 900
        with patch.object(main.time, "time", return_value=now + 900), \
             patch.object(main, "fetch_candles", return_value=[candle(new)]), \
             patch.object(main, "telegram_send") as send:
            self.assertEqual(main.run_once(), 0)
            send.assert_called_once()
        self.assertEqual(main.load_state(), {"BTCUSD|15m": new})

    def test_failed_send_keeps_state_and_returns_error(self):
        main.save_state({"BTCUSD|15m": 1_000_000 * 900 - 1800})
        now = 1_000_000 * 900 + 60
        with patch.object(main.time, "time", return_value=now), \
             patch.object(main, "fetch_candles", return_value=[candle(1_000_000 * 900 - 900)]), \
             patch.object(main, "telegram_send", side_effect=RuntimeError("boom")):
            self.assertEqual(main.run_once(), 1)
        self.assertEqual(main.load_state(), {"BTCUSD|15m": 1_000_000 * 900 - 1800})


if __name__ == "__main__":
    unittest.main()
