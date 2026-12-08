"""JESÚS EXNOVA AI: servidor FastAPI. Solo analiza; no entra a cuentas ni opera."""
import asyncio
import json
import os
import time
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from websockets.asyncio.client import connect

from engine import analizar, construir_velas, ultimas_senales

DERIV_URL = os.getenv("DERIV_WS_URL", "wss://api.derivws.com/trading/v1/options/ws/public")
TEMPORALIDADES = (5, 10, 30, 45, 60)
SEGUNDOS_ATRASO = 15
PREFERIDOS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "AUDUSD", "USDCAD", "USDCHF",
              "NZDUSD", "GBPJPY", "EURGBP", "XAUUSD"]
INDEX = Path(__file__).parent / "static" / "index.html"

app = FastAPI(title="JESÚS EXNOVA AI")
_mercados: dict[str, str] = {}


async def obtener_mercados():
    """Hasta 20 mercados que el proveedor dice tener (forex y metales)."""
    if _mercados:
        return _mercados
    async with connect(DERIV_URL, open_timeout=10, max_size=None) as ws:
        await ws.send(json.dumps({"active_symbols": "brief"}))
        msg = json.loads(await asyncio.wait_for(ws.recv(), 15))
    if "error" in msg:
        raise RuntimeError(msg["error"].get("message", "error del proveedor"))
    hallados = {}
    for s in msg.get("active_symbols", []):
        codigo = s.get("underlying_symbol") or s.get("symbol") or ""
        if codigo.startswith("frx"):
            hallados[codigo] = s.get("underlying_symbol_name") or s.get("display_name") or codigo[3:]

    def orden(codigo):
        par = codigo[3:]
        return (PREFERIDOS.index(par) if par in PREFERIDOS else len(PREFERIDOS), par)

    _mercados.update({c: hallados[c] for c in sorted(hallados, key=orden)[:20]})
    if not _mercados:
        raise RuntimeError("el proveedor no devolvió mercados")
    return _mercados


class Feed:
    """Ticks de un mercado, tal como llegan del proveedor."""

    def __init__(self):
        self.ticks: list[tuple[int, float]] = []
        self.conectado = False
        self.error = "Conectando con el proveedor..."

    def procesar(self, msg):
        if "error" in msg:
            raise RuntimeError(msg["error"].get("message", "error del proveedor"))
        if msg.get("msg_type") == "history":
            h = msg["history"]
            self.ticks = [(int(t), float(p)) for t, p in zip(h["times"], h["prices"])]
        elif msg.get("msg_type") == "tick":
            t = (int(msg["tick"]["epoch"]), float(msg["tick"]["quote"]))
            if not self.ticks or t[0] >= self.ticks[-1][0]:
                self.ticks.append(t)
                del self.ticks[:-8000]
        else:
            return
        self.conectado, self.error = True, ""

    async def correr(self, simbolo):
        espera = 2
        while True:
            try:
                async with connect(DERIV_URL, open_timeout=10, max_size=None) as ws:
                    await ws.send(json.dumps({"ticks_history": simbolo, "end": "latest",
                                              "count": 5000, "style": "ticks", "subscribe": 1}))
                    while True:
                        try:
                            crudo = await asyncio.wait_for(ws.recv(), 20)
                        except asyncio.TimeoutError:
                            await ws.send(json.dumps({"ping": 1}))
                            crudo = await asyncio.wait_for(ws.recv(), 10)
                        self.procesar(json.loads(crudo))
                        espera = 2
            except asyncio.CancelledError:
                raise
            except Exception as e:  # se informa en pantalla y se reintenta
                self.conectado = False
                self.error = f"Sin conexión con el proveedor: {e}"
            await asyncio.sleep(espera)
            espera = min(espera * 2, 60)


def estado(feed, tf, ahora, con_historial=True):
    """Lo que se envía al teléfono."""
    velas = construir_velas(feed.ticks, tf)
    # La primera vela puede venir incompleta y la última puede estar formándose.
    cerradas = [v for v in velas[1:] if v["t"] + tf <= ahora]
    precio, hora_tick = (feed.ticks[-1][1], feed.ticks[-1][0]) if feed.ticks else (None, None)
    atrasado = hora_tick is None or ahora - hora_tick > SEGUNDOS_ATRASO
    if not feed.conectado or atrasado:
        motivo = feed.error or "Datos atrasados o mercado cerrado"
        analisis = {"senal": "SIN DATOS", "confianza": 0, "motivos": [motivo]}
    elif cerradas and ahora - (cerradas[-1]["t"] + tf) > tf + SEGUNDOS_ATRASO:
        analisis = {"senal": "SIN DATOS", "confianza": 0, "motivos": ["No hay una vela reciente"]}
    else:
        analisis = analizar(cerradas, tf)
    datos = {
        "conectado": feed.conectado and not atrasado,
        "precio": precio,
        "hora_tick": hora_tick,
        "hora_senal": cerradas[-1]["t"] + tf if cerradas else None,
        "precio_referencia": cerradas[-1]["c"] if cerradas else None,
        "velas": velas[-60:],
        **analisis,
    }
    if con_historial:
        datos["historial"] = ultimas_senales(cerradas[-300:], tf)
    return datos


@app.get("/")
async def inicio():
    return FileResponse(INDEX)


@app.get("/health")
async def salud():
    return {"ok": True}


@app.get("/api/markets")
async def mercados():
    try:
        return await obtener_mercados()
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=502)


@app.websocket("/ws")
async def flujo(ws: WebSocket):
    await ws.accept()
    simbolo = ws.query_params.get("symbol", "")
    try:
        tf = int(ws.query_params.get("tf", "60"))
        validos = await obtener_mercados()
    except Exception:
        await ws.close(code=1011)
        return
    if simbolo not in validos or tf not in TEMPORALIDADES:
        await ws.close(code=1008)
        return
    feed = Feed()
    tarea = asyncio.create_task(feed.correr(simbolo))
    clave_historial, historial = None, []
    try:
        while True:
            datos = estado(feed, tf, time.time(), con_historial=False)
            # El historial solo se recalcula cuando cierra una vela nueva.
            if datos["hora_senal"] != clave_historial:
                clave_historial = datos["hora_senal"]
                historial = estado(feed, tf, time.time())["historial"]
            datos["historial"] = historial
            await ws.send_json(datos)
            await asyncio.sleep(1)
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass
    finally:
        tarea.cancel()
