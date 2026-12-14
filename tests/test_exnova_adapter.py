"""Prueba el adaptador ExnovaBroker con una librería falsa (no toca internet ni tu cuenta)."""
import os, sys, time, threading, unittest, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class FakeExnova:
    def __init__(self, email, password):
        self.email, self.mode, self.bought = email, None, []
        self.api = types.SimpleNamespace(close=lambda: None)
        self.socket_option_closed = {}

    def connect(self, sms_code=None):
        if self.email == "bad@x.com":
            return False, '{"code":"invalid_credentials","message":"x"}'
        return True, None
    def change_balance(self, m): self.mode = m
    def get_balance_mode(self): return self.mode
    def get_ALL_Binary_ACTIVES_OPCODE(self): return {}
    def get_currency(self): return "USD"
    def get_balance(self): return 1234.5
    def check_connect(self): return True
    def get_server_timestamp(self): return time.time()
    def get_all_init_v2(self):
        def act(n, c): return {"name": "front." + n, "enabled": True, "is_suspended": False, "option": {"profit": {"commission": c}}}
        return {"blitz": {"actives": {"1": act("EURUSD-OTC", 14), "2": act("BTCUSD", 20)}},
                "turbo": {"actives": {"1": act("EURUSD-OTC", 12), "3": act("AAPL:US", 15)}},
                "binary": {"actives": {}}}
    def get_candles(self, a, size, count, end):
        t = int(end // size) * size
        return [{"from": t - (count - i) * size, "open": 1 + i * 1e-5, "close": 1 + i * 1e-5 + 5e-6,
                 "max": 1 + i * 1e-5 + 1e-5, "min": 1 + i * 1e-5 - 1e-5} for i in range(count)]
    def start_candles_stream(self, a, size, m): pass
    def get_realtime_candles(self, a, size):
        t = int(time.time()); return {t - 1: {"close": 1.1}, t: {"close": 1.2}}
    def buy_blitz(self, active, price, direction, exp):
        self.bought.append(("blitz", active, price, direction, exp)); return True, 777
    def buy(self, price, active, direction, minutes):
        self.bought.append(("turbo", active, price, direction, minutes)); return True, 888
    def check_win_v4(self, oid, timeout=None):
        return ("win", 0.86) if oid == 777 else ("loose", -1.0)


class T(unittest.TestCase):
    def setUp(self):
        import exnovaapi.stable_api as sa
        self._orig = sa.Exnova; sa.Exnova = FakeExnova

    def tearDown(self):
        import exnovaapi.stable_api as sa
        sa.Exnova = self._orig

    def test_flow(self):
        from app.brokers.exnova import ExnovaBroker
        b = ExnovaBroker("ok@x.com", "p", practice=True)
        ok, err = b.connect(); self.assertTrue(ok, err)
        self.assertEqual(b.balance(), 1234.5); self.assertTrue(b.is_demo)
        short = b.assets(5); long_ = b.assets(60)
        self.assertIn("EURUSD-OTC", short); self.assertNotIn("AAPL:US", short)
        self.assertAlmostEqual(short["EURUSD-OTC"]["payout"], 0.86)
        self.assertAlmostEqual(long_["EURUSD-OTC"]["payout"], 0.88)
        self.assertEqual(long_["AAPL:US"]["category"], "stocks")
        bars = b.bars("EURUSD-OTC", 5, 100); self.assertGreater(len(bars["c"]), 50)
        got = []; ev = threading.Event()
        info = b.buy(1, "EURUSD-OTC", "CALL", 5, lambda r: (got.append(r), ev.set()))
        self.assertEqual(info["id"], 777); ev.wait(3)
        self.assertTrue(got[0]["win"]); self.assertAlmostEqual(got[0]["profit"], 0.86)
        self.assertEqual(b.api.bought[0][0], "blitz")
        ev.clear(); got.clear()
        b.buy(1, "EURUSD-OTC", "PUT", 120, lambda r: (got.append(r), ev.set()))
        ev.wait(3); self.assertFalse(got[0]["win"])
        self.assertEqual(b.api.bought[1], ("turbo", "EURUSD-OTC", 1, "put", 2))
        b.disconnect()

    def test_bad_login_message(self):
        from app.brokers.exnova import ExnovaBroker
        ok, err = ExnovaBroker("bad@x.com", "p").connect()
        self.assertFalse(ok); self.assertIn("incorrectos", err)

    def test_account_mismatch_blocked(self):
        from app.brokers.exnova import ExnovaBroker
        import exnovaapi.stable_api as sa
        class Wrong(FakeExnova):
            def get_balance_mode(self): return "REAL"   # pediste demo pero Exnova abrió real
        sa.Exnova = Wrong
        ok, err = ExnovaBroker("ok@x.com", "p", practice=True).connect()
        self.assertFalse(ok); self.assertIn("seguridad", err)


if __name__ == "__main__":
    unittest.main(verbosity=2)
