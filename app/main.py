"""Servidor del escáner: escanea en segundo plano y sirve la pantalla para el celular."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.analisis import analizar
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


def _escanear_una_vez(activos: list[str]) -> None:
    t0 = time.time()
    ahora = _fuente.hora_servidor()
    for tf in TIMEFRAMES:
        filas = []
        for activo in activos:
            try:
                velas = _fuente.velas(activo, tf, VELAS)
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
    activos: list[str] = []
    while True:
        try:
            if not _fuente.conectado() or not activos:
                ok, razon = _fuente.conectar()
                estado["conectado"] = ok
                estado["error"] = None if ok else f"No conectó: {razon}"
                if not ok:
                    log.error("conexión fallida: %s", razon)
                    time.sleep(30)
                    continue
                activos = _fuente.activos_validos(ACTIVOS)
                log.info("conectado a %s, escaneando %d activos", _fuente.nombre, len(activos))
            estado["saldo"] = _fuente.saldo()
            _escanear_una_vez(activos)
            estado["error"] = None
        except Exception as e:  # noqa: BLE001
            log.exception("error en el escaneo")
            estado["error"] = str(e)[:200]
            estado["conectado"] = False
        time.sleep(INTERVALO)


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
            "resultados": {str(k): v for k, v in estado["resultados"].items()}}


@app.get("/salud")
def salud():
    return {"ok": True}
