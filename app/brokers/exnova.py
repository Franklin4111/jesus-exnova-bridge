"""Adaptador de la librería exnovaapi (login con email + contraseña, sin SSID).

* Expiraciones < 60 s  -> opciones BLITZ (5, 10, 15, 30 s)
* Expiraciones >= 60 s -> opciones TURBO / BINARIAS (1, 2, 3, 5 min)
* Todo lo que puede bloquear (la librería espera respuestas del servidor) corre con tiempo límite
  y el saldo / lista de mercados se refrescan en un hilo aparte, para que la app nunca se congele.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Callable, Dict, Optional

import numpy as np

from .base import Broker, ticks_to_bars

log = logging.getLogger("jtp.exnova")

_FIAT = {"USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD", "NOK", "SEK", "TRY", "RUB",
         "MXN", "ZAR", "SGD", "HKD", "PLN", "CNH", "BRL", "INR", "DKK", "HUF", "CZK"}
_CRYPTO = ("BTC", "ETH", "LTC", "XRP", "DASH", "BCH", "EOS", "TRX", "ADA", "DOGE", "SOL", "BNB",
           "DOT", "AVAX", "MATIC", "LINK", "XLM", "SHIB", "TON", "ATOM")


def category_of(name: str) -> str:
    n = name.upper()
    if n.endswith("-OTC"):
        return "otc"
    base = n.split("-")[0]
    if ":" in base:
        return "stocks"
    if base.startswith(_CRYPTO) and base.endswith(("USD", "USDT", "EUR")):
        return "crypto"
    if len(base) == 6 and base[:3] in _FIAT and base[3:] in _FIAT:
        return "forex"
    if base.startswith(("XAU", "XAG", "USOUSD", "UKOUSD", "GOLD", "SILVER")):
        return "commodities"
    return "stocks" if base.isalpha() and len(base) <= 6 else "other"


def _timed(fn, timeout: float, *a, **k):
    """Ejecuta fn con tiempo límite (la librería puede quedarse esperando al servidor)."""
    box: dict = {}

    def run():
        try:
            box["r"] = fn(*a, **k)
        except Exception as e:  # noqa: BLE001
            box["e"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"{getattr(fn, '__name__', 'llamada')} tardó más de {timeout:g}s")
    if "e" in box:
        raise box["e"]
    return box.get("r")


def _friendly(reason) -> str:
    """Convierte la respuesta de error de Exnova en un mensaje legible."""
    if reason is None:
        return "No se pudo conectar con Exnova"
    txt = str(reason)
    try:
        d = json.loads(txt)
        if isinstance(d, dict):
            msg = d.get("message") or d.get("error") or d.get("code") or txt
            if str(d.get("code")) in ("invalid_credentials", "unauthorized", "forbidden"):
                return "Email o contraseña de Exnova incorrectos"
            return str(msg)
    except Exception:
        pass
    low = txt.lower()
    if "invalid" in low and ("credential" in low or "password" in low):
        return "Email o contraseña de Exnova incorrectos"
    return txt[:300]


class ExnovaBroker(Broker):
    kind = "exnova"

    def __init__(self, email: str, password: str, practice: bool = True):
        self.email, self.password = email, password
        self.is_demo = practice
        self.api = None
        self.last_error: Optional[str] = None
        self._hlock = threading.Lock()      # velas: la librería usa un único "slot" de respuesta
        self._tlock = threading.Lock()      # compras
        self._subscribed: set = set()
        self._cache: Dict[tuple, tuple] = {}
        self._assets: Dict[str, dict] = {}   # name -> {tipo: {open, payout}}
        self._balance: Optional[float] = None
        self.currency = "$"
        self._alive = False
        self._bg: Optional[threading.Thread] = None
        self._bg_stop = threading.Event()
        self._last_assets_at = 0.0
        self._down_since: Optional[float] = None
        self._fail: Dict[tuple, float] = {}

    # ------------------------------------------------------------------ conexión
    def connect(self, sms_code: Optional[str] = None):
        try:
            from exnovaapi.stable_api import Exnova
        except Exception as e:  # noqa: BLE001
            return False, f"No pude importar exnovaapi: {e}"
        try:
            if self.api is None:
                self.api = Exnova(self.email, self.password)
            ok, reason = _timed(self.api.connect, 75, sms_code) if sms_code else _timed(self.api.connect, 75)
            if not ok:
                if reason == "2FA":
                    return False, "2FA"
                return False, _friendly(reason)
            return self._after_connect()
        except TimeoutError:
            return False, "Exnova tardó demasiado en responder. Intenta de nuevo."
        except Exception as e:  # noqa: BLE001
            log.exception("connect")
            return False, _friendly(e)

    def _after_connect(self):
        want = "PRACTICE" if self.is_demo else "REAL"
        _timed(self.api.change_balance, 20, want)
        # Seguridad: verifica que la cuenta activa sea la que pediste
        try:
            mode = _timed(self.api.get_balance_mode, 20)
        except Exception:  # noqa: BLE001
            mode = None
        if mode and mode != want:
            self.disconnect()
            return False, f"Exnova abrió una cuenta {mode} y pediste {want}. Operación cancelada por seguridad."
        try:
            _timed(self.api.get_ALL_Binary_ACTIVES_OPCODE, 40)
        except Exception:  # noqa: BLE001
            log.warning("No pude cargar los códigos de activos todavía", exc_info=True)
        self._load_assets()
        self._load_balance()
        try:
            self.currency = _timed(self.api.get_currency, 10) or "$"
        except Exception:  # noqa: BLE001
            pass
        self._alive = True
        self._down_since = None
        if not self._bg or not self._bg.is_alive():
            self._bg_stop.clear()
            self._bg = threading.Thread(target=self._bg_loop, name="exnova-bg", daemon=True)
            self._bg.start()
        return True, None

    def disconnect(self):
        self._alive = False
        self._bg_stop.set()
        try:
            if self.api:
                self.api.api.close()
        except Exception:  # noqa: BLE001
            pass

    def connected(self):
        try:
            return bool(self._alive and self.api and self.api.check_connect())
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------ hilo de fondo
    def _bg_loop(self):
        n = 0
        while not self._bg_stop.wait(3.0):
            n += 1
            try:
                if not self.connected():
                    self._try_reconnect()
                    continue
                self._load_balance()
                if time.time() - self._last_assets_at > 30 and self.connected():
                    self._load_assets()
            except Exception:  # noqa: BLE001
                log.exception("bg loop")

    def _try_reconnect(self):
        now = time.time()
        if self._down_since is None:
            self._down_since = now
        if now - self._down_since < 6:
            return
        log.warning("Conexión con Exnova caída; reintentando…")
        try:
            ok, reason = _timed(self.api.connect, 75)
            if ok:
                _timed(self.api.change_balance, 20, "PRACTICE" if self.is_demo else "REAL")
                self._subscribed.clear()
                self._down_since = None
                self._alive = True
                log.info("Reconectado a Exnova")
            else:
                self._down_since = now + 20      # espera un poco antes del próximo intento
        except Exception:  # noqa: BLE001
            self._down_since = now + 20

    # ------------------------------------------------------------------ saldo
    def _load_balance(self):
        try:
            v = _timed(self.api.get_balance, 10)
            if v is not None:
                self._balance = float(v)
        except Exception:  # noqa: BLE001
            pass

    def balance(self):
        return self._balance

    def refresh_balance(self):
        threading.Thread(target=self._load_balance, daemon=True).start()

    def server_time(self):
        try:
            return float(self.api.get_server_timestamp())
        except Exception:  # noqa: BLE001
            return time.time()

    # ------------------------------------------------------------------ mercados
    def _load_assets(self):
        try:
            init = _timed(self.api.get_all_init_v2, 35)
        except Exception:  # noqa: BLE001
            log.warning("No pude leer la lista de mercados", exc_info=True)
            return
        if not init:
            return
        now = self.server_time()
        table: Dict[str, dict] = {}
        for opt in ("blitz", "turbo", "binary"):
            acts = (init.get(opt) or {}).get("actives") or {}
            for aid, act in acts.items():
                try:
                    name = str(act.get("name", aid)).split(".", 1)[-1]
                    if name.endswith("-op"):
                        name = name[:-3]
                    enabled = bool(act.get("enabled")) and not bool(act.get("is_suspended"))
                    sched = act.get("schedule")
                    if enabled and isinstance(sched, list) and sched:
                        enabled = any(
                            (isinstance(x, (list, tuple)) and len(x) >= 2 and x[0] <= now <= x[1])
                            or (isinstance(x, dict) and x.get("open", 0) <= now <= x.get("close", 0))
                            for x in sched)
                    comm = act["option"]["profit"]["commission"]
                    payout = (100.0 - float(comm)) / 100.0 if comm is not None and comm < 100 else 0.0
                    table.setdefault(name, {})[opt] = {"open": enabled, "payout": payout}
                except Exception:  # noqa: BLE001
                    continue
        if table:
            self._assets = table
            self._last_assets_at = time.time()

    def assets(self, expiry: Optional[int] = None):
        order = ("blitz",) if (expiry or 60) < 60 else ("turbo", "binary")
        out = {}
        for name, kinds in self._assets.items():
            pick = next((k for k in order if k in kinds), None)
            if not pick:
                continue
            k = kinds[pick]
            out[name] = {
                "name": name.replace("-OTC", " OTC"),
                "payout": k["payout"], "available": k["open"] and k["payout"] > 0,
                "category": category_of(name), "kind": pick,
            }
        return out

    # ------------------------------------------------------------------ precios
    def subscribe(self, asset):
        if asset in self._subscribed:
            return
        self._subscribed.add(asset)          # se marca antes: si falla no se reintenta en bucle
        try:
            with self._hlock:
                _timed(self.api.start_candles_stream, 20, asset, 1, 60)
        except Exception:  # noqa: BLE001
            log.warning("subscribe %s falló", asset, exc_info=True)

    def ticks(self, asset, limit=200):
        try:
            d = self.api.get_realtime_candles(asset, 1)
            if not d:
                return []
            rows = sorted((float(k), float(v["close"])) for k, v in dict(d).items() if "close" in v)
            return rows[-limit:]
        except Exception:  # noqa: BLE001
            return []

    def price(self, asset):
        t = self.ticks(asset, 1)
        if t:
            return t[-1][1]
        c = self._cache.get((asset, 60))
        return float(c[1][-1]["close"]) if c and c[1] else None

    def bars(self, asset, bar, count=400, closed_only=True):
        key = (asset, bar)
        now = time.time()
        cached = self._cache.get(key)
        ttl = max(1.5, min(bar, 15))
        if cached and now - cached[0] < ttl:
            candles = cached[1]
        elif now - self._fail.get(key, 0) < 4:      # falló hace poco: no martillar al servidor
            candles = cached[1] if cached else None
        else:
            candles = None
            try:
                with self._hlock:
                    candles = _timed(self.api.get_candles, 14, asset, bar, count, int(self.server_time()))
            except Exception:  # noqa: BLE001
                log.debug("historial %s falló", asset, exc_info=True)
            if candles:
                self._cache[key] = (now, candles)
                self._fail.pop(key, None)
            else:
                self._fail[key] = now
                candles = cached[1] if cached else None
        out = self._to_bars(candles, bar, closed_only) if candles else None
        if out is None:
            out = ticks_to_bars(self.ticks(asset, 5000), bar, closed_only)
        if out is None:
            return None
        return {k: v[-count:] for k, v in out.items()}

    def _to_bars(self, candles, bar, closed_only):
        rows = []
        for c in candles:
            try:
                rows.append((float(c["from"]), float(c["open"]), float(c.get("max", c.get("high"))),
                             float(c.get("min", c.get("low"))), float(c["close"])))
            except Exception:  # noqa: BLE001
                continue
        if not rows:
            return None
        rows.sort()
        if closed_only and rows[-1][0] + bar > self.server_time():
            rows = rows[:-1]
        if not rows:
            return None
        arr = np.asarray(rows, dtype=float)
        return {"t": arr[:, 0], "o": arr[:, 1], "h": arr[:, 2], "l": arr[:, 3], "c": arr[:, 4]}

    # ------------------------------------------------------------------ operar
    def buy(self, amount, asset, direction, expiry, on_result: Callable):
        self.last_error = None
        d = direction.lower()
        kind = (self.assets(expiry).get(asset) or {}).get("kind")
        payout = (self.assets(expiry).get(asset) or {}).get("payout", 0.85)
        open_px = self.price(asset)
        try:
            with self._tlock:
                if expiry < 60:
                    ok, oid = _timed(self.api.buy_blitz, 15, asset, amount, d, expiry)
                else:
                    ok, oid = _timed(self.api.buy, 15, amount, asset, d, max(1, round(expiry / 60)))
        except Exception as e:  # noqa: BLE001
            self.last_error = _friendly(e)
            log.exception("buy")
            return None
        if not ok or not oid:
            self.last_error = str(oid) if isinstance(oid, str) else "Exnova rechazó la orden"
            return None
        opened = time.time()
        threading.Thread(target=self._watch, name="exnova-result", daemon=True,
                         args=(oid, amount, payout, asset, d, open_px, expiry, opened, on_result)).start()
        return {"id": oid, "open_price": open_px, "kind": kind}

    def _watch(self, oid, amount, payout, asset, d, open_px, expiry, opened, on_result):
        res = None
        try:
            win, profit = self.api.check_win_v4(oid, timeout=expiry + 40)
            if win == "win":
                res = {"win": True, "tie": False, "profit": float(profit)}
            elif win == "loose":
                res = {"win": False, "tie": False, "profit": float(profit)}
            elif win == "equal":
                res = {"win": None, "tie": True, "profit": 0.0}
        except Exception:  # noqa: BLE001
            log.exception("check_win")
        if res is None:                      # respaldo: compara precios (se marca como estimado)
            close_t = opened + expiry
            px = None
            for ts, p in self.ticks(asset, 400):
                if ts <= close_t + 1:
                    px = p
            if px is not None and open_px is not None:
                if px == open_px:
                    res = {"win": None, "tie": True, "profit": 0.0}
                else:
                    up = px > open_px
                    w = up == (d == "call")
                    res = {"win": w, "tie": False, "profit": amount * payout if w else -amount}
                res["estimated"] = True
        if res is None:
            return
        self.refresh_balance()
        try:
            on_result(res)
        except Exception:  # noqa: BLE001
            log.exception("on_result")
