"""Conexión con IQ Option usando la librería iqoptionapi incluida en el proyecto.

Solo LECTURA: velas y saldo. No abre operaciones.
Si no hay credenciales (o MODO_DEMO=1) genera velas simuladas para probar la interfaz.
"""

from __future__ import annotations

import logging
import math
import os
import random
import threading
import time

log = logging.getLogger("broker")


class FuenteSimulada:
    """Velas falsas (paseo aleatorio) solo para ver que la app funciona."""

    nombre = "SIMULADO (no son datos reales)"

    def __init__(self):
        self._precios: dict[str, float] = {}

    def conectar(self) -> tuple[bool, str | None]:
        return True, None

    def conectado(self) -> bool:
        return True

    def saldo(self) -> dict | None:
        return {"monto": round(self._saldo, 2), "moneda": "USD", "tipo": self._tipo}

    def activos_validos(self, activos: list[str]) -> list[str]:
        return activos

    def velas(self, activo: str, tf: int, cantidad: int) -> list[dict]:
        rnd = random.Random(hash((activo, tf, int(time.time() // tf))))
        p = self._precios.setdefault(activo, 1.0 + (abs(hash(activo)) % 1000) / 1000)
        ahora = int(time.time() // tf) * tf
        out = []
        for n in range(cantidad):
            o = p
            p = p * (1 + rnd.gauss(0, 0.0004) + 0.0002 * math.sin(n / 9))
            hi, lo = max(o, p) * (1 + abs(rnd.gauss(0, 0.0001))), min(o, p) * (1 - abs(rnd.gauss(0, 0.0001)))
            out.append({"from": ahora - (cantidad - n) * tf, "open": o, "close": p,
                        "max": hi, "min": lo, "volume": rnd.randint(10, 100)})
        return out

    def hora_servidor(self) -> int:
        return int(time.time())

    # --- operaciones simuladas (para probar el bot sin cuenta) ---
    rapido = True  # el bot no espera al cambio de minuto
    _saldo = 10000.0
    _tipo = "PRACTICE"

    def cambiar_cuenta(self, tipo: str) -> None:
        self._tipo = tipo

    def tipo_cuenta(self) -> str:
        return self._tipo

    def pagos(self) -> dict[str, float]:
        return {}

    def comprar(self, activo: str, direccion: str, monto: float, minutos: int = 1):
        self._saldo -= monto
        return True, ("sim", (activo, direccion, monto, time.time()))

    def resultado(self, ticket, timeout: float = 150) -> float | None:
        _, (activo, direccion, monto, t) = ticket
        time.sleep(max(0, t + 3 - time.time()))
        gano = random.random() < 0.5
        ganancia = round(monto * 0.85, 2) if gano else -monto
        self._saldo += monto + ganancia
        return ganancia


class FuenteIQ:
    """Datos reales de tu cuenta IQ Option."""

    nombre = "IQ Option (en vivo)"

    def __init__(self, email: str, password: str, balance: str = "PRACTICE"):
        from iqoptionapi.stable_api import IQ_Option  # import tardío: solo si se usa
        import iqoptionapi.constants as OP

        self._OP = OP
        self.iq = IQ_Option(email, password)
        self.balance = balance
        self._lock = threading.Lock()  # la librería no es segura con varios hilos

    def conectar(self) -> tuple[bool, str | None]:
        with self._lock:
            ok, razon = self.iq.connect()
            if ok:
                try:
                    self.iq.change_balance(self.balance)
                except Exception as e:  # noqa: BLE001
                    log.warning("no se pudo cambiar a %s: %s", self.balance, e)
            return ok, (str(razon) if razon else None)

    def conectado(self) -> bool:
        try:
            return bool(self.iq.check_connect())
        except Exception:  # noqa: BLE001
            return False

    def saldo(self) -> dict | None:
        with self._lock:
            try:
                return {"monto": self.iq.get_balance(), "moneda": self.iq.get_currency(),
                        "tipo": self.iq.get_balance_mode()}
            except Exception as e:  # noqa: BLE001
                log.warning("saldo: %s", e)
                return None

    def activos_validos(self, activos: list[str]) -> list[str]:
        malos = [a for a in activos if a not in self._OP.ACTIVES]
        if malos:
            log.warning("activos desconocidos por la librería (se ignoran): %s", malos)
        return [a for a in activos if a in self._OP.ACTIVES]

    def hora_servidor(self) -> int:
        try:
            return int(self.iq.get_server_timestamp())
        except Exception:  # noqa: BLE001
            return int(time.time())

    def velas(self, activo: str, tf: int, cantidad: int, timeout: float = 10.0) -> list[dict]:
        """Como iq.get_candles pero con tiempo límite (la original puede quedarse colgada)."""
        api = self.iq.api
        with self._lock:
            api.candles.candles_data = None
            api.getcandles(self._OP.ACTIVES[activo], tf, cantidad, self.hora_servidor())
            fin = time.time() + timeout
            while api.candles.candles_data is None and time.time() < fin:
                time.sleep(0.05)
            datos = api.candles.candles_data
        if datos is None:
            raise TimeoutError(f"sin respuesta de velas para {activo}")
        return sorted(datos, key=lambda v: v["from"])

    # ------------------------------------------------------------------
    # Operaciones (la librería original espera para siempre; aquí todo
    # tiene tiempo límite para que el bot nunca se quede colgado)
    # ------------------------------------------------------------------
    rapido = False

    @staticmethod
    def _esperar(cond, timeout: float, paso: float = 0.1) -> bool:
        fin = time.time() + timeout
        while time.time() < fin:
            try:
                if cond():
                    return True
            except Exception:  # noqa: BLE001
                pass
            time.sleep(paso)
        return False

    def tipo_cuenta(self) -> str:
        try:
            return self.iq.get_balance_mode()
        except Exception:  # noqa: BLE001
            return self.balance

    def cambiar_cuenta(self, tipo: str) -> None:
        with self._lock:
            self.iq.change_balance(tipo)
            self.balance = tipo

    def pagos(self) -> dict[str, float]:
        """Pago de cada par en opciones turbo (ej. 0.87 = paga 87 %). {} si no responde."""
        res: dict = {}

        def _leer():
            try:
                for nombre, d in self.iq.get_all_profit().items():
                    v = d.get("turbo") or d.get("binary")
                    if isinstance(v, float):
                        res[nombre] = v
            except Exception as e:  # noqa: BLE001
                log.warning("pagos: %s", e)

        h = threading.Thread(target=_leer, daemon=True)
        h.start()
        h.join(20)
        return dict(res)

    def comprar(self, activo: str, direccion: str, monto: float, minutos: int = 1):
        """Abre una opción. Intenta binaria y si el par no la tiene, digital.
        Devuelve (True, ticket) o (False, motivo)."""
        from iqoptionapi import global_value as gv

        api = self.iq.api
        with self._lock:
            # 1) Binaria / turbo
            req = gv.get_req_id(api.object_id)
            api.buy_multi_option[req] = None
            api.buyv3(monto, self._OP.ACTIVES[activo], direccion, minutos, req)
            if self._esperar(lambda: api.buy_multi_option[req] is not None, 10):
                r = api.buy_multi_option[req]
                if isinstance(r, dict) and "id" in r and "message" not in r:
                    return True, ("binaria", r["id"])
                motivo_bin = r.get("message") if isinstance(r, dict) else str(r)
            else:
                motivo_bin = "sin respuesta"
            log.info("binaria no disponible en %s (%s), probando digital", activo, motivo_bin)

        # 2) Digital (buy_digital_spot de la librería, en un hilo con tiempo límite)
        salida: dict = {}

        def _digital():
            try:
                salida["r"] = self.iq.buy_digital_spot(activo, monto, direccion, minutos)
            except Exception as e:  # noqa: BLE001
                salida["r"] = (False, str(e))

        with self._lock:
            h = threading.Thread(target=_digital, daemon=True)
            h.start()
            h.join(12)
        ok, ident = salida.get("r", (False, "sin respuesta"))
        if ok:
            return True, ("digital", ident)
        return False, f"binaria: {motivo_bin} / digital: {ident}"

    def resultado(self, ticket, timeout: float = 150) -> float | None:
        """Espera a que cierre la operación. Devuelve ganancia (+) o pérdida (-); None si no se supo."""
        tipo, ident = ticket
        orden = lambda: self.iq.get_async_order(ident)  # noqa: E731
        if tipo == "binaria":
            if not self._esperar(lambda: orden()["option-closed"] != {}, timeout, 0.5):
                return None
            msg = orden()["option-closed"]["msg"]
            return round(msg["profit_amount"] - msg["amount"], 2)
        # digital
        def _cerrada():
            m = orden()["position-changed"]
            return m != {} and m["msg"]["status"] == "closed"

        if not self._esperar(_cerrada, timeout, 0.5):
            return None
        m = orden()["position-changed"]["msg"]
        if m.get("close_reason") == "expired":
            return round(m["close_profit"] - m["invest"], 2)
        return round(m.get("pnl_realized", 0), 2)


def crear_fuente():
    email, pwd = os.getenv("IQ_EMAIL"), os.getenv("IQ_PASSWORD")
    if os.getenv("MODO_DEMO", "0") == "1" or not (email and pwd):
        log.warning("Sin IQ_EMAIL/IQ_PASSWORD o MODO_DEMO=1: usando velas SIMULADAS")
        return FuenteSimulada()
    return FuenteIQ(email, pwd, os.getenv("IQ_BALANCE", "PRACTICE").upper())
