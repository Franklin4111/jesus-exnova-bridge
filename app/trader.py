"""Operador: modo manual (señales + botones) y automático por rondas, con candados de riesgo."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from typing import Optional

from . import config
from .settings import bar_for

log = logging.getLogger("nexus.trader")


class Trader:
    def __init__(self, engine):
        self.e = engine
        self.lock = threading.RLock()
        self.running = False
        self.status = "Detenido"
        self.pending: Optional[dict] = None
        self.round_no = 0
        self.round = self._new_round()
        self.session = {"wins": 0, "losses": 0, "ties": 0, "pnl": 0.0, "ops": 0}
        self.history = deque(maxlen=200)
        self.rounds_done = deque(maxlen=30)
        self.next_round_at = 0.0
        self.pause_until = 0.0
        self.last_trade_at = 0.0
        self._last_bar_traded: dict = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @staticmethod
    def _new_round():
        return {"done": 0, "wins": 0, "losses": 0, "ties": 0, "pnl": 0.0, "marks": []}

    def start_thread(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="trader", daemon=True)
        self._thread.start()

    def shutdown(self):
        self._stop.set()

    def reset_session(self):
        with self.lock:
            self.running = False
            self.pending = None
            self.status = "Detenido"
            self.round_no = 0
            self.round = self._new_round()
            self.session = {"wins": 0, "losses": 0, "ties": 0, "pnl": 0.0, "ops": 0}
            self.history.clear()
            self.rounds_done.clear()

    # ------------------------------------------------------------------ control
    def start(self) -> tuple[bool, str]:
        with self.lock:
            if not self.e.broker or not self.e.broker.connected():
                return False, "Primero conecta una cuenta (o el simulador)."
            if self.e.settings.mode != "auto":
                return False, "Cambia a modo AUTOMÁTICO para iniciar el piloto."
            if self.running:
                return True, "Ya estaba en marcha."
            self.round_no += 1
            self.round = self._new_round()
            self.running = True
            self.status = f"Ronda {self.round_no} en marcha"
        self.e.log("info", f"▶ Piloto automático iniciado · ronda {self.round_no}")
        return True, "Piloto iniciado."

    def stop(self, reason: str = "Detenido por ti") -> None:
        with self.lock:
            was = self.running
            self.running = False
            self.status = reason
        if was:
            self.e.log("warn", f"■ Piloto detenido: {reason}")

    # ------------------------------------------------------------------ guardas
    def _guard(self, stake: float) -> Optional[str]:
        b = self.e.broker
        if not b or not b.connected():
            return "Sin conexión"
        if not b.is_demo:
            if not config.ALLOW_REAL:
                return "Cuenta real bloqueada (ALLOW_REAL=0)"
            if not self.e.real_confirmed:
                return "Falta confirmar cuenta real"
            if stake > config.MAX_REAL_STAKE:
                return f"Stake real máximo {config.MAX_REAL_STAKE}"
        bal = b.balance()
        if bal is not None and stake > bal:
            return "Saldo insuficiente"
        return None

    # ------------------------------------------------------------------ operar
    def place(self, asset: str, direction: str, analysis: Optional[dict], manual: bool) -> tuple[bool, str]:
        s = self.e.settings
        err = self._guard(s.stake)
        if err:
            return False, err
        with self.lock:
            if self.pending:
                return False, "Ya hay una operación abierta."
            self.pending = {"placeholder": True}
        info = self.e.broker.buy(s.stake, asset, direction, s.expiry, self._on_result)
        if not info:
            with self.lock:
                self.pending = None
            self.e.log("error", f"✖ El broker rechazó la orden en {asset}")
            return False, "El broker rechazó la orden."
        now = time.time()
        with self.lock:
            self.pending = {
                "id": info["id"], "asset": asset, "dir": direction, "stake": s.stake, "expiry": s.expiry,
                "opened": now, "manual": manual, "open_price": info.get("open_price"),
                "p_win": (analysis or {}).get("p_win"), "ev": (analysis or {}).get("ev"),
                "mode_demo": self.e.broker.is_demo,
            }
            self.last_trade_at = now
            if analysis:
                self._last_bar_traded[asset] = analysis.get("bar_key")
        self.e.log("trade", f"{'▲ CALL' if direction == 'CALL' else '▼ PUT'} {asset} · ${s.stake:g} · {s.expiry}s"
                            f"{' (manual)' if manual else ''}")
        return True, "Orden enviada"

    def manual(self, direction: str) -> tuple[bool, str]:
        direction = direction.upper()
        if direction not in ("CALL", "PUT"):
            return False, "Dirección inválida"
        a = self.e.settings.selected
        if not a:
            return False, "Elige un activo"
        return self.place(a, direction, self.e.scanner.results.get(a), True)

    def _on_result(self, res: dict):
        with self.lock:
            p = self.pending
            if not p or p.get("placeholder"):
                return
            self.pending = None
            rec = dict(p)
            rec.update(closed=time.time(), profit=round(res["profit"], 2), win=res["win"], tie=res["tie"])
            self.history.appendleft(rec)
            self.session["ops"] += 1
            self.session["pnl"] = round(self.session["pnl"] + res["profit"], 2)
            if res["tie"]:
                self.session["ties"] += 1
                mark = "t"
            elif res["win"]:
                self.session["wins"] += 1
                mark = "w"
            else:
                self.session["losses"] += 1
                mark = "l"
            counts_for_round = self.running and not p["manual"]
            if counts_for_round:
                r = self.round
                r["done"] += 1
                r["pnl"] = round(r["pnl"] + res["profit"], 2)
                r["marks"].append(mark)
                if mark == "w":
                    r["wins"] += 1
                elif mark == "l":
                    r["losses"] += 1
                else:
                    r["ties"] += 1
        icon = "✅" if mark == "w" else ("➖" if mark == "t" else "❌")
        self.e.log("win" if mark == "w" else ("info" if mark == "t" else "loss"),
                   f"{icon} {p['asset']} {p['dir']} → {res['profit']:+.2f}")
        self._persist(rec)
        if counts_for_round and mark == "l" and len(self.history) >= 2 and self.history[1].get("win") is False:
            self.pause_until = time.time() + 60
            self.e.log("warn", "⏸ 2 pérdidas seguidas: pauso 60 s para no operar en mal momento")
        if counts_for_round:
            self._after_trade()
        if self.running and self.session["pnl"] <= -self.e.settings.session_loss_limit:
            self.stop(f"Límite de pérdida de sesión (-{self.e.settings.session_loss_limit:g}) alcanzado")

    def _after_trade(self):
        s = self.e.settings
        r = self.round
        if r["losses"] >= s.max_losses:
            self._end_round("losses")
        elif r["done"] >= s.ops_per_round:
            self._end_round("complete")

    def _end_round(self, why: str):
        s = self.e.settings
        r = dict(self.round)
        r.update(no=self.round_no, why=why)
        with self.lock:
            self.rounds_done.appendleft(r)
        if why == "losses":
            self.stop(f"Ronda {self.round_no} detenida: {r['losses']} pérdidas")
            return
        if r["pnl"] >= 0 and s.auto_continue and self.running:
            with self.lock:
                self.round_no += 1
                self.round = self._new_round()
                self.next_round_at = time.time() + s.restart_delay
                self.status = f"Ronda {r['no']} completa (+{r['pnl']:.2f}) · siguiente en {s.restart_delay}s"
            self.e.log("info", f"🏁 Ronda {r['no']} completa: {r['wins']}G/{r['losses']}P · {r['pnl']:+.2f}")
        else:
            self.stop(f"Ronda {r['no']} completa con {r['pnl']:+.2f}: me detengo")

    # ------------------------------------------------------------------ bucle
    def _loop(self):
        while not self._stop.is_set():
            try:
                self._step()
            except Exception:
                log.exception("trader step")
            self._stop.wait(0.5)

    def _step(self):
        s = self.e.settings
        now = time.time()
        with self.lock:
            p = self.pending
            if p and not p.get("placeholder") and now - p["opened"] > p["expiry"] + 60:
                self.pending = None
                self.e.log("warn", "⚠ No recibí el resultado de una operación (tiempo agotado). La libero.")
        if not self.running or s.mode != "auto":
            return
        if self.pending:
            return
        if now < self.next_round_at:
            self.status = f"Siguiente ronda en {int(self.next_round_at - now)}s"
            return
        if now < self.pause_until:
            self.status = f"Pausa tras pérdidas seguidas · {int(self.pause_until - now)}s"
            return
        if now - self.last_trade_at < s.cooldown:
            return
        self.status = f"Ronda {self.round_no} · buscando entrada"
        bar, _ = bar_for(s.expiry)
        max_age = max(15, bar * 2 + 5)
        if s.auto_pick:
            cand = self.e.scanner.best(max_age)
        else:
            c = self.e.scanner.results.get(s.selected)
            cand = c if (c and c.get("ok") and c.get("direction") in ("CALL", "PUT") and now - c["ts"] <= max_age
                         and (c.get("gate") or {}).get("go")) else None
        if not cand:
            return
        if self._last_bar_traded.get(cand["asset"]) == cand.get("bar_key"):
            return
        ok, msg = self.place(cand["asset"], cand["direction"], cand, False)
        if not ok and msg not in ("Ya hay una operación abierta.",):
            self.stop(msg)

    # ------------------------------------------------------------------ persistencia / snapshot
    def _persist(self, rec: dict):
        try:
            os.makedirs(config.DATA_DIR, exist_ok=True)
            with open(os.path.join(config.DATA_DIR, "trades.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
        except Exception:
            pass

    def snapshot(self) -> dict:
        s = self.e.settings
        with self.lock:
            r = self.round
            wr = None
            decided = self.session["wins"] + self.session["losses"]
            if decided:
                wr = round(self.session["wins"] / decided, 4)
            p = self.pending
            return {
                "running": self.running, "status": self.status,
                "pending": None if not p or p.get("placeholder") else {
                    "asset": p["asset"], "dir": p["dir"], "stake": p["stake"],
                    "left": max(0, round(p["opened"] + p["expiry"] - time.time(), 1)), "expiry": p["expiry"]},
                "round": {"no": self.round_no, "done": r["done"], "wins": r["wins"], "losses": r["losses"],
                          "pnl": r["pnl"], "marks": list(r["marks"]), "ops": s.ops_per_round,
                          "max_losses": s.max_losses},
                "session": dict(self.session, winrate=wr),
                "history": [{"asset": h["asset"], "dir": h["dir"], "profit": h["profit"], "win": h["win"],
                             "tie": h["tie"], "stake": h["stake"], "t": h["closed"], "manual": h["manual"]}
                            for h in list(self.history)[:25]],
                "rounds": [{"no": x["no"], "wins": x["wins"], "losses": x["losses"], "pnl": x["pnl"], "why": x["why"]}
                           for x in list(self.rounds_done)[:8]],
            }
