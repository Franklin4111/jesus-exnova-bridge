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
        return {"monto": 10000.0, "moneda": "USD", "tipo": "SIMULADO"}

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


def crear_fuente():
    email, pwd = os.getenv("IQ_EMAIL"), os.getenv("IQ_PASSWORD")
    if os.getenv("MODO_DEMO", "0") == "1" or not (email and pwd):
        log.warning("Sin IQ_EMAIL/IQ_PASSWORD o MODO_DEMO=1: usando velas SIMULADAS")
        return FuenteSimulada()
    return FuenteIQ(email, pwd, os.getenv("IQ_BALANCE", "PRACTICE").upper())
