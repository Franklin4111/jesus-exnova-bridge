
"""
JESÚS IQ OPTION AI
Fuente de datos: IQ Option
Modo: SOLO LECTURA
No ejecuta operaciones ni envía órdenes.
"""

import asyncio
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse

from iqoptionapi.aio import AsyncIQOption
from iqoptionapi.constants import ACTIVES

from engine import analizar, ultimas_senales


# CONFIGURACIÓN

IQ_EMAIL = os.getenv("IQOPTION_EMAIL", "").strip()
IQ_PASSWORD = os.getenv("IQOPTION_PASSWORD", "").strip()

TEMPORALIDADES = (5, 10, 30, 45, 60)
SEGUNDOS_ATRASO = 15

PREFERIDOS = [
    "EURUSD", "GBPUSD", "USDJPY", "EURJPY",
    "AUDUSD", "USDCAD", "USDCHF", "NZDUSD",
    "GBPJPY", "EURGBP", "XAUUSD"
]

INDEX = Path(__file__).parent / "static" / "index.html"

cliente = None
conexion_lock = asyncio.Lock()
app_error = "Esperando configuración de IQ Option..."


# CONEXIÓN IQ OPTION

async def conectar_iq():
    global cliente, app_error

    async with conexion_lock:

        if cliente is not None:
            return cliente

        if not IQ_EMAIL or not IQ_PASSWORD:
            app_error = (
                "Faltan IQOPTION_EMAIL e IQOPTION_PASSWORD "
                "en las variables de Railway."
            )
            raise RuntimeError(app_error)

        nuevo = AsyncIQOption(IQ_EMAIL, IQ_PASSWORD)

        try:
            await nuevo.connect()
            cliente = nuevo
            app_error = ""
            print("IQ OPTION: sesión conectada correctamente.")
            return cliente

        except Exception as e:
            try:
                await nuevo.close()
            except Exception:
                pass

            cliente = None
            app_error = f"No se pudo conectar con IQ Option: {e}"
            print(f"IQ OPTION ERROR: {app_error}")
            raise RuntimeError(app_error)


async def desconectar_iq():
    global cliente

    async with conexion_lock:
        if cliente is not None:
            try:
                await cliente.close()
            except Exception:
                pass

            cliente = None


async def reiniciar_conexion():
    await desconectar_iq()
    return await conectar_iq()


# MERCADOS

def obtener_mercados():
    """
    Los mercados se obtienen de la lista de activos de la librería.
    Esta operación no necesita iniciar sesión en IQ Option.
    """

    disponibles = {}

    if isinstance(ACTIVES, dict):
        simbolos = list(ACTIVES.keys())
    elif isinstance(ACTIVES, (list, tuple, set)):
        simbolos = list(ACTIVES)
    else:
        raise RuntimeError(
            "Formato de mercados no reconocido en la librería IQ Option."
        )

    forex = []

    for elemento in simbolos:
        simbolo = str(elemento).strip().upper()

        if not simbolo or simbolo.endswith("-OTC"):
            continue

        if (
            len(simbolo) == 6 and simbolo.isalpha()
        ) or simbolo in ("XAUUSD", "XAGUSD"):

            forex.append(simbolo)

    ordenados = sorted(
        set(forex),
        key=lambda x: (
            PREFERIDOS.index(x)
            if x in PREFERIDOS
            else len(PREFERIDOS),
            x
        )
    )

    for simbolo in ordenados[:20]:
        disponibles[simbolo] = simbolo

    if not disponibles:
        raise RuntimeError(
            "La librería no contiene mercados compatibles."
        )

    return disponibles


# CONVERSIÓN DE VELAS

def normalizar_velas(datos):
    resultado = []

    for vela in datos:
        try:
            inicio = int(
                vela.get("from")
                or vela.get("at")
                or 0
            )

            apertura = float(vela["open"])
            cierre = float(vela["close"])

            minimo = float(
                vela.get("min", min(apertura, cierre))
            )

            maximo = float(
                vela.get("max", max(apertura, cierre))
            )

            if inicio <= 0:
                continue

            resultado.append({
                "t": inicio,
                "o": apertura,
                "h": maximo,
                "l": minimo,
                "c": cierre
            })

        except (KeyError, TypeError, ValueError):
            continue

    resultado.sort(key=lambda x: x["t"])

    unicas = {}

    for vela in resultado:
        unicas[vela["t"]] = vela

    return list(unicas.values())


# FEED

