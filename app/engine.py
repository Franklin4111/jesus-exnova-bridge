"""Engine: une broker + scanner + trader + ajustes, y arma el estado que ve la app."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Optional

from . import config
from .brokers.exnova import ExnovaBroker
from .brokers.sim import SimBroker
from .scanner import Scanner
from .settings import Settings, bar_for
from .trader import Trader

log = logging.getLogger("jtp.engine")


class Engine:
    def __init__(self):
        self.settings = Settings()
        self.broker = None
        self.source = None
        self.real_confirmed = False
        self.events = deque(maxlen=80)
        self.scanner = Scanner(self)
        self.trader = Trader(self)
        self._conn_lock = threading.Lock()
        self._pending_2fa = None
        self.connecting = False
        self.scanner.start()
        self.trader.start_thread()

    # ------------------------------------------------------------------ log
    def log(self, level: str, msg: str):
        self.events.appendleft({"t": time.time(), "lvl": level, "msg": msg})

    # ------------------------------------------------------------------ conexión
    def connect(self, source: str, account: str = "demo", email: Optional[str] = None,
                password: Optional[str] = None, confirm: Optional[str] = None,
                sms: Optional[str] = None) -> tuple[bool, str]:
        if not self._conn_lock.acquire(blocking=False):
            return False, "Ya hay una conexión en curso."
        self.connecting = True
        try:
            want_real = account == "real"
            # 2FA: reutiliza el mismo intento de conexión
            if sms and self._pending_2fa is not None:
                b = self._pending_2fa
                ok, err = b.connect(sms_code=sms.strip())
                if not ok:
                    return False, ("Código incorrecto o vencido" if err == "2FA" else (err or "No se pudo conectar"))
                self._pending_2fa = None
                return self._finish_exnova(b, want_real)

            self.trader.stop("Reconectando")
            old, self.broker = self.broker, None
            if old:
                try:
                    old.disconnect()
                except Exception:
                    pass
            self._pending_2fa = None
            self.scanner.reset()
            self.trader.reset_session()
            self.real_confirmed = False
            self.settings.selected = None

            if source == "sim":
                b = SimBroker()
                ok, err = b.connect()
                if not ok:
                    return False, err or "Error del simulador"
                self.broker, self.source = b, "sim"
                self.log("info", "🧪 Modo prueba conectado (saldo ficticio 1000)")
                return True, "Modo prueba listo"

            if source != "exnova":
                return False, "Fuente desconocida"

            email = (email or config.EXNOVA_EMAIL).strip()
            password = (password or config.EXNOVA_PASSWORD).strip()
            if not email or not password:
                return False, ("Faltan tu email y contraseña de Exnova. Defínelos en Railway como "
                               "EXNOVA_EMAIL y EXNOVA_PASSWORD (o escríbelos en la app).")
            if want_real:
                if not config.ALLOW_REAL:
                    return False, "La cuenta REAL está bloqueada. Define ALLOW_REAL=1 en Railway para habilitarla."
                if (confirm or "").strip().upper() != config.REAL_CONFIRM_PHRASE:
                    return False, f"Para cuenta real escribe exactamente: {config.REAL_CONFIRM_PHRASE}"
            b = ExnovaBroker(email, password, practice=not want_real)
            ok, err = b.connect()
            if not ok:
                if err == "2FA":
                    self._pending_2fa = b
                    return False, "2FA"
                return False, err or "No se pudo conectar"
            return self._finish_exnova(b, want_real)
        finally:
            self.connecting = False
            self._conn_lock.release()

    def _finish_exnova(self, b, want_real: bool) -> tuple[bool, str]:
        self.broker, self.source = b, "exnova"
        self.real_confirmed = want_real
        self.log("info", f"🔌 Exnova conectado · cuenta {'REAL' if want_real else 'DEMO'}")
        return True, "Conectado"

    def disconnect(self):
        self.trader.stop("Desconectado")
        b, self.broker = self.broker, None
        if b:
            try:
                b.disconnect()
            except Exception:
                pass
        self.source = None
        self.scanner.reset()
        self.log("info", "🔌 Desconectado")

    # ------------------------------------------------------------------ mercados
    def markets(self) -> list:
        b = self.broker
        if not b or not b.connected():
            return []
        s = self.settings
        out = []
        for sym, i in b.assets(s.expiry).items():
            r = self.scanner.results.get(sym) or {}
            out.append({
                "asset": sym, "name": i.get("name", sym), "payout": round(i.get("payout", 0) * 100),
                "open": bool(i.get("available")), "cat": i.get("category", "other"),
                "dir": r.get("direction") if r.get("ok") else None,
                "p_win": r.get("p_win") if r.get("ok") else None,
                "grade": r.get("grade") if r.get("ok") else None,
            })
        out.sort(key=lambda m: (not m["open"], -m["payout"], m["asset"]))
        return out

    # ------------------------------------------------------------------ chat context
    def context_text(self) -> str:
        snap = self.snapshot(light=True)
        a = snap.get("analysis") or {}
        lines = [
            f"Fuente: {snap['source']} · cuenta: {snap['account']} · saldo: {snap['balance']}",
            f"Activo elegido: {snap['selected']} · expiración {self.settings.expiry}s",
        ]
        if a.get("ok"):
            lines += [
                f"Señal: {a['direction']} · prob. subir {a['p_up']*100:.1f}% · prob. de ganar {a['p_win']*100:.1f}% · "
                f"equilibrio por payout {a['breakeven']*100:.1f}% · EV {a['ev']*100:+.1f}% por dólar · grado {a['grade']} · régimen {a['regime']}",
                f"Validación fuera de muestra: acierto {a['oos_acc']*100:.1f}% en {a['oos_n']} casos (z={a['oos_z']}); peso del modelo {a['edge_w']*100:.0f}%",
                "Indicadores: " + ", ".join(f"{k}={v}" for k, v in a["ind"].items()),
                "Razones: " + "; ".join(r["text"] for r in a["reasons"]) if a["reasons"] else "Razones: ninguna destacada",
            ]
        else:
            lines.append("Análisis: " + str(a.get("reason", "sin datos")))
        top = snap["scanner"][:5]
        if top:
            lines.append("Ranking escáner: " + " | ".join(
                f"{t['asset']} {t['direction']} p↑{(t['p_up'] or 0)*100:.0f}% EV{(t['ev'] or 0)*100:+.0f}%" for t in top))
        t = snap["trader"]
        lines.append(f"Sesión: {t['session']['wins']}G/{t['session']['losses']}P · P/L {t['session']['pnl']:+.2f} · "
                     f"piloto {'ON' if t['running'] else 'OFF'} ({t['status']})")
        sh = snap["shadow"]
        if sh["n"]:
            lines.append(f"Marcador en vivo de señales (sin dinero): {sh['wins']}/{sh['n']} aciertos")
        return "\n".join(lines)

    # ------------------------------------------------------------------ snapshot
    def snapshot(self, light: bool = False) -> dict:
        b = self.broker
        s = self.settings
        connected = bool(b and b.connected())
        sel = s.selected
        analysis = self.scanner.results.get(sel) if sel else None
        out = {
            "t": time.time(),
            "connected": connected,
            "connecting": self.connecting,
            "source": self.source or "none",
            "account": ("demo" if (b is None or b.is_demo) else "real"),
            "balance": b.balance() if connected else None,
            "settings": s.as_dict(),
            "selected": sel,
            "analysis": _public(analysis),
            "scanner": self.scanner.ranking() if connected else [],
            "trader": self.trader.snapshot(),
            "shadow": dict(self.scanner.shadow),
            "events": list(self.events)[:30],
            "flags": {"allow_real": config.ALLOW_REAL, "max_real_stake": config.MAX_REAL_STAKE,
                      "ai_chat": bool(config.ANTHROPIC_API_KEY),
                      "creds_env": bool(config.EXNOVA_EMAIL and config.EXNOVA_PASSWORD),
                      "email_hint": _mask(config.EXNOVA_EMAIL), "awaiting_2fa": self._pending_2fa is not None},
            "currency": getattr(b, "currency", "$") if b else "$",
        }
        if connected and sel:
            out["price"] = b.price(sel)
            bar, _ = bar_for(s.expiry)
            out["bar"] = bar
            if not light:
                out["bars"] = self._bars_for_chart(sel, bar)
                out["countdown"] = round(bar - (b.server_time() % bar), 1)
        return out

    def _bars_for_chart(self, sel: str, bar: int, n: int = 40):
        bars = self.scanner.bars_cache.get(sel)
        if not bars:
            return []
        rows = [[float(bars["t"][i]), float(bars["o"][i]), float(bars["h"][i]), float(bars["l"][i]), float(bars["c"][i])]
                for i in range(max(0, len(bars["t"]) - n), len(bars["t"]))]
        # vela en formación con ticks en vivo
        try:
            last_t = rows[-1][0] + bar
            ticks = [px for ts, px in self.broker.ticks(sel, 400) if ts >= last_t]
            if ticks:
                rows.append([last_t, ticks[0], max(ticks), min(ticks), ticks[-1]])
        except Exception:
            pass
        return rows


def _mask(e: str) -> str:
    if not e or "@" not in e:
        return ""
    u, d = e.split("@", 1)
    return (u[:2] + "•••" + "@" + d) if len(u) > 2 else (u[:1] + "•••@" + d)


def _public(a: Optional[dict]) -> Optional[dict]:
    if not a:
        return None
    return {k: v for k, v in a.items() if not k.startswith("_")}
