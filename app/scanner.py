"""Escáner de mercados: analiza el universo de activos y mantiene un ranking por valor esperado."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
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
        self._sig = None  # (expiry, min_edge) para invalidar caché
        # marcador en vivo: ¿acertaron las señales? (sin dinero)
        self.shadow_pending: List[dict] = []
        self.shadow = {"n": 0, "wins": 0}
        self._shadow_last: Dict[str, int] = {}
        self.dir_hist: Dict[str, deque] = {}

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
        self.dir_hist.clear()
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
        if s.scan_mode == "mine":
            uni = [a for a in s.watchlist if a in assets and assets[a].get("available")]
            if s.selected and s.selected in assets and s.selected not in uni:
                uni.insert(0, s.selected)
            return uni[:10]
        cand = [(sym, i) for sym, i in assets.items()
                if i.get("available") and i.get("payout", 0) * 100 >= s.min_payout
                and (s.include_otc or not sym.endswith("_otc"))]
        cand.sort(key=lambda x: -x[1]["payout"])
        uni = [c[0] for c in cand[: s.universe]]
        if s.selected and s.selected in assets and s.selected not in uni:
            uni.append(s.selected)
        return uni

    def _tick(self):
        b = self.e.broker
        if not b or not b.connected():
            return
        s = self.e.settings
        sig = (s.expiry, s.min_edge, s.selectivity)
        if sig != self._sig:
            self._sig = sig
            self.results.clear()
        assets = b.assets()
        if (not s.selected or s.selected not in assets) and assets:
            ok_assets = [(a, i) for a, i in assets.items() if i.get("available")]
            ok_assets.sort(key=lambda x: -x[1].get("payout", 0))
            s.selected = ok_assets[0][0] if ok_assets else None
        self.universe = self._universe(assets)
        for a in self.universe:
            b.subscribe(a)
        todo = []
        if s.selected:
            todo.append(s.selected)
        if self.universe:
            self._rr = (self._rr + 1) % len(self.universe)
            other = self.universe[self._rr]
            if other not in todo:
                todo.append(other)
        for a in todo:
            self._analyze(a, assets.get(a) or {})
        self._shadow_eval()

    def _analyze(self, asset: str, info: dict):
        s = self.e.settings
        bar, horizon = bar_for(s.expiry)
        bars = self.e.broker.bars(asset, bar, 400, closed_only=True)
        if not bars or len(bars["c"]) == 0:
            self.results[asset] = {"ok": False, "reason": "Sin datos todavía", "asset": asset, "ts": time.time()}
            return
        self.bars_cache[asset] = bars
        key = (int(bars["t"][-1]), bar, horizon, s.min_edge)
        prev = self.results.get(asset)
        if prev and prev.get("_key") == key and prev.get("ok"):
            prev["ts"] = time.time()   # misma vela: el análisis sigue vigente
            return
        payout = float(info.get("payout") or 0.85)
        res = brain.analyze(bars, payout, horizon, s.min_edge)
        res.update(asset=asset, name=info.get("name", asset), payout=payout, bar=bar,
                   expiry=s.expiry, ts=time.time(), _key=key)
        if res.get("ok"):
            h = self.dir_hist.setdefault(asset, deque(maxlen=6))
            if not h or h[-1][0] != res["bar_key"]:
                h.append((res["bar_key"], res["direction"]))
            res["gate"] = self._gate(res, h)
        self.results[asset] = res
        self._shadow_record(res)

    LEVELS = {
        "normal":   {"p": 0.0,  "z": -9.0, "calm": False, "persist": 1},
        "estricta": {"p": 0.56, "z": 1.0,  "calm": True,  "persist": 2},
        "ultra":    {"p": 0.60, "z": 2.0,  "calm": True,  "persist": 3},
    }

    def _gate(self, res: dict, hist) -> dict:
        """¿Conviene operar ahora? Devuelve go + los motivos por los que NO."""
        lvl = self.e.settings.selectivity
        c = self.LEVELS.get(lvl, self.LEVELS["estricta"])
        why = []
        if res["direction"] == "WAIT":
            why.append("Sin ventaja suficiente sobre el payout")
        if res["p_win"] < c["p"]:
            why.append(f"Probabilidad {res['p_win']*100:.0f}% (pide {c['p']*100:.0f}%)")
        if res["oos_z"] < c["z"]:
            why.append("El modelo no está validado en este activo")
        if c["calm"] and res["regime"] == "Volátil":
            why.append("Mercado muy volátil")
        run = 0
        for _, d in reversed(hist):
            if d == res["direction"] and d != "WAIT":
                run += 1
            else:
                break
        if res["direction"] != "WAIT" and run < c["persist"]:
            why.append(f"Señal aún inestable ({run}/{c['persist']} velas seguidas)")
        return {"go": not why, "level": lvl, "why": why[:3]}

    # ------------------------------------------------------------------ marcador en vivo
    def _shadow_record(self, res: dict):
        if not res.get("ok") or res.get("direction") == "WAIT":
            return
        a, k = res["asset"], res["bar_key"]
        if self._shadow_last.get(a) == k:
            return
        # una señal por activo y por ventana de expiración
        if self._shadow_last.get(a, 0) and time.time() - self._shadow_last.get(a + "_ts", 0) < res["expiry"]:
            return
        px = self.e.broker.price(a)
        if px is None:
            return
        self._shadow_last[a] = k
        self._shadow_last[a + "_ts"] = time.time()
        self.shadow_pending.append({"asset": a, "dir": res["direction"], "open": px,
                                    "due": time.time() + res["expiry"]})

    def _shadow_eval(self):
        now = time.time()
        keep = []
        for p in self.shadow_pending:
            if now < p["due"]:
                keep.append(p)
                continue
            px = self.e.broker.price(p["asset"])
            if px is None or px == p["open"]:
                continue
            win = (px > p["open"]) == (p["dir"] == "CALL")
            self.shadow["n"] += 1
            self.shadow["wins"] += int(win)
        self.shadow_pending = keep[-200:]

    # ------------------------------------------------------------------
    def best(self, max_age: float) -> Optional[dict]:
        now = time.time()
        c = [r for r in self.results.values()
             if r.get("ok") and r.get("direction") in ("CALL", "PUT") and now - r["ts"] <= max_age
             and r["asset"] in self.universe and r.get("gate", {}).get("go")]
        c.sort(key=lambda r: -r["ev"])
        return c[0] if c else None

    def ranking(self) -> List[dict]:
        out = []
        for a in self.universe:
            r = self.results.get(a)
            if not r:
                continue
            out.append({
                "asset": a, "name": r.get("name", a), "payout": round(r.get("payout", 0) * 100),
                "ok": r.get("ok", False), "p_up": r.get("p_up"), "direction": r.get("direction", "WAIT"),
                "ev": r.get("ev"), "grade": r.get("grade"), "regime": r.get("regime"),
                "go": bool((r.get("gate") or {}).get("go")),
                "price": self.e.broker.price(a),
            })
        out.sort(key=lambda x: (-(x["ev"] if x["ev"] is not None else -9)))
        return out
