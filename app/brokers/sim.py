"""Simulador de mercado (paseo aleatorio) para probar la app sin conectar nada.

A propósito NO tiene patrones explotables: si el cerebro muestra ~50% fuera de muestra,
está diciendo la verdad.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from .base import Broker, ticks_to_bars

# (símbolo, nombre, precio inicial, volatilidad por tick, payout)
_ASSETS = [
    ("EURUSD-OTC", "EUR/USD OTC", 1.0850, 0.000045, 0.92),
    ("GBPUSD-OTC", "GBP/USD OTC", 1.2710, 0.000055, 0.91),
    ("USDJPY-OTC", "USD/JPY OTC", 151.40, 0.0000500, 0.90),
    ("AUDCAD-OTC", "AUD/CAD OTC", 0.9040, 0.000050, 0.89),
    ("EURJPY-OTC", "EUR/JPY OTC", 164.20, 0.0000600, 0.88),
    ("USDCHF-OTC", "USD/CHF OTC", 0.8830, 0.000045, 0.87),
    ("NZDUSD-OTC", "NZD/USD OTC", 0.6120, 0.000060, 0.86),
    ("EURGBP-OTC", "EUR/GBP OTC", 0.8540, 0.000040, 0.85),
    ("BTCUSD-OTC", "Bitcoin OTC", 67200.0, 0.000150, 0.84),
    ("GOLD-OTC", "Oro OTC", 2310.0, 0.000090, 0.83),
    ("EURUSD", "EUR/USD", 1.0852, 0.000035, 0.80),
    ("GBPJPY", "GBP/JPY", 192.30, 0.000070, 0.78),
]

HISTORY_SECONDS = 4 * 3600


class SimBroker(Broker):
    kind = "sim"
    is_demo = True

    def __init__(self, seed: Optional[int] = None, start_balance: float = 1000.0, tick_interval: float = 1.0):
        self.rng = np.random.default_rng(seed)
        self.tick_interval = tick_interval
        self._lock = threading.RLock()
        self._ticks: Dict[str, deque] = {}
        self._orders: Dict[str, dict] = {}
        self._balance = start_balance
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._vol: Dict[str, float] = {}

    # ---- conexión
    def connect(self):
        now = time.time()
        n = HISTORY_SECONDS
        for sym, _, p0, sig, _ in _ASSETS:
            lv = np.zeros(n)
            for i in range(1, n):
                lv[i] = 0.995 * lv[i - 1] + 0.05 * self.rng.normal()
            rets = sig * np.exp(0.4 * lv) * self.rng.normal(size=n)
            prices = p0 * np.exp(np.cumsum(rets))
            ts = now - n + np.arange(1, n + 1)
            dq = deque(maxlen=n + 4000)
            dq.extend(zip(ts.tolist(), prices.tolist()))
            self._ticks[sym] = dq
            self._vol[sym] = float(lv[-1])
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="sim-feed", daemon=True)
        self._thread.start()
        return True, None

    def disconnect(self):
        self._running = False

    def connected(self):
        return self._running

    # ---- feed
    def _loop(self):
        nxt = time.time()
        while self._running:
            nxt += self.tick_interval
            now = time.time()
            with self._lock:
                for sym, _, _, sig, _ in _ASSETS:
                    dq = self._ticks[sym]
                    self._vol[sym] = 0.995 * self._vol[sym] + 0.05 * self.rng.normal()
                    r = sig * float(np.exp(0.4 * self._vol[sym])) * self.rng.normal()
                    dq.append((now, dq[-1][1] * float(np.exp(r))))
                self._resolve(now)
            time.sleep(max(0.0, nxt - time.time()))

    def _resolve(self, now: float):
        for oid, o in list(self._orders.items()):
            if o["closed"] or now < o["expires"]:
                continue
            close = self._ticks[o["asset"]][-1][1]
            o["closed"] = True
            up = close > o["open_price"]
            down = close < o["open_price"]
            tie = not up and not down
            win = (up and o["dir"] == "call") or (down and o["dir"] == "put")
            if tie:
                profit = 0.0
            elif win:
                profit = o["amount"] * o["payout"]
            else:
                profit = -o["amount"]
            self._balance += profit  # el saldo solo refleja ganancia/pérdida neta al cerrar
            res = {"win": None if tie else bool(win), "tie": bool(tie), "profit": float(profit),
                   "close_price": close}
            cb = o["cb"]
            self._orders.pop(oid, None)
            if cb:
                threading.Thread(target=cb, args=(res,), daemon=True).start()

    # ---- datos
    def balance(self):
        return round(self._balance, 2)

    def assets(self, expiry=None):
        def cat(s):
            if s.endswith("-OTC"):
                return "otc"
            return "crypto" if "BTC" in s else "forex"
        return {s: {"name": nm, "payout": pay, "available": True, "category": cat(s)}
                for s, nm, _, _, pay in _ASSETS}

    def price(self, asset):
        with self._lock:
            dq = self._ticks.get(asset)
            return dq[-1][1] if dq else None

    def ticks(self, asset, limit=200):
        with self._lock:
            dq = self._ticks.get(asset)
            return list(dq)[-limit:] if dq else []

    def bars(self, asset, bar, count=400, closed_only=True):
        with self._lock:
            dq = self._ticks.get(asset)
            if not dq:
                return None
            # solo los ticks necesarios (+margen)
            need = int((count + 3) * bar / self.tick_interval) + 5
            data = list(dq)[-need:]
        out = ticks_to_bars(data, bar, closed_only=closed_only)
        if out is None:
            return None
        return {k: v[-count:] for k, v in out.items()}

    # ---- operar
    def buy(self, amount, asset, direction, expiry, on_result: Callable):
        with self._lock:
            if amount > self._balance or asset not in self._ticks:
                return None
            oid = uuid.uuid4().hex[:10]
            info = self.assets()[asset]
            self._orders[oid] = {
                "id": oid, "asset": asset, "dir": direction.lower(), "amount": amount,
                "open_price": self._ticks[asset][-1][1], "payout": info["payout"],
                "expires": time.time() + expiry, "closed": False, "cb": on_result,
            }
            return {"id": oid, "open_price": self._ticks[asset][-1][1]}
