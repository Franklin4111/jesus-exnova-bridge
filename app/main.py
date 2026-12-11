"""Jesús Option: eliges un mercado, le das Analizar y te dice si sube o baja en la próxima vela de 1 minuto."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.analisis import analizar_completo
from app.broker import crear_fuente
from app.mercados import catalogo, clasificar

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("jesus-option")

UMBRAL = float(os.getenv("UMBRAL", "0.08"))
CLAVE_APP = os.getenv("CLAVE_APP", "")  # si la pones, la página la pide

estado: dict = {"fuente": None, "conectado": False, "error": None, "saldo": None,
                "abiertos": None, "pagos": {}, "abiertos_t": 0}
_fuente = crear_fuente()
estado["fuente"] = _fuente.nombre


def _bucle() -> None:
    """Mantiene la conexión, el saldo y la lista de mercados abiertos al día."""
    while True:
        try:
            if not _fuente.conectado():
                ok, razon = _fuente.conectar()
                estado["conectado"] = ok
                estado["error"] = None if ok else f"No se pudo conectar: {razon}"
                if not ok:
                    log.error("conexión fallida: %s", razon)
                    time.sleep(30)
                    continue
                log.info("conectado a %s", _fuente.nombre)
            estado["conectado"] = True
            estado["saldo"] = _fuente.saldo()
            if time.time() - estado["abiertos_t"] > 600:  # cada 10 min
                ab = _fuente.abiertos()
                if ab is not None:
                    estado["abiertos"] = ab
                pg = _fuente.pagos()
                if pg:
                    estado["pagos"] = pg
                estado["abiertos_t"] = time.time()
            estado["error"] = None
        except Exception as e:  # noqa: BLE001
            log.exception("error de conexión")
            estado["error"] = str(e)[:200]
            estado["conectado"] = False
        time.sleep(10)


app = FastAPI(title="Jesús Option")
STATIC = Path(__file__).parent / "static"


@app.on_event("startup")
def _arrancar() -> None:
    threading.Thread(target=_bucle, daemon=True, name="conexion").start()


def _verificar(request: Request) -> None:
    if CLAVE_APP and request.headers.get("x-clave") != CLAVE_APP:
        raise HTTPException(401, "clave incorrecta")


async def _json(request: Request) -> dict:
    try:
        d = await request.json()
    except ValueError:
        raise HTTPException(400, "formato inválido") from None
    if not isinstance(d, dict):
        raise HTTPException(400, "formato inválido")
    return d


@app.get("/")
def inicio():
    return FileResponse(STATIC / "index.html")


@app.get("/api/estado")
def api_estado(request: Request):
    _verificar(request)
    return {"fuente": estado["fuente"], "conectado": estado["conectado"], "error": estado["error"],
            "saldo": estado["saldo"], "cuenta": _fuente.tipo_cuenta() if estado["conectado"] else None,
            "hora_servidor": _fuente.hora_servidor()}


@app.get("/api/mercados")
def api_mercados(request: Request):
    _verificar(request)
    return {"grupos": catalogo(estado["abiertos"]), "sabe_abiertos": estado["abiertos"] is not None}


@app.post("/api/analizar")
async def api_analizar(request: Request):
    _verificar(request)
    activo = str((await _json(request)).get("activo", "")).upper()
    if not estado["conectado"]:
        raise HTTPException(409, "Todavía no hay conexión con IQ Option. Espera unos segundos.")
    try:
        velas_1m = _fuente.velas(activo, 60, 500)
        velas_5m = _fuente.velas(activo, 300, 150)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"No llegaron los datos de {activo}: {e}") from None

    ahora = _fuente.hora_servidor()
    if not velas_1m or ahora - velas_1m[-1]["from"] > 180:
        raise HTTPException(409, f"{clasificar(activo)[1]} está cerrado ahora. Elige otro mercado.")
    # La vela que se está formando cuenta como la última: la predicción es para la SIGUIENTE vela.
    # 5 min: solo velas cerradas.
    velas_5m = [v for v in velas_5m if v["from"] + 300 <= ahora + 1]

    r = analizar_completo(velas_1m, velas_5m, UMBRAL)
    if "error" in r:
        raise HTTPException(409, f"No hay suficientes datos de {activo} ({r['error']}).")
    pago = estado["pagos"].get(activo)
    seg = ahora % 60
    r.update({
        "activo": activo, "nombre": clasificar(activo)[1], "grupo": clasificar(activo)[0],
        "pago": round(pago * 100) if pago else None,
        "segundos_para_vela": 60 - seg,
        "hora": ahora,
        "ultimas_velas": [{"o": v["open"], "c": v["close"], "h": v["max"], "l": v["min"]} for v in velas_1m[-40:]],
    })
    return r


@app.post("/api/cuenta")
async def api_cuenta(request: Request):
    _verificar(request)
    tipo = str((await _json(request)).get("tipo", "")).upper()
    if tipo not in ("PRACTICE", "REAL"):
        raise HTTPException(400, "tipo debe ser PRACTICE o REAL")
    try:
        _fuente.cambiar_cuenta(tipo)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"No se pudo cambiar de cuenta: {e}") from None
    estado["saldo"] = _fuente.saldo()
    return {"cuenta": _fuente.tipo_cuenta(), "saldo": estado["saldo"]}


@app.get("/salud")
def salud():
    return {"ok": True}
