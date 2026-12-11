"""Servidor del escáner: escanea en segundo plano y sirve la pantalla para el celular."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.analisis import analizar
from app.bot import Bot
from app.broker import crear_fuente

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("escaner")

ACTIVOS = [a.strip().upper() for a in os.getenv(
    "ACTIVOS",
    "EURUSD,GBPUSD,USDJPY,EURJPY,EURGBP,AUDCAD,AUDUSD,USDCAD,USDCHF,NZDUSD,"
    "EURUSD-OTC,GBPUSD-OTC,USDJPY-OTC,EURJPY-OTC,EURGBP-OTC,AUDCAD-OTC,USDCHF-OTC,NZDUSD-OTC,GBPJPY-OTC",
).split(",") if a.strip()]
TIMEFRAMES = [int(x) for x in os.getenv("TIMEFRAMES", "60,300").split(",") if x.strip()]
VELAS = int(os.getenv("VELAS", "300"))
INTERVALO = int(os.getenv("INTERVALO_SEG", "20"))
UMBRAL = float(os.getenv("UMBRAL", "0.08"))
CLAVE_APP = os.getenv("CLAVE_APP", "")  # si la pones, la página la pide

estado: dict = {
    "fuente": None, "conectado": False, "error": None, "saldo": None,
    "ultimo_escaneo": None, "duracion_seg": None,
    "resultados": {tf: [] for tf in TIMEFRAMES},
}
_fuente = crear_fuente()
estado["fuente"] = _fuente.nombre

# ---------------------------------------------------------------------------
# Pares disponibles y selección hecha desde el celular
# ---------------------------------------------------------------------------
import iqoptionapi.constants as _OP  # noqa: E402  (solo tabla de códigos, no conecta)

_EXTRA = ["XAUUSD", "XAGUSD", "BTCUSD", "ETHUSD", "USOUSD", "UKOUSD"]
DISPONIBLES = sorted(
    {a for a in _OP.ACTIVES if re.fullmatch(r"[A-Z]{6}(-OTC)?", a) and a not in _EXTRA}
) + [a for a in _EXTRA if a in _OP.ACTIVES]
ARCHIVO_SEL = Path(os.getenv("ARCHIVO_SELECCION", "seleccion.json"))
_despertar = threading.Event()


def _cargar_seleccion() -> list[str]:
    try:
        sel = json.loads(ARCHIVO_SEL.read_text())
        sel = [a for a in sel if a in _OP.ACTIVES]
        if sel:
            return sel
    except (OSError, ValueError):
        pass
    return [a for a in ACTIVOS if a in _OP.ACTIVES]


seleccion: list[str] = _cargar_seleccion()


def _candidatos_bot() -> list[str]:
    """Para el bot en modo AUTO: los 6 pares con mejor señal del último escaneo de 1 min."""
    filas = estado["resultados"].get(60) or []
    mejores = [f["activo"] for f in filas if "error" not in f and f.get("senal") != "ESPERAR"][:6]
    return mejores or _fuente.activos_validos(list(seleccion))[:6]


bot = Bot(_fuente, _candidatos_bot, UMBRAL)


def _escanear_una_vez(activos: list[str]) -> None:
    t0 = time.time()
    ahora = _fuente.hora_servidor()
    for tf in TIMEFRAMES:
        filas = []
        for activo in activos:
            try:
                velas = _fuente.velas(activo, tf, VELAS)
                # quitar la vela que todavía se está formando: la señal es para ESA vela
                velas = [v for v in velas if v["from"] + tf <= ahora + 1]
                if not velas:
                    filas.append({"activo": activo, "error": "sin velas"})
                    continue
                # Si la última vela es vieja el mercado está cerrado (ej. Forex normal el fin de semana)
                if ahora - velas[-1]["from"] > tf * 3:
                    filas.append({"activo": activo, "error": "mercado cerrado"})
                    continue
                r = analizar(velas, UMBRAL)
                r["activo"] = activo
                filas.append(r)
            except Exception as e:  # noqa: BLE001
                log.warning("%s %ss: %s", activo, tf, e)
                filas.append({"activo": activo, "error": str(e)[:120]})
        # Mejores oportunidades arriba: primero las que tienen señal, luego por fuerza
        orden_conf = {"alta": 0, "media": 1, "baja": 2}
        filas.sort(key=lambda f: (
            "error" in f,
            f.get("senal") == "ESPERAR",
            orden_conf.get(f.get("confianza", "baja"), 3),
            -abs(f.get("score", 0)),
        ))
        estado["resultados"][tf] = filas
    estado["ultimo_escaneo"] = int(time.time())
    estado["duracion_seg"] = round(time.time() - t0, 1)


def _bucle() -> None:
    while True:
        try:
            if not _fuente.conectado():
                ok, razon = _fuente.conectar()
                estado["conectado"] = ok
                estado["error"] = None if ok else f"No conectó: {razon}"
                if not ok:
                    log.error("conexión fallida: %s", razon)
                    time.sleep(30)
                    continue
                log.info("conectado a %s", _fuente.nombre)
            estado["saldo"] = _fuente.saldo()
            _escanear_una_vez(_fuente.activos_validos(list(seleccion)))
            estado["error"] = None
        except Exception as e:  # noqa: BLE001
            log.exception("error en el escaneo")
            estado["error"] = str(e)[:200]
            estado["conectado"] = False
        _despertar.wait(INTERVALO)  # se despierta antes si cambias los pares
        _despertar.clear()


app = FastAPI(title="Escáner IQ")
STATIC = Path(__file__).parent / "static"


@app.on_event("startup")
def _arrancar() -> None:
    threading.Thread(target=_bucle, daemon=True, name="escaner").start()


def _verificar(request: Request) -> None:
    if CLAVE_APP and request.headers.get("x-clave") != CLAVE_APP and request.query_params.get("clave") != CLAVE_APP:
        raise HTTPException(401, "clave incorrecta")


@app.get("/")
def inicio():
    return FileResponse(STATIC / "index.html")


@app.get("/api/estado")
def api_estado(request: Request):
    _verificar(request)
    return {**estado, "timeframes": TIMEFRAMES, "intervalo": INTERVALO,
            "resultados": {str(k): v for k, v in estado["resultados"].items()},
            "cuenta": _fuente.tipo_cuenta() if estado["conectado"] else None,
            "real_permitido": bool(CLAVE_APP), "pares": seleccion, "bot": bot.estado()}


async def _json(request: Request) -> dict:
    try:
        d = await request.json()
    except ValueError:
        raise HTTPException(400, "formato inválido") from None
    if not isinstance(d, dict):
        raise HTTPException(400, "formato inválido")
    return d


@app.post("/api/bot")
async def api_bot(request: Request):
    _verificar(request)
    d = await _json(request)
    accion = d.get("accion")
    if accion == "iniciar":
        if not estado["conectado"]:
            raise HTTPException(409, "Todavía no hay conexión con IQ Option")
        if _fuente.tipo_cuenta() == "REAL" and not CLAVE_APP:
            raise HTTPException(403, "Para operar en REAL primero pon CLAVE_APP en Railway")
        par = str(d.get("par", "AUTO")).upper()
        if par != "AUTO" and par not in _OP.ACTIVES:
            raise HTTPException(400, f"par desconocido: {par}")
        bot.iniciar(d)
    elif accion == "detener":
        bot.detener()
    elif accion == "reiniciar":
        bot.reiniciar_contadores()
    else:
        raise HTTPException(400, "acción inválida")
    return bot.estado()


@app.post("/api/cuenta")
async def api_cuenta(request: Request):
    _verificar(request)
    tipo = str((await _json(request)).get("tipo", "")).upper()
    if tipo not in ("PRACTICE", "REAL"):
        raise HTTPException(400, "tipo debe ser PRACTICE o REAL")
    if tipo == "REAL" and not CLAVE_APP:
        raise HTTPException(403, "Para usar la cuenta REAL primero pon CLAVE_APP en Railway")
    if bot.activo:
        bot.detener("Bot detenido porque cambiaste de cuenta")
    _fuente.cambiar_cuenta(tipo)
    estado["saldo"] = _fuente.saldo()
    return {"cuenta": _fuente.tipo_cuenta(), "saldo": estado["saldo"]}


@app.get("/api/activos")
def api_activos(request: Request):
    _verificar(request)
    return {"disponibles": DISPONIBLES, "seleccionados": seleccion}


@app.post("/api/activos")
async def guardar_activos(request: Request):
    _verificar(request)
    try:
        nuevos = await request.json()
    except ValueError:
        raise HTTPException(400, "formato inválido") from None
    if not isinstance(nuevos, list):
        raise HTTPException(400, "se espera una lista de pares")
    nuevos = [a for a in dict.fromkeys(str(x).upper() for x in nuevos) if a in _OP.ACTIVES]
    if not nuevos:
        raise HTTPException(400, "elige al menos un par")
    seleccion[:] = nuevos
    try:
        ARCHIVO_SEL.write_text(json.dumps(nuevos))
    except OSError as e:
        log.warning("no se pudo guardar la selección: %s", e)
    _despertar.set()  # escanear ya, sin esperar
    return {"seleccionados": seleccion}


@app.get("/salud")
def salud():
    return {"ok": True}
