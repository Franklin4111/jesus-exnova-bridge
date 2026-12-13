
"""Escáner de mercados: analiza únicamente el activo elegido por el usuario."""
from __future__ import annotations

import logging
import threading
import time
from typing import Dict, List, Optional

from . import brain
from .settings import bar_for

log = logging.getLogger("nexus.scanner")


class Scanner:
    def __init__(self, engine):
        self.e = engine
        self.results: Dict[str, dict] = {}
        self.bars_cache: Dict[str, dict] = {}
        self.universe: List[str] = []
        self._rr = 0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._sig = None
        self.shadow_pending: List[dict] = []
        self.shadow = {"n": 0, "wins": 0}
        self._shadow_last: Dict[str, int] = {}

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="scanner", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def reset(self):
        self.results.clear()
        self.bars_cache.clear()
        self.universe = []
        self.shadow_pending.clear()
        self.shadow = {"n": 0, "wins": 0}
        self._shadow_last.clear()

    # ------------------------------------------------------------------
    def _loop(self):
        while not self._stop.is_set():
            t0 = time.time()
            try:
                self._tick()
            except Exception:
                log.exception("scanner tick")
            self._stop.wait(max(0.2, 1.0 - (time.time() - t0)))

    def _universe(self, assets: dict) -> List[str]:
        s = self.e.settings
        candidates = [
            (sym, info) for sym, info in assets.items()
            if info.get("available")
            and info.get("payout", 0) * 100 >= s.min_payout
            and (s.include_otc or not sym.endswith("_otc"))
        ]

        # La lista conserva los mercados disponibles para poder elegirlos.
        # No se analizan todos: el análisis se hace únicamente más abajo
        # sobre s.selected.
        candidates.sort(key=lambda item: -item[1].get("payout", 0))
        universe = [sym for sym, _ in candidates]

        # Si el usuario eligió un activo disponible que no cumple el filtro,
        # lo mantenemos en la lista para no perder su selección.
        if (s.selected and s.selected in assets
                and assets[s.selected].get("available")
                and s.selected not in universe):
            universe.append(s.selected)

        return universe

    def _tick(self):
        broker = self.e.broker
        if not broker or not broker.connected():
            return

        s = self.e.settings
        sig = (s.expiry, s.min_edge)
        if sig != self._sig:
            self._sig = sig
            self.results.clear()

        assets = broker.assets()
        self.universe = self._universe(assets)

        # Si el mercado seleccionado dejó de estar disponible, escoger
        # el primero disponible. No se cambia mientras siga disponible.
        if (not s.selected or s.selected not in assets
                or not assets[s.selected].get("available")):
            s.selected = self.universe[0] if self.universe else None

        # Suscribirse únicamente al mercado seleccionado.
        if s.selected:
            broker.subscribe(s.selected)

        # Los demás mercados permanecen en la lista desplegable, pero
        # no reciben análisis ni señales hasta que el usuario los elija.
        for asset in self.universe:
            if asset == s.selected:
                continue

            info = assets.get(asset) or {}
            self.results[asset] = {
                "ok": False,
                "reason": "No seleccionado; elige este mercado para analizarlo",
                "asset": asset,
                "name": info.get("name", asset),
                "payout": float(info.get("payout") or 0),
                "direction": "WAIT",
                "p_up": None,
                "ev": None,
                "grade": None,
                "regime": "elige para analizar",
                "ts": time.time(),
            }

        if s.selected:
            self._analyze(s.selected, assets.get(s.selected) or {})

        self._shadow_eval()

    def _analyze(self, asset: str, info: dict):
        s = self.e.settings
        bar, horizon = bar_for(s.expiry)

        bars = self.e.broker.bars(asset, bar, 400, closed_only=True)
        if not bars or len(bars["c"]) == 0:
            self.results[asset] = {
                "ok": False,
                "reason": "Sin datos todavía",
                "asset": asset,
                "name": info.get("name", asset),
                "payout": float(info.get("payout") or 0),
                "direction": "WAIT",
                "p_up": None,
                "ev": None,
                "grade": None,
                "regime": "esperando datos",
                "ts": time.time(),
            }
            return

        self.bars_cache[asset] = bars
        key = (int(bars["t"][-1]), bar, horizon, s.min_edge)
        previous = self.results.get(asset)

        if previous and previous.get("_key") == key and previous.get("ok"):
            previous["ts"] = time.time()
            return

        payout = float(info.get("payout") or 0.85)
        result = brain.analyze(bars, payout, horizon, s.min_edge)
        result.update(
            asset=asset,
            name=info.get("name", asset),
            payout=payout,
            bar=bar,
            expiry=s.expiry,
            ts=time.time(),
            _key=key,
        )
        self.results[asset] = result
        self._shadow_record(result)

    # ------------------------------------------------------------------
    # Marcador de señales
    def _shadow_record(self, result: dict):
        if not result.get("ok") or result.get("direction") == "WAIT":
            return

        asset = result["asset"]
        key = result["bar_key"]

        if self._shadow_last.get(asset) == key:
            return

        if (self._shadow_last.get(asset, 0)
                and time.time() - self._shadow_last.get(asset + "_ts", 0) < result["expiry"]):
            return

        price = self.e.broker.price(asset)
        if price is None:
            return

        self._shadow_last[asset] = key
        self._shadow_last[asset + "_ts"] = time.time()
        self.shadow_pending.append({
            "asset": asset,
            "dir": result["direction"],
            "open": price,
            "due": time.time() + result["expiry"],
        })

    def _shadow_eval(self):
        now = time.time()
        keep = []

        for pending in self.shadow_pending:
            if now < pending["due"]:
                keep.append(pending)
                continue

            price = self.e.broker.price(pending["asset"])
            if price is None or price == pending["open"]:
                continue

            win = (price > pending["open"]) == (pending["dir"] == "CALL")
            self.shadow["n"] += 1
            self.shadow["wins"] += int(win)

        self.shadow_pending = keep[-200:]

    # ------------------------------------------------------------------
    def best(self, max_age: float) -> Optional[dict]:
        now = time.time()
        candidates = [
            result for result in self.results.values()
            if result.get("ok")
            and result.get("direction") in ("CALL", "PUT")
            and now - result["ts"] <= max_age
        ]
        candidates.sort(key=lambda result: -result["ev"])
        return candidates[0] if candidates else None

    def ranking(self) -> List[dict]:
        output = []

        for asset in self.universe:
            result = self.results.get(asset)
            if not result:
                continue

            output.append({
                "asset": asset,
                "name": result.get("name", asset),
                "payout": round(result.get("payout", 0) * 100),
                "ok": result.get("ok", False),
                "p_up": result.get("p_up"),
                "direction": result.get("direction", "WAIT"),
                "ev": result.get("ev"),
                "grade": result.get("grade"),
                "regime": result.get("regime"),
                "price": self.e.broker.price(asset),
            })

        output.sort(
            key=lambda item: -(item["ev"] if item["ev"] is not None else -9)
        )
        return output
