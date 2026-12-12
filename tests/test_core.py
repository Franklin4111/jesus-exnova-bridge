import os
import sys
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import brain, chat, config  # noqa: E402
from app.brokers.base import ticks_to_bars  # noqa: E402
from app.brokers.pocket import parse_deal, parse_is_demo  # noqa: E402
from app.brokers.sim import SimBroker  # noqa: E402
from app.settings import Settings, bar_for  # noqa: E402


def random_walk_bars(n=500, seed=1, drift=0.0):
    rng = np.random.default_rng(seed)
    c = 1.0 + np.cumsum(rng.normal(drift, 0.0005, n))
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) + abs(rng.normal(0, 0.0002, n))
    l = np.minimum(o, c) - abs(rng.normal(0, 0.0002, n))
    return {"t": np.arange(n) * 60.0, "o": o, "h": h, "l": l, "c": c}


class TestBrain(unittest.TestCase):
    def test_insufficient_data(self):
        b = random_walk_bars(60)
        self.assertFalse(brain.analyze(b, 0.9)["ok"])

    def test_output_shape_and_ranges(self):
        r = brain.analyze(random_walk_bars(), 0.92, 1, 0.03)
        self.assertTrue(r["ok"])
        self.assertTrue(0 < r["p_up"] < 1)
        self.assertAlmostEqual(r["breakeven"], 1 / 1.92, places=3)
        self.assertIn(r["direction"], ("CALL", "PUT", "WAIT"))
        self.assertIn(r["grade"], "ABC")

    def test_random_walk_is_honest(self):
        # En un paseo aleatorio el modelo NO debe fingir ventaja: acierto OOS cercano a 50%
        accs = [brain.analyze(random_walk_bars(600, seed=s), 0.9)["oos_acc"] for s in range(12)]
        self.assertLess(abs(float(np.mean(accs)) - 0.5), 0.05)

    def test_detects_real_structure(self):
        # Con tendencia persistente el modelo debe detectar ventaja (>55% OOS)
        rng = np.random.default_rng(3)
        n = 700
        r = np.zeros(n)
        for i in range(1, n):
            r[i] = 0.8 * r[i - 1] + rng.normal(0, 0.0004)   # retornos autocorrelacionados
        c = 1 + np.cumsum(r)
        o = np.r_[c[0], c[:-1]]
        b = {"t": np.arange(n) * 60.0, "o": o, "h": np.maximum(o, c) + 1e-4, "l": np.minimum(o, c) - 1e-4, "c": c}
        res = brain.analyze(b, 0.9)
        self.assertGreater(res["oos_acc"], 0.55)
        self.assertGreater(res["edge_w"], 0.5)

    def test_json_serializable(self):
        import json
        json.dumps(brain.analyze(random_walk_bars(), 0.9))


class TestBars(unittest.TestCase):
    def test_ticks_to_bars(self):
        ticks = [(i, 100 + i) for i in range(0, 25)]
        b = ticks_to_bars(ticks, 5, closed_only=False)
        self.assertEqual(len(b["c"]), 5)
        self.assertEqual(b["o"][0], 100)
        self.assertEqual(b["c"][0], 104)
        self.assertEqual(b["h"][1], 109)
        bc = ticks_to_bars(ticks, 5, closed_only=True)
        self.assertEqual(len(bc["c"]), 4)

    def test_bar_table(self):
        self.assertEqual(bar_for(5), (5, 1))
        self.assertEqual(bar_for(60), (60, 1))
        self.assertEqual(bar_for(300), (60, 5))


class TestSettings(unittest.TestCase):
    def test_clamps(self):
        s = Settings()
        s.update({"stake": -5, "ops_per_round": 9999, "expiry": 7, "max_losses": "x", "mode": "hack"})
        self.assertEqual(s.stake, 1.0)
        self.assertEqual(s.ops_per_round, 200)
        self.assertEqual(s.expiry, 60)
        self.assertEqual(s.max_losses, 4)
        self.assertEqual(s.mode, "manual")


class TestPocketParsing(unittest.TestCase):
    def test_isdemo(self):
        self.assertTrue(parse_is_demo('42["auth",{"session":"x","isDemo":1,"uid":1}]'))
        self.assertFalse(parse_is_demo('42["auth",{"session":"x","isDemo":0,"uid":1}]'))
        self.assertIsNone(parse_is_demo("hola"))

    def test_deal_win_loss_tie(self):
        self.assertEqual(parse_deal({"profit": 0.92}, 1, 0.92)["win"], True)
        self.assertAlmostEqual(parse_deal({"profit": 1.92}, 1, 0.92)["profit"], 0.92)  # retorno total
        l = parse_deal({"profit": 0, "openPrice": 1.1, "closePrice": 1.09}, 1, 0.92)
        self.assertEqual((l["win"], l["profit"]), (False, -1.0))
        t = parse_deal({"profit": 0, "openPrice": 1.1, "closePrice": 1.1}, 1, 0.92)
        self.assertTrue(t["tie"])
        self.assertEqual(parse_deal({"profit": -1}, 1, 0.92)["win"], False)


