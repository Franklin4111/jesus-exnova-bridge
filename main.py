
import os
import hmac
import time
import ssl
import threading
import multiprocessing as mp
from typing import Optional

import certifi
from fastapi import FastAPI, Header, HTTPException, Query

app = FastAPI(
    title="Jesus Trading Bot - Exnova Read-only Bridge",
    version="0.3.0"
)

BRIDGE_SECRET = os.getenv("BRIDGE_SECRET", "")
EXNOVA_EMAIL = os.getenv("EXNOVA_EMAIL", "")
EXNOVA_PASSWORD = os.getenv("EXNOVA_PASSWORD", "")

try:
    WORKER_TIMEOUT = max(
        10, min(int(os.getenv("WORKER_TIMEOUT_SECONDS", "35")), 90)
    )
except ValueError:
    WORKER_TIMEOUT = 35


def _worker(queue, email, password, asset, interval, count):
    """Conector aislado: solo lectura de velas, nunca órdenes."""

    client = None

    try:
        import exnovaapi.api as api_module
        import exnovaapi.constants as constants
        from exnovaapi.stable_api import Exnova

        # Reemplaza el inicio WebSocket inseguro de la biblioteca.
        def verified_start_websocket(api):
            gv = api_module.global_value

            gv.check_websocket_if_connect = None
            gv.check_websocket_if_error = False
            gv.websocket_error_reason = None

            api.websocket_client = api_module.WebsocketClient(api)

            ssl_options = {
                "cert_reqs": ssl.CERT_REQUIRED,
                "check_hostname": True,
                "ca_certs": certifi.where()
            }

            api.websocket_thread = threading.Thread(
                target=api.websocket.run_forever,
                kwargs={"sslopt": ssl_options},
                daemon=True
            )
            api.websocket_thread.start()

            deadline = time.monotonic() + 25

            while time.monotonic() < deadline:
                if gv.check_websocket_if_error:
                    return False, str(gv.websocket_error_reason)[:200]

                if gv.check_websocket_if_connect == 1:
                    return True, None

                if gv.check_websocket_if_connect == 0:
                    return False, "WebSocket desconectado."

                time.sleep(0.05)

            return False, "Tiempo agotado en conexión WebSocket."

        client = Exnova(
            email,
            password,
            active_account_type="PRACTICE"
        )

        # Forzar validación de certificados HTTPS.
        client.api.session.verify = certifi.where()

        # Forzar validación TLS también en WebSocket.
        client.api.start_websocket = (
            lambda: verified_start_websocket(client.api)
        )

        connected, reason = client.connect()

        if not connected:
            raise RuntimeError(
                "No se pudo conectar: " + str(reason)[:200]
            )

        # Seleccionar DEMO y verificar el modo real de la sesión.
        client.change_balance("PRACTICE")

        actual_mode = client.get_balance_mode()

        if actual_mode != "PRACTICE":
            raise RuntimeError(
                "No se pudo confirmar la cuenta DEMO. "
                "Lectura cancelada."
            )

        client.update_ACTIVES_OPCODE()

        active_list = getattr(constants, "ACTIVES", {})

        if asset not in active_list:
            raise RuntimeError("Activo no encontrado: " + asset)

        candles = client.get_candles(
            asset,
            interval,
            count,
            int(time.time())
        )

        if not isinstance(candles, list) or not candles:
            raise RuntimeError("Exnova no devolvió velas.")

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
            raise RuntimeError("No hay velas válidas.")

        queue.put({
            "ok": True,
            "source": "Exnova",
            "mode": actual_mode,
            "tradingEnabled": False,
            "asset": asset,
            "intervalSeconds": interval,
            "count": len(result),
            "candles": result
        })

    except Exception as exc:
        queue.put({
            "ok": False,
            "error": "Error de conexión o lectura.",
            "detail": str(exc)[:250]
        })

    finally:
        if client is not None:
            try:
                client.api.websocket.close()
            except Exception:
                pass


def require_secret(secret: Optional[str]):
    if not BRIDGE_SECRET:
        raise HTTPException(
            status_code=503,
            detail="BRIDGE_SECRET no está configurado."
        )

    if not secret or not hmac.compare_digest(
        secret, BRIDGE_SECRET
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
        "version": "0.3.0",
        "mode": "PRACTICE",
        "tradingEnabled": False
    }


@app.get("/health")
def health():
    return {
        "ok": True,
        "service": "exnova-read-only-bridge",
        "version": "0.3.0",
        "credentialsConfigured": bool(
            EXNOVA_EMAIL and EXNOVA_PASSWORD
        ),
        "mode": "PRACTICE",
        "tradingEnabled": False,
        "tlsVerification": "required"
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
            detail="Faltan las credenciales privadas."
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
        queue.close()

        raise HTTPException(
            status_code=504,
            detail="Tiempo agotado conectando con Exnova."
        )

    try:
        result = queue.get(timeout=3)
    except Exception:
        result = None
    finally:
        queue.close()

    if not isinstance(result, dict):
        raise HTTPException(
            status_code=502,
            detail="El conector no devolvió una respuesta válida."
        )

    if not result.get("ok"):
        raise HTTPException(
            status_code=502,
            detail=result
        )

    if result.get("mode") != "PRACTICE":
        raise HTTPException(
            status_code=403,
            detail="La cuenta no está confirmada como DEMO."
        )

    return result
