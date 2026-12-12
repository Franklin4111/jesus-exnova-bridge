"""Engine: une broker + scanner + trader + ajustes, y arma el estado que ve la app."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Optional

import json
import re
from urllib.parse import unquote

from . import config
from .brokers.pocket import PocketBroker, parse_is_demo
from .brokers.sim import SimBroker
from .po_login import LoginError, fetch_session
from .scanner import Scanner
from .settings import Settings, bar_for
from .trader import Trader

log = logging.getLogger("nexus.engine")


def build_ssid(session: str, uid, demo: bool = True) -> Optional[str]:
    """Arma 42["auth",{...}] a partir de la cookie ci_session y el ID de usuario."""
    m = re.search(r"\d+", str(uid or ""))
    if not m:
        return None
    sess = unquote(session.strip().strip('"'))
    payload = {"session": sess, "isDemo": 0 if not demo else 1, "uid": int(m.group(0)), "platform": 2,
               "isFastHistory": True, "isOptimized": True}
    return "42" + json.dumps(["auth", payload], separators=(",", ":"))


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
        self.connecting = False
        self.want_demo_pocket = False
        self.pushed_demo: Optional[str] = None
        self.pushed_at = 0.0
        self._failed_ssid: Optional[str] = None
        self._last_try = 0.0
        self._drop_logged = False
        self._creds = None            # (correo, clave) SOLO en memoria
        self._login_fails = 0
        self._login_last = 0.0
        self.scanner.start()
        self.trader.start_thread()
        threading.Thread(target=self._watchdog, name="watchdog", daemon=True).start()

    # ------------------------------------------------------------------ log
    def log(self, level: str, msg: str):
        self.events.appendleft({"t": time.time(), "lvl": level, "msg": msg})

    # ------------------------------------------------------------------ conexión
    def connect(self, source: str, account: str = "demo", ssid: Optional[str] = None,
                confirm: Optional[str] = None, session: Optional[str] = None,
                uid: Optional[str] = None, soft: bool = False) -> tuple[bool, str]:
        if not self._conn_lock.acquire(blocking=False):
            return False, "Ya hay una conexión en curso."
        self.connecting = True
        try:
            self.trader.stop("Reconectando")
            old = self.broker
            self.broker = None
            if old:
                try:
                    old.disconnect()
                except Exception:
                    pass
            if not soft:
                self.scanner.reset()
                self.trader.reset_session()
                self.settings.selected = None
            self.real_confirmed = False
            self.want_demo_pocket = False

            if source == "sim":
                b = SimBroker()
                ok, err = b.connect()
                if not ok:
                    return False, err or "Error del simulador"
                self.broker, self.source = b, "sim"
                self.log("info", "🧪 Simulador conectado (saldo ficticio 1000)")
                return True, "Simulador listo"

            if source != "pocket":
                return False, "Fuente desconocida"

            want_real = account == "real"
            if not (ssid or "").strip() and (session or "").strip():
                built = build_ssid(session, uid, demo=not want_real)
                if not built:
                    return False, "El ID (uid) debe ser un número, por ejemplo 12345678."
                ssid = built
            ssid = (ssid or (config.PO_SSID_REAL if want_real else config.PO_SSID_DEMO)).strip()
            if not ssid:
                return False, ("Pega tu SSID de " + ("cuenta REAL" if want_real else "cuenta DEMO") +
                               " (o defínelo en PO_SSID_" + ("REAL" if want_real else "DEMO") + ").")
            is_demo = parse_is_demo(ssid)
            if is_demo is None:
                return False, "No encuentro isDemo en ese SSID. Debe parecerse a 42[\"auth\",{...}]."
            if want_real and is_demo:
                return False, "Elegiste REAL pero ese SSID es de cuenta DEMO."
            if (not want_real) and not is_demo:
                return False, "Elegiste DEMO pero ese SSID es de cuenta REAL."
            if want_real:
                if not config.ALLOW_REAL:
                    return False, "La cuenta real está bloqueada. Define ALLOW_REAL=1 en el servidor para habilitarla."
                if (confirm or "").strip().upper() != config.REAL_CONFIRM_PHRASE:
                    return False, f"Para cuenta real escribe exactamente: {config.REAL_CONFIRM_PHRASE}"
            b = PocketBroker(ssid)
            ok, err = b.connect()
            if not ok:
                self._failed_ssid = ssid
                return False, err or "No se pudo conectar"
            self.broker, self.source = b, "pocket"
            self.real_confirmed = want_real
            self._drop_logged = False
            if not want_real:
                self.want_demo_pocket = True
                self.pushed_demo = ssid
                self.pushed_at = self.pushed_at or time.time()
                self._failed_ssid = None
            self.log("info", f"🔌 PocketOption conectado · cuenta {'REAL' if want_real else 'DEMO'}")
            return True, "Conectado"
        finally:
            self.connecting = False
            self._conn_lock.release()

    # ------------------------------------------------------------------ login con correo y clave (memoria)
    def _env_creds(self):
        if config.PO_EMAIL and config.PO_PASSWORD:
            return (config.PO_EMAIL, config.PO_PASSWORD)
        return None

    def login_connect(self, email: str, password: str, account: str = "demo",
                      confirm: Optional[str] = None) -> tuple[bool, str]:
        email, password = (email or "").strip(), password or ""
        if not email or not password:
            return False, "Escribe tu correo y tu clave de PocketOption."
        try:
            sess, uid = fetch_session(email, password)
        except LoginError as e:
            return False, str(e)
        ssid = build_ssid(sess, uid, demo=account != "real")
        ok, msg = self.connect("pocket", account, ssid=ssid, confirm=confirm)
        if ok:
            self._creds = (email, password)
            self._login_fails = 0
            self.log("info", "🔐 Sesión iniciada con tu correo (la clave vive solo en memoria)")
        return ok, msg

    def forget_login(self):
        self._creds = None
        self._login_fails = 0
        self.log("info", "🗑 Borré tu correo y clave de la memoria del servidor")

    def _relogin(self) -> bool:
        """Renueva el SSID iniciando sesión otra vez (solo DEMO, máx. 3 fallos seguidos)."""
        creds = self._creds or self._env_creds()
        if not creds or self._login_fails >= 3 or time.time() - self._login_last < 60:
            return False
        self._login_last = time.time()
        try:
            sess, uid = fetch_session(*creds)
            ok, msg = self.connect("pocket", "demo", ssid=build_ssid(sess, uid, True), soft=True)
        except LoginError as e:
            ok, msg = False, str(e)
        if ok:
            self._login_fails = 0
            self.log("info", "🔄 SSID renovado solo con tu inicio de sesión")
        else:
            self._login_fails += 1
            self.want_demo_pocket = True
            self.log("warn", f"No pude renovar la sesión ({self._login_fails}/3): {msg}")
            if self._login_fails >= 3:
                self.log("warn", "Dejo de intentar el login solo para no arriesgar tu cuenta. Entra de nuevo desde Cuenta.")
        return ok

    # ------------------------------------------------------------------ mercados elegidos
    def set_watch(self, asset: str, on: bool) -> bool:
        if not self.broker or asset not in self.broker.assets():
            return False
        w = [a for a in self.settings.watchlist if a != asset]
        if on:
            w.append(asset)
        self.settings.watchlist = w[:10]
        return True

    def all_assets(self) -> list:
        if not self.broker or not self.broker.connected():
            return []
        out = [{"asset": a, "name": i.get("name", a), "payout": round(i.get("payout", 0) * 100),
                "available": bool(i.get("available")), "otc": a.endswith("_otc")}
               for a, i in self.broker.assets().items()]
        out.sort(key=lambda x: (not x["available"], -x["payout"], x["name"]))
        return out

    # ------------------------------------------------------------------ SSID automático (solo DEMO)
    def push_ssid(self, ssid: str) -> tuple[bool, str]:
        ssid = (ssid or "").strip()
        demo = parse_is_demo(ssid)
        if demo is None:
            return False, "SSID inválido"
        if not demo:
            return False, "Solo se acepta SSID de cuenta DEMO por este canal"
        if ssid != self.pushed_demo:
            self.log("info", "🔑 SSID demo recibido desde tu navegador")
        self.pushed_demo = ssid
        self.pushed_at = time.time()
        self._failed_ssid = None
        return True, "SSID guardado"

    def _watchdog(self):
        """Reconecta solo (cuenta DEMO) usando el último SSID que mandó el navegador."""
        while True:
            time.sleep(5)
            try:
                b = self.broker
                if not self.want_demo_pocket or self.connecting:
                    continue
                if b is not None and b.connected():
                    self._drop_logged = False
                    continue
                if not self._drop_logged:
                    self._drop_logged = True
                    self.log("warn", "⚠ Conexión caída: PocketOption rechazó o venció la sesión. "
                                     "Intento reconectar con el SSID más reciente de tu navegador.")
                ssid = self.pushed_demo
                if not ssid or ssid == self._failed_ssid:
                    self._relogin()
                    continue
                if time.time() - self._last_try < 20:
                    continue
                self._last_try = time.time()
                ok, msg = self.connect("pocket", "demo", ssid=ssid, soft=True)
                self.log("info" if ok else "warn", ("🔄 Reconectado" if ok else "No pude reconectar: " + msg))
                if not ok:
                    self.want_demo_pocket = True  # seguir esperando un SSID nuevo
            except Exception:
                log.exception("watchdog")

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
                      "login_saved": bool(self._creds or self._env_creds()),
                      "login_hint": ((self._creds or self._env_creds() or ("", ""))[0][:2] + "***") if (self._creds or self._env_creds()) else None,
                      "ssid_push_age": (round(time.time() - self.pushed_at) if self.pushed_at else None),
                      "ssid_env_demo": bool(config.PO_SSID_DEMO), "ssid_env_real": bool(config.PO_SSID_REAL)},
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


def _public(a: Optional[dict]) -> Optional[dict]:
    if not a:
        return None
    return {k: v for k, v in a.items() if not k.startswith("_")}