class TestChat(unittest.TestCase):
    def test_local(self):
        ctx = "Señal: CALL · prob 58%\nValidación fuera de muestra: acierto 55%\nSesión: 3G/1P"
        self.assertIn("CALL", chat.reply("¿qué señal hay?", [], ctx)["text"])
        self.assertIn("52", chat.reply("cuánto riesgo?", [], ctx)["text"])

    def test_claude_request_shape(self):
        sent = {}

        class R:
            def raise_for_status(self): pass
            def json(self): return {"content": [{"type": "text", "text": "ok!"}]}

        def fake_post(url, headers=None, json=None, timeout=None):
            sent.update(url=url, headers=headers, json=json)
            return R()

        old_key, old_post = config.ANTHROPIC_API_KEY, chat.requests.post
        config.ANTHROPIC_API_KEY, chat.requests.post = "k", fake_post
        try:
            out = chat.reply("hola", [{"role": "assistant", "content": "x"}, {"role": "user", "content": "y"}], "ctx")
        finally:
            config.ANTHROPIC_API_KEY, chat.requests.post = old_key, old_post
        self.assertEqual(out["text"], "ok!")
        roles = [m["role"] for m in sent["json"]["messages"]]
        self.assertEqual(roles[0], "user")
        self.assertTrue(all(a != b for a, b in zip(roles, roles[1:])))


class TestSimAndTrader(unittest.TestCase):
    def test_full_loop(self):
        from app.engine import Engine
        e = Engine()
        e.broker = SimBroker(seed=7, tick_interval=0.05)
        e.broker.connect()
        e.source = "sim"
        e.settings.update({"mode": "auto", "expiry": 5, "ops_per_round": 3, "max_losses": 2, "min_edge": 0.0,
                           "restart_delay": 0, "cooldown": 0, "auto_continue": False, "selectivity": "normal"})
        time.sleep(2.5)
        snap = e.snapshot()
        self.assertTrue(snap["connected"])
        self.assertTrue(snap["scanner"], "el escáner debe tener ranking")
        # manual
        ok, msg = e.trader.manual("CALL")
        self.assertTrue(ok, msg)
        ok2, _ = e.trader.manual("PUT")
        self.assertFalse(ok2)  # ya hay una abierta
        time.sleep(6)
        self.assertEqual(e.trader.session["ops"], 1)
        # auto
        def fake_best(max_age):  # fuerza una señal: probamos la mecánica de rondas, no la puntería
            for r in e.scanner.results.values():
                if r.get("ok"):
                    r = dict(r); r["direction"] = "CALL"; return r
        e.scanner.best = fake_best
        ok, msg = e.trader.start()
        self.assertTrue(ok, msg)
        deadline = time.time() + 40
        while time.time() < deadline and e.trader.running:
            time.sleep(0.5)
        r = e.trader.snapshot()
        self.assertFalse(r["running"], "debe detenerse por 2 pérdidas o ronda completa con P/L<0")
        self.assertGreaterEqual(r["session"]["ops"], 2)
        e.broker.disconnect()

    def test_real_is_locked(self):
        from app.engine import Engine
        e = Engine()
        ok, msg = e.connect("pocket", "real", '42["auth",{"session":"x","isDemo":0,"uid":1}]', "OPERAR REAL")
        self.assertFalse(ok)
        self.assertIn("bloqueada", msg)
        ok, msg = e.connect("pocket", "demo", '42["auth",{"session":"x","isDemo":0,"uid":1}]')
        self.assertFalse(ok)
        self.assertIn("REAL", msg)


class TestNew(unittest.TestCase):
    def test_gate_levels(self):
        from app.engine import Engine
        e = Engine()
        e.settings.update({"selectivity": "ultra"})
        res = {"direction": "CALL", "p_win": 0.58, "oos_z": 1.5, "regime": "Rango"}
        g = e.scanner._gate(res, [(1, "CALL"), (2, "CALL"), (3, "CALL")])
        self.assertFalse(g["go"])  # ultra pide 60% y z>=2
        e.settings.update({"selectivity": "estricta"})
        self.assertTrue(e.scanner._gate(res, [(1, "CALL"), (2, "CALL")])["go"])
        self.assertFalse(e.scanner._gate(res, [(1, "PUT"), (2, "CALL")])["go"])  # inestable
        res["regime"] = "Volátil"
        self.assertFalse(e.scanner._gate(res, [(1, "CALL"), (2, "CALL")])["go"])

    def test_watchlist_only_scans_mine(self):
        from app.engine import Engine
        e = Engine()
        e.broker = SimBroker(seed=5, tick_interval=0.05); e.broker.connect(); e.source = "sim"
        time.sleep(3)
        self.assertEqual(len(e.scanner.universe), 1)
        self.assertTrue(e.set_watch("GBPUSD_otc", True))
        self.assertFalse(e.set_watch("NOEXISTE", True))
        time.sleep(3)
        self.assertIn("GBPUSD_otc", e.scanner.universe)
        e.settings.update({"scan_mode": "all"}); time.sleep(3)
        self.assertGreater(len(e.scanner.universe), 3)
        e.broker.disconnect()

    def test_po_login_errors(self):
        from app import po_login
        class R:
            def __init__(s, url, text, code=200): s.url, s.text, s.status_code = url, text, code
        class S:
            def __init__(s, landing): s.headers = {}; s.cookies = []; s.landing = landing
            def get(s, url, **k): return R(url if "cabinet" not in url else s.landing, '<input type="password" name="password">')
            def post(s, url, **k): return R(url, "ok")
        real = po_login.requests.Session
        try:
            po_login.requests.Session = lambda: S("https://pocketoption.com/en/login/")
            with self.assertRaises(po_login.LoginError) as c:
                po_login.fetch_session("a@b.c", "x")
            self.assertIn("No se pudo iniciar sesión", str(c.exception))
            with self.assertRaises(po_login.LoginError):
                po_login.fetch_session("", "")
        finally:
            po_login.requests.Session = real
        from app.engine import Engine
        ok, msg = Engine().login_connect("", "")
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main(verbosity=2)
