import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import stock_terminal_server as server
from mother_scanner import active_mother, IST
from stock_scanner import Candle


START = datetime(2026, 12, 18, 9, 15, tzinfo=IST)
CLOSE = START.replace(hour=15, minute=30)


def bar(i, low=101, high=109, step=15):
    ts = START + timedelta(minutes=step * i)
    return Candle(int(ts.timestamp() * 1000), 104, high, low, 106)


def sample(n):
    return [bar(0, 100, 110)] + [bar(i) for i in range(1, n + 1)]


class MotherTests(unittest.TestCase):
    def test_minimum_and_longer_sequences(self):
        for n in range(4):
            self.assertIsNone(active_mother(sample(n), "15m", CLOSE))
        for n in (4, 5, 12):
            m = active_mother(sample(n), "15m", CLOSE)
            self.assertEqual((m["low"], m["high"], m["count"]), (100, 110, n))

    def test_all_wicks_must_stay_strictly_inside(self):
        for low, high in ((99, 109), (100, 109), (101, 110), (101, 111)):
            candles = sample(4)
            candles[2] = bar(2, low, high)
            self.assertIsNone(active_mother(candles, "15m", CLOSE))
        self.assertIsNone(active_mother(sample(4) + [bar(5, 98, 112)], "15m", CLOSE))

    def test_same_mother_not_a_chain(self):
        candles = sample(5)
        candles[1] = bar(1, 102, 108)
        self.assertEqual(active_mother(candles, "15m", CLOSE)["count"], 5)
        candles[1] = bar(1, 99, 111)
        self.assertEqual(active_mother(candles, "15m", CLOSE)["count"], 4)

    def test_incomplete_bar_and_live_breakout(self):
        now = START + timedelta(minutes=74)
        self.assertIsNone(active_mother(sample(4), "15m", now))
        now += timedelta(minutes=2)
        self.assertEqual(active_mother(sample(5), "15m", now)["count"], 4)
        self.assertIsNone(active_mother(sample(4) + [bar(5, 99, 111)], "15m", now))

    def test_duplicate_bars_and_session_close_quote(self):
        candles = sample(3)
        self.assertIsNone(active_mother(candles[::-1] + [bar(2), bar(25)], "15m", CLOSE))
        candles = [bar(2, 100, 110, 60)] + [bar(i, step=60) for i in range(3, 7)]
        self.assertIsNone(active_mother(candles, "1h", CLOSE - timedelta(minutes=1)))
        self.assertEqual(active_mother(candles, "1h", CLOSE)["count"], 4)

    def test_daily(self):
        candles = [bar(0, 100, 110)] + [bar(i, step=1440) for i in range(1, 5)]
        self.assertIsNone(active_mother(candles, "1d", START + timedelta(days=4)))
        self.assertEqual(active_mother(candles, "1d", CLOSE + timedelta(days=4))["count"], 4)

    def test_isolated_scan_and_partial_failure(self):
        def fetch(symbol, tf):
            if symbol == "C.NS":
                raise TimeoutError
            return sample(4 if symbol == "A.NS" else 6)

        with patch.object(server.ss, "NIFTY_50_SYMBOLS", ["A.NS", "B.NS", "C.NS"]), \
             patch.object(server, "_refresh_candles", side_effect=fetch), \
             patch.object(server, "_MOTHER_CACHE", {}), \
             patch.object(server.ss, "scan_all_nifty50") as original, \
             patch.object(server, "datetime") as clock:
            clock.now.return_value = CLOSE
            result = server.scan_mothers("15m", True)
            self.assertEqual([r["count"] for r in result["matches"]], [6, 4])
            self.assertEqual(result["unavailable"], ["C.NS"])
            original.assert_not_called()


if __name__ == "__main__":
    unittest.main()
