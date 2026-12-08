"""Reglas del bot: rondas de 10 operaciones, corta a la 2.ª pérdida, pausa 30 s. Solo demo."""
import asyncio
from urllib.parse import urlparse

SIMBOLOS = {"1HZ10V": "Volatility 10 (1s)", "1HZ25V": "Volatility 25 (1s)",
            "1HZ50V": "Volatility 50 (1s)", "1HZ75V": "Volatility 75 (1s)",
            "1HZ100V": "Volatility 100 (1s)"}
OPERACIONES_POR_RONDA = 10
PERDIDAS_POR_RONDA = 2
PAUSA = 30
TICKS_CONTRATO = 5


def es_url_demo(url):
    """Candado: el bot solo se conecta al servidor de cuentas demo de Deriv."""
    u = urlparse(url)
    return u.scheme == "wss" and u.hostname == "api.derivws.com" and u.path.endswith("/ws/demo")


def ema(valores, n):
    k, e = 2 / (n + 1), valores[0]
    for x in valores:
        e = x * k + e * (1 - k)
    return e


def decidir(precios):
    """'CALL' (sube), 'PUT' (baja) o None (esperar)."""
    if len(precios) < 30:
        return None
    cambios = [b - a for a, b in zip(precios[-15:-1], precios[-14:])]
    sube = sum(c for c in cambios if c > 0)
    baja = -sum(c for c in cambios if c < 0)
    rsi = 100 * sube / (sube + baja) if sube + baja else 50
    rapida, lenta = ema(precios, 5), ema(precios, 20)
    if rapida > lenta and 50 < rsi < 75:
        return "CALL"
    if rapida < lenta and 25 < rsi < 50:
        return "PUT"
    return None


class Bot:
    def __init__(self, simbolo, monto, limite_perdida, moneda="USD"):
        self.simbolo, self.monto, self.limite = simbolo, monto, limite_perdida
        self.moneda = moneda
        self.activo = True
        self.mensaje = "Iniciando..."
        self.ronda, self.en_ronda, self.perdidas_ronda = 1, 0, 0
        self.ganadas = self.perdidas = 0
        self.neto = 0.0
        self.saldo = None
        self.historial = []

    def detener(self, motivo="Detenido por ti"):
        if self.activo:
            self.activo, self.mensaje = False, motivo

    def resumen(self):
        campos = ("activo", "mensaje", "ronda", "en_ronda", "perdidas_ronda", "ganadas",
                  "perdidas", "neto", "saldo", "moneda", "historial")
        return {c: getattr(self, c) for c in campos}

    async def correr(self, cuenta, mercado, dormir=asyncio.sleep):
        """cuenta y mercado: funciones async que envían una petición y devuelven la respuesta."""
        self.saldo = (await cuenta({"balance": 1}))["balance"]["balance"]
        while self.activo:
            # No abrir una operación que pueda pasar el límite de pérdida.
            if self.neto - self.monto < -self.limite - 1e-9:
                self.detener(f"Límite de pérdida de la sesión alcanzado ({self.limite})")
                break
            ticks = await mercado({"ticks_history": self.simbolo, "end": "latest",
                                   "count": 60, "style": "ticks"})
            tipo = decidir([float(p) for p in ticks["history"]["prices"]])
            if not self.activo:
                break
            if tipo is None:
                self.mensaje = "Analizando: esperando señal"
                await dormir(1)
                continue
            await self.operar(cuenta, tipo, dormir)
            if self.en_ronda >= OPERACIONES_POR_RONDA or self.perdidas_ronda >= PERDIDAS_POR_RONDA:
                for resta in range(PAUSA, 0, -1):
                    if not self.activo:
                        return
                    self.mensaje = f"Ronda {self.ronda} terminada. Nueva ronda en {resta} s"
                    await dormir(1)
                self.ronda, self.en_ronda, self.perdidas_ronda = self.ronda + 1, 0, 0

    async def operar(self, cuenta, tipo, dormir):
        propuesta = (await cuenta({
            "proposal": 1, "amount": self.monto, "basis": "stake", "contract_type": tipo,
            "currency": self.moneda, "duration": TICKS_CONTRATO, "duration_unit": "t",
            "underlying_symbol": self.simbolo}))["proposal"]
        if not self.activo:
            return
        compra = (await cuenta({"buy": propuesta["id"], "price": self.monto}))["buy"]
        nombre = "COMPRA" if tipo == "CALL" else "VENTA"
        self.mensaje = f"{nombre} abierta"
        for _ in range(60):
            c = (await cuenta({"proposal_open_contract": 1,
                               "contract_id": compra["contract_id"]}))["proposal_open_contract"]
            if c.get("is_sold"):
                break
            await dormir(1)
        else:
            raise RuntimeError("El contrato no cerró a tiempo; revísalo en Deriv")
        ganancia = float(c["profit"])
        self.en_ronda += 1
        self.neto = round(self.neto + ganancia, 2)
        if ganancia > 0:
            self.ganadas += 1
        else:
            self.perdidas += 1
            self.perdidas_ronda += 1
        self.historial = [{"senal": nombre, "ganancia": ganancia, "ronda": self.ronda}] + self.historial[:19]
        self.saldo = (await cuenta({"balance": 1}))["balance"]["balance"]