class Feed:

    def __init__(self):
        self.velas = []
        self.precio = None
        self.hora_tick = None
        self.conectado = False
        self.error = "Conectando con IQ Option..."

    async def actualizar(self, simbolo, tf):

        api = await conectar_iq()

        datos = await api.get_candles(
            active=simbolo,
            size=tf,
            count=500,
            endtime=int(time.time()),
            timeout=12
        )

        if not datos:
            raise RuntimeError(
                "IQ Option no devolvió velas para este mercado."
            )

        velas = normalizar_velas(datos)

        if not velas:
            raise RuntimeError(
                "No se pudieron interpretar las velas recibidas."
            )

        ultima = velas[-1]

        self.velas = velas[-800:]
        self.precio = ultima["c"]

        originales = [
            v for v in datos
            if isinstance(v, dict)
        ]

        ultima_original = originales[-1] if originales else {}

        marca = (
            ultima_original.get("at")
            or ultima_original.get("to")
            or ultima["t"] + tf
        )

        self.hora_tick = int(float(marca))

        self.conectado = True
        self.error = ""

    async def correr(self, simbolo, tf):

        espera = 2

        while True:
            try:
                await self.actualizar(simbolo, tf)
                espera = 2

            except asyncio.CancelledError:
                raise

            except Exception as e:
                self.conectado = False
                self.error = str(e)

                print(
                    f"ERROR DATOS {simbolo} {tf}s: {self.error}"
                )

                try:
                    await reiniciar_conexion()
                except Exception as error:
                    self.error = str(error)
                    print(f"ERROR RECONEXIÓN IQ: {error}")

                await asyncio.sleep(espera)
                espera = min(espera * 2, 30)

            await asyncio.sleep(2)


# ANÁLISIS

def estado(feed, tf, ahora, con_historial=True):

    velas = feed.velas

    cerradas = [
        v for v in velas
        if v["t"] + tf <= ahora
    ]

    atrasado = (
        feed.hora_tick is None
        or ahora - feed.hora_tick > tf + SEGUNDOS_ATRASO
    )

    if not feed.conectado or atrasado:
        motivo = (
            feed.error
            or "Los datos de IQ Option están atrasados."
        )

        analisis = {
            "senal": "SIN DATOS",
            "confianza": 0,
            "motivos": [motivo]
        }

    elif not cerradas:
        analisis = {
            "senal": "SIN DATOS",
            "confianza": 0,
            "motivos": ["Esperando velas cerradas."]
        }

    elif ahora - (
        cerradas[-1]["t"] + tf
    ) > tf + SEGUNDOS_ATRASO:
        analisis = {
            "senal": "SIN DATOS",
            "confianza": 0,
            "motivos": ["No hay una vela reciente."]
        }

    else:
        analisis = analizar(cerradas, tf)

    datos = {
        "conectado": feed.conectado and not atrasado,
        "precio": feed.precio,
        "hora_tick": feed.hora_tick,
        "hora_senal": (
            cerradas[-1]["t"] + tf
            if cerradas else None
        ),
        "precio_referencia": (
            cerradas[-1]["c"]
            if cerradas else None
        ),
        "velas": velas[-60:],
        **analisis
    }

    if con_historial:
        datos["historial"] = ultimas_senales(
            cerradas[-300:],
            tf
        )

    return datos


# INICIO Y CIERRE

@asynccontextmanager
async def lifespan(app):
    try:
        await conectar_iq()
    except Exception as e:
        print(f"IQ OPTION: {e}")

    yield

    await desconectar_iq()


app = FastAPI(
    title="JESÚS IQ OPTION AI",
    lifespan=lifespan
)


# RUTAS

@app.get("/")
async def inicio():
    return FileResponse(INDEX)


@app.get("/health")
async def salud():
    return {
        "ok": True,
        "proveedor": "IQ Option",
        "conectado": cliente is not None
    }


@app.get("/api/markets")
async def mercados():
    """
    Devuelve el catálogo de mercados sin depender
    de una nueva autenticación para construirlo.
    """

    try:
        return obtener_mercados()

    except Exception as e:
        print(f"ERROR CARGANDO MERCADOS: {e}")

        return JSONResponse(
            {"error": str(e)},
            status_code=500
        )


@app.get("/api/connection")
async def estado_conexion():
    return {
        "proveedor": "IQ Option",
        "conectado": cliente is not None,
        "modo": "SOLO LECTURA",
        "error": app_error
    }


# WEBSOCKET

@app.websocket("/ws")
async def flujo(ws: WebSocket):

    await ws.accept()

    simbolo = ws.query_params.get("symbol", "").strip().upper()

    try:
        tf = int(ws.query_params.get("tf", "60"))

        validos = obtener_mercados()

        if simbolo not in validos:
            await ws.close(code=1008)
            return

        if tf not in TEMPORALIDADES:
            await ws.close(code=1008)
            return

        await conectar_iq()

    except Exception as e:
        print(f"ERROR INICIANDO WEBSOCKET: {e}")
        await ws.close(code=1011)
        return

    feed = Feed()

    tarea = asyncio.create_task(
        feed.correr(simbolo, tf)
    )

    clave_historial = None
    historial = []

    try:
        while True:

            datos = estado(
                feed,
                tf,
                int(time.time()),
                con_historial=False
            )

            if datos["hora_senal"] != clave_historial:
                clave_historial = datos["hora_senal"]

                historial = estado(
                    feed,
                    tf,
                    int(time.time())
                ).get("historial", [])

            datos["historial"] = historial

            await ws.send_json(datos)
            await asyncio.sleep(1)

    except (
        WebSocketDisconnect,
        RuntimeError,
        OSError
    ):
        pass

    finally:
        tarea.cancel()

        try:
            await tarea
        except asyncio.CancelledError:
            pass
