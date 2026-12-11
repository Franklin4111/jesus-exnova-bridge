"""Adaptador de la librería PocketOptionApi (PocketOption v2.0, síncrona).

Se importa de forma perezosa para que la app arranque en modo simulador aunque la librería
no esté instalada.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Callable, Dict, Optional

from .. import config
from .base import Broker, candles_to_bars, ticks_to_bars

log = logging.getLogger("nexus.pocket")


def parse_is_demo(ssid: str) -> Optional[bool]:
    m = re.search(r'"isDemo"\s*:\s*(\d)', ssid or "")
    if not m:
        return None
    return m.group(1) == "1"


def parse_deal(deal: dict, amount: float, payout: float) -> dict:
    """Convierte el 'deal' cerrado del servidor en {win, tie, profit}."""
    profit = None
    for key in ("profit", "profitAmount"):
        if key in deal and deal[key] is not None:
            try:
                profit = float(deal[key])
                break
            except (TypeError, ValueError):
                pass
    if profit is not None and profit > 0:
        # algunos servidores devuelven el retorno total en vez del neto
        net = profit - amount if profit >= amount * (1 + payout) - 1e-6 else profit
        return {"win": True, "tie": False, "profit": float(net)}
    open_p, close_p = deal.get("openPrice"), deal.get("closePrice")
    try:
        if open_p is not None and close_p is not None and float(open_p) == float(close_p):
            return {"win": None, "tie": True, "profit": 0.0}
    except (TypeError, ValueError):
        pass
    if profit is not None and profit < 0:
        return {"win": False, "tie": False, "profit": float(profit)}
    return {"win": False, "tie": False, "profit": -float(amount)}


class PocketBroker(Broker):
    kind = "pocket"

    def __init__(self, ssid: str):
        self.ssid = ssid
        self.api = None
        d = parse_is_demo(ssid)
        self.is_demo = True if d is None else d
        self._hlock = threading.Lock()       # la librería guarda history_data en un único slot
        self._subscribed: set = set()
        self._cache: Dict[tuple, tuple] = {}

    # ---- conexión
    def connect(self):
        try:
            from pocketoptionapi.stable_api import PocketOption
        except Exception as e:  # librería o dependencias ausentes
            return False, f"No pude importar pocketoptionapi: {e}"
        try:
            self.api = PocketOption(self.ssid)
            ok, err = self.api.connect()
            if not ok:
                return False, str(err or "No se pudo conectar")
            t0 = time.time()
            while not (self.api.check_connect() and self.api.is_time_synced()):
                if time.time() - t0 > 30:
                    return False, "Tiempo agotado sincronizando con el servidor"
                time.sleep(0.2)
            return True, None
        except Exception as e:
            log.exception("connect")
            return False, str(e)

    def disconnect(self):
        try:
            if self.api:
                self.api.disconnect_websocket()
        except Exception:
            pass
        self.api = None

    def connected(self):
        try:
            return bool(self.api and self.api.check_connect())
        except Exception:
            return False

    # ---- datos
    def balance(self):
        try:
            return self.api.get_balance()
        except Exception:
            return None

    def server_time(self):
        try:
            return float(self.api.get_server_timestamp())
        except Exception:
            return time.time()

    def assets(self):
        try:
            raw = self.api.get_assets()
        except Exception:
            return {}
        out = {}
        for sym, info in raw.items():
            try:
                pay = info.get("payout")
                out[sym] = {
                    "name": info.get("name") or sym,
                    "payout": (float(pay) / 100.0) if pay else 0.0,
                    "available": bool(info.get("is_available")),
                    "category": info.get("category") or "",
                }
            except Exception:
                continue
        return out

    def subscribe(self, asset):
        if asset in self._subscribed:
            return
        try:
            if self.api.subscribe(asset, 60):
                self._subscribed.add(asset)
        except Exception:
            log.exception("subscribe %s", asset)

    def ticks(self, asset, limit=200):
        try:
            return [(float(t), float(p)) for t, p in self.api.get_realtime_ticks(asset, limit)]
        except Exception:
            return []

    def price(self, asset):
        t = self.ticks(asset, 1)
        return t[-1][1] if t else None

    def bars(self, asset, bar, count=400, closed_only=True):
        key = (asset, bar)
        now = time.time()
        cached = self._cache.get(key)
        ttl = max(2.0, min(bar, 20))
        if cached and now - cached[0] < ttl:
            candles = cached[1]
        else:
            candles = None
            try:
                with self._hlock:
                    candles = self.api.get_historical_candles(
                        asset, bar, offset=config.HIST_OFFSET, count_request=config.HIST_PAGES)
            except Exception:
                log.exception("history %s", asset)
            if candles:
                self._cache[key] = (now, candles)
            elif cached:
                candles = cached[1]
        native_now = None
        try:
            native_now = float(self.api.api.time_sync.get_server_native_time())
        except Exception:
            pass
        out = candles_to_bars(candles, bar, closed_only, native_now) if candles else None
        if out is None:  # respaldo: construir desde ticks en vivo
            out = ticks_to_bars(self.ticks(asset, 5000), bar, closed_only)
        if out is None:
            return None
        return {k: v[-count:] for k, v in out.items()}

    # ---- operar
    def buy(self, amount, asset, direction, expiry, on_result: Callable):
        try:
            order, ok = self.api.buy(amount=amount, active=asset, direction=direction.lower(), expiration=expiry)
        except Exception:
            log.exception("buy")
            return None
        if not ok or not order or not order.get("id"):
            return None
        oid = str(order["id"])
        payout = (self.assets().get(asset) or {}).get("payout", 0.85)

        done = threading.Event()

        def _cb(deal):
            if done.is_set():
                return
            done.set()
            try:
                on_result(parse_deal(deal, amount, payout))
            except Exception:
                log.exception("on_result")

        self.api.check_win(oid, callback=_cb)
        return {"id": oid, "open_price": order.get("openPrice")}
