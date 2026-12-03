
import os
import hmac
import time
import multiprocessing as mp
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Query

app = FastAPI(
    title="Jesus Trading Bot - Exnova Read-only Bridge",
    version="0.2.0"
)

BRIDGE_SECRET = os.getenv("BRIDGE_SECRET", "")
EXNOVA_EMAIL = os.getenv("EXNOVA_EMAIL", "")
EXNOVA_PASSWORD = os.getenv("EXNOVA_PASSWORD", "")

WORKER_TIMEOUT = max(
    10,
    min(int(os.getenv("WORKER_TIMEOUT_SECONDS", "35")), 90)
)


def _worker(queue, email, password, asset, interval, count):
    """Proceso aislado. Solo solicita velas. Nunca ejecuta órdenes."""

    client = None

    try:
        # No modificar archivos de la biblioteca.
        # No desactivar la validación TLS.
        from exnovaapi.stable_api import Exnova
        import exnovaapi.constants as constants

        client = Exnova(
            email,
            password,
            active_account_type="PRACTICE"
        )

        connected, reason = client.connect()

        if not connected:
            queue.put({
                "ok": False,
                "error": "No se pudo establecer conexión con Exnova.",
                "detail": str(reason)[:200]
            })
            return

        client.update_ACTIVES_OPCODE()

        active_list = getattr(constants, "ACTIVES", {})

        if asset not in active_list:
            queue.put({
                "ok": False,
                "error": "Activo no encontrado.",
                "asset": asset
            })
            return

        candles = client.get_candles(
            asset,
            interval,
            count,
            int(time.time())
        )

        if not isinstance(candles, list) or not candles:
            queue.put({
                "ok": False,
                "error": "Exnova no devolvió velas."
            })
            return

        result = []

        for candle in candles[-count:]:
            if not isinstance(candle, dict):
                continue

            result.append({
                "time": candle.get("from", candle.get("at")),
                "open": candle.get("open"),
                "close": candle.get("close"),
                "high": candle.get("max", candle.get("high")),
                "low": candle.get("min", candle.get("low")),
                "volume": candle.get("volume")
            })

        if not result:
            queue.put({
                "ok": False,
                "error": "La respuesta no contiene velas válidas."
            })
            return

        queue.put({
            "ok": True,
            "source": "Exnova",
            "requestedMode": "PRACTICE",
            "asset": asset,
            "intervalSeconds": interval,
            "count": len(result),
            "candles": result
        })

    except Exception as exc:
        queue.put({
            "ok": False,
            "error": "Error de conexión o lectura.",
            "detail": str(exc)[:200]
        })

    finally:
        if client is not None:
            try:
                client.api.close()
            except Exception:
                pass


def require_secret(secret: Optional[str]):
    if not BRIDGE_SECRET:
        raise HTTPException(
            status_code=503,
            detail="BRIDGE_SECRET no está configurado."
        )

    if not secret or not hmac.compare_digest(
        secret,
        BRIDGE_SECRET
    ):
        raise HTTPException(
            status_code=401,
            detail="No autorizado."
        )


@app.get("/")
def home():
    return {
        "service": "Jesus Trading Bot - Exnova Bridge",
        "status": "online",
        "mode": "PRACTICE",
        "tradingEnabled": False
    }


@app.get("/health")
def health():
    return {
        "ok": True,
        "service": "exnova-read-only-bridge",
        "version": "0.2.0",
        "credentialsConfigured": bool(
            EXNOVA_EMAIL and EXNOVA_PASSWORD
        ),
        "mode": "PRACTICE",
        "tradingEnabled": False
    }


@app.get("/candles")
def candles(
    asset: str = Query("EURUSD", min_length=3, max_length=30),
    interval: int = Query(60, ge=1, le=86400),
    count: int = Query(100, ge=1, le=500),
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)

    if not EXNOVA_EMAIL or not EXNOVA_PASSWORD:
        raise HTTPException(
            status_code=503,
            detail="Faltan las credenciales privadas de Exnova."
        )

    asset = asset.strip().upper()

    ctx = mp.get_context("spawn")
    queue = ctx.Queue()

    process = ctx.Process(
        target=_worker,
        args=(
            queue,
            EXNOVA_EMAIL,
            EXNOVA_PASSWORD,
            asset,
            interval,
            count
        ),
        daemon=True
    )

    process.start()
    process.join(WORKER_TIMEOUT)

    if process.is_alive():
        process.terminate()
        process.join(3)

        raise HTTPException(
            status_code=504,
            detail="Tiempo agotado conectando con Exnova."
        )

    try:
        if queue.empty():
            raise HTTPException(
                status_code=502,
                detail="El proceso terminó sin devolver datos."
            )

        result = queue.get(timeout=2)

    except Exception:
        raise HTTPException(
            status_code=502,
            detail="No se pudo recibir la respuesta del conector."
        )

    finally:
        queue.close()
        queue.join_thread()

    if not result.get("ok"):
        raise HTTPException(
            status_code=502,
            detail=result
        )

    return result
