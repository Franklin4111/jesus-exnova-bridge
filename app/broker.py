"""Conexión con IQ Option usando la librería iqoptionapi incluida en el proyecto.

Solo LECTURA: velas, saldo, mercados abiertos y pagos. No abre operaciones.
Si no hay credenciales (o MODO_DEMO=1) genera velas simuladas para probar la página.
"""

from __future__ import annotations

import logging
import math
import os
import random
import threading
import time

log = logging.getLogger("broker")


def _con_tiempo_limite(funcion, segundos: float):
    """Ejecuta una función de la librería (que puede quedarse colgada) con tiempo límite."""
    salida: dict = {}

    def _correr():
        try:
            salida["r"] = funcion()
        except Exception as e:  # noqa: BLE001
            salida["e"] = e

    h = threading.Thread(target=_correr, daemon=True)
    h.start()
    h.join(segundos)
    if "e" in salida:
        raise salida["e"]
    if "r" not in salida:
        raise TimeoutError("IQ Option no respondió a tiempo")
    return salida["r"]


class FuenteSimulada:
    """Velas falsas (paseo aleatorio) solo para ver que la página funciona."""

    nombre = "SIMULADO (no son datos reales)"

    def __init__(self):
        self._tipo = "PRACTICE"

    def conectar(self):
        return True, None

    def conectado(self) -> bool:
        return True

    def saldo(self):
        return {"monto": 10000.0 if self._tipo == "PRACTICE" else 250.0, "moneda": "USD", "tipo": self._tipo}

    def tipo_cuenta(self) -> str:
        return self._tipo

    def cambiar_cuenta(self, tipo: str) -> None:
        self._tipo = tipo

    def abiertos(self):
        return None  # desconocido

    def pagos(self):
        return {}

    def hora_servidor(self) -> int:
        return int(time.time())

    def velas(self, activo: str, tf: int, cantidad: int) -> list[dict]:
        rnd = random.Random(hash((activo, tf, int(time.time() // 60))))
        p = 1.0 + (abs(hash(activo)) % 1000) / 1000
        ahora = int(time.time() // tf) * tf
        out = []
        for n in range(cantidad):
            o = p
            p = p * (1 + rnd.gauss(0, 0.0004) + 0.0002 * math.sin(n / 9))
            hi = max(o, p) * (1 + abs(rnd.gauss(0, 0.0001)))
            lo = min(o, p) * (1 - abs(rnd.gauss(0, 0.0001)))
            out.append({"from": ahora - (cantidad - n - 1) * tf, "open": o, "close": p,
                        "max": hi, "min": lo, "volume": rnd.randint(10, 100)})
        return out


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

    def conectar(self):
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

    def saldo(self):
        with self._lock:
            try:
                return {"monto": self.iq.get_balance(), "moneda": self.iq.get_currency(),
                        "tipo": self.iq.get_balance_mode()}
            except Exception as e:  # noqa: BLE001
                log.warning("saldo: %s", e)
                return None

    def tipo_cuenta(self) -> str:
        try:
            return self.iq.get_balance_mode()
        except Exception:  # noqa: BLE001
            return self.balance

    def cambiar_cuenta(self, tipo: str) -> None:
        with self._lock:
            _con_tiempo_limite(lambda: self.iq.change_balance(tipo), 15)
            self.balance = tipo

    def hora_servidor(self) -> int:
        try:
            return int(self.iq.get_server_timestamp())
        except Exception:  # noqa: BLE001
            return int(time.time())

    def abiertos(self) -> set[str] | None:
        """Nombres de los mercados abiertos ahora mismo (en cualquier modalidad). None si no se pudo saber."""
        try:
            datos = _con_tiempo_limite(lambda: self.iq.get_all_open_time(0.1), 45)
        except Exception as e:  # noqa: BLE001
            log.warning("mercados abiertos: %s", e)
            return None
        abiertos = set()
        for tipo in datos.values():
            for nombre, info in tipo.items():
                if info.get("open"):
                    abiertos.add(nombre)
        return abiertos

    def pagos(self) -> dict[str, float]:
        """Pago de cada mercado en opciones binarias/turbo (0.87 = paga 87 %)."""
        try:
            datos = _con_tiempo_limite(self.iq.get_all_profit_v2, 40)
        except Exception as e:  # noqa: BLE001
            log.warning("pagos: %s", e)
            return {}
        res = {}
        for nombre, d in datos.items():
            v = d.get("turbo") or d.get("binary")
            if isinstance(v, float):
                res[nombre] = v
        return res

    def velas(self, activo: str, tf: int, cantidad: int, timeout: float = 12.0) -> list[dict]:
        """Como iq.get_candles pero con tiempo límite (la original puede quedarse colgada)."""
        if activo not in self._OP.ACTIVES:
            raise ValueError(f"mercado desconocido: {activo}")
        api = self.iq.api
        with self._lock:
            api.candles.candles_data = None
            api.getcandles(self._OP.ACTIVES[activo], tf, cantidad, self.hora_servidor())
            fin = time.time() + timeout
            while api.candles.candles_data is None and time.time() < fin:
                time.sleep(0.05)
            datos = api.candles.candles_data
        if datos is None:
            raise TimeoutError(f"IQ Option no envió velas de {activo}")
        return sorted(datos, key=lambda v: v["from"])


def crear_fuente():
    email, pwd = os.getenv("IQ_EMAIL"), os.getenv("IQ_PASSWORD")
    if os.getenv("MODO_DEMO", "0") == "1" or not (email and pwd):
        log.warning("Sin IQ_EMAIL/IQ_PASSWORD o MODO_DEMO=1: usando velas SIMULADAS")
        return FuenteSimulada()
    return FuenteIQ(email, pwd, os.getenv("IQ_BALANCE", "PRACTICE").upper())
