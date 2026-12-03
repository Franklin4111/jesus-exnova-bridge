
import os
import hmac
import time
import ssl
import threading
import multiprocessing as mp
from typing import Optional

import certifi
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse

app = FastAPI(
    title="Jesus Trading Bot - Exnova Read Only",
    version="0.4.0"
)

BRIDGE_SECRET = os.getenv("BRIDGE_SECRET", "")
EXNOVA_EMAIL = os.getenv("EXNOVA_EMAIL", "")
EXNOVA_PASSWORD = os.getenv("EXNOVA_PASSWORD", "")

WATCHLIST = [
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF",
    "AUDUSD", "USDCAD", "NZDUSD", "EURJPY",
    "GBPJPY", "EURGBP", "EURCHF", "AUDCAD",
    "USDRUB", "USDNOK", "USDSEK", "USDTRY",
    "EURSEK", "EURNOK", "USDMXN", "USDINR"
]

try:
    WORKER_TIMEOUT = max(
        10, min(int(os.getenv("WORKER_TIMEOUT_SECONDS", "45")), 90)
    )
except ValueError:
    WORKER_TIMEOUT = 45


def _worker(queue, email, password, asset, interval, count, mode):
    client = None

    try:
        import exnovaapi.api as api_module
        import exnovaapi.constants as constants
        import exnovaapi.global_value as global_value

        from exnovaapi.stable_api import Exnova
        from exnovaapi.ws.client import WebsocketClient

        # Aplicar TLS verificado al crear cada API HTTP.
        original_init = api_module.ExnovaAPI.__init__

        def secure_init(self, *args, **kwargs):
            original_init(self, *args, **kwargs)
            self.session.verify = certifi.where()

        api_module.ExnovaAPI.__init__ = secure_init

        # Sustituir WebSocket inseguro de la biblioteca.
        def verified_start_websocket(api):
            global_value.check_websocket_if_connect = None
            global_value.check_websocket_if_error = False
            global_value.websocket_error_reason = None

            api.websocket_client = WebsocketClient(api)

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
                if global_value.check_websocket_if_error:
                    return False, str(
                        global_value.websocket_error_reason
                    )[:200]

                if global_value.check_websocket_if_connect == 1:
                    return True, None

                if global_value.check_websocket_if_connect == 0:
                    return False, "WebSocket desconectado."

                time.sleep(0.05)

            return False, "Tiempo agotado en WebSocket."

        api_module.ExnovaAPI.start_websocket = verified_start_websocket

        if mode not in ("REAL", "PRACTICE"):
            raise RuntimeError("Modo de cuenta no permitido.")

        client = Exnova(
            email,
            password,
            active_account_type=mode
        )

        connected, reason = client.connect()

        if not connected:
            raise RuntimeError(
                "Conexión fallida: " + str(reason)[:200]
            )

        client.change_balance(mode)

        actual_mode = client.get_balance_mode()

        if actual_mode != mode:
            raise RuntimeError(
                "No se confirmó el modo solicitado. Lectura cancelada."
            )

        client.update_ACTIVES_OPCODE()

        active_list = getattr(constants, "ACTIVES", {})

        if asset not in active_list:
            raise RuntimeError("Mercado no encontrado: " + asset)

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
        "version": "0.4.0",
        "modes": ["REAL", "PRACTICE"],
        "tradingEnabled": False
    }


@app.get("/health")
def health():
    return {
        "ok": True,
        "service": "exnova-read-only-bridge",
        "version": "0.4.0",
        "credentialsConfigured": bool(
            EXNOVA_EMAIL and EXNOVA_PASSWORD
        ),
        "modes": ["REAL", "PRACTICE"],
        "tradingEnabled": False,
        "tlsVerification": "configured"
    }


@app.get("/markets")
def markets(
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)

    try:
        import exnovaapi.constants as constants

        active_list = constants.ACTIVES

        return {
            "ok": True,
            "markets": [
                name for name in WATCHLIST
                if name in active_list
            ],
            "count": len([
                name for name in WATCHLIST
                if name in active_list
            ])
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc)[:200]
        )


@app.get("/candles")
def candles(
    asset: str = Query("EURUSD", min_length=3, max_length=30),
    interval: int = Query(60, ge=1, le=86400),
    count: int = Query(100, ge=1, le=500),
    mode: str = Query("PRACTICE"),
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)

    if not EXNOVA_EMAIL or not EXNOVA_PASSWORD:
        raise HTTPException(
            status_code=503,
            detail="Faltan las credenciales privadas."
        )

    mode = mode.strip().upper()

    if mode not in ("REAL", "PRACTICE"):
        raise HTTPException(
            status_code=400,
            detail="Modo inválido. Usa REAL o PRACTICE."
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
            count,
            mode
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

    if result.get("mode") != mode:
        raise HTTPException(
            status_code=403,
            detail="El modo de cuenta no coincide."
        )

    return result


@app.get("/test", response_class=HTMLResponse)
def test_page():
    return """
<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Jesus Trading Bot</title>
<style>
body {
    background:#101323;
    color:white;
    font-family:Arial,sans-serif;
    padding:22px;
    text-align:center;
}
input,button,select {
    width:100%;
    box-sizing:border-box;
    padding:15px;
    margin:10px 0;
    border-radius:10px;
}
input,select {
    background:#202943;
    color:white;
    border:1px solid #555;
}
button {
    background:#7357ff;
    color:white;
    border:0;
    font-weight:bold;
}
pre {
    white-space:pre-wrap;
    overflow-wrap:anywhere;
    text-align:left;
    background:#202943;
    padding:12px;
    border-radius:10px;
}
</style>
</head>
<body>
<h2>Jesus Trading Bot</h2>
<h3>Conector Exnova - Solo lectura</h3>

<input id="secret" type="password"
placeholder="BRIDGE_SECRET">

<select id="mode">
<option value="PRACTICE">DEMO</option>
<option value="REAL">REAL</option>
</select>

<select id="asset">
<option>EURUSD</option>
<option>GBPUSD</option>
<option>USDJPY</option>
<option>USDCHF</option>
<option>AUDUSD</option>
<option>USDCAD</option>
<option>NZDUSD</option>
<option>EURJPY</option>
<option>GBPJPY</option>
<option>EURGBP</option>
<option>EURCHF</option>
<option>AUDCAD</option>
<option>USDRUB</option>
<option>USDNOK</option>
<option>USDSEK</option>
<option>USDTRY</option>
<option>EURSEK</option>
<option>EURNOK</option>
<option>USDMXN</option>
<option>USDINR</option>
</select>

<button onclick="checkCandles()">CONSULTAR 30 VELAS</button>
<pre id="result">Esperando prueba...</pre>

<script>
async function checkCandles() {
    const secret = document.getElementById("secret").value;
    const mode = document.getElementById("mode").value;
    const asset = document.getElementById("asset").value;
    const output = document.getElementById("result");

    if (!secret) {
        output.textContent = "Introduce tu clave secreta.";
        return;
    }

    output.textContent = "Consultando Exnova...";

    try {
        const url = "/candles?asset=" +
            encodeURIComponent(asset) +
            "&interval=60&count=30&mode=" + mode;

        const response = await fetch(url, {
            headers: {"X-Bridge-Secret": secret}
        });

        const data = await response.json();
        output.textContent = JSON.stringify(data, null, 2);

    } catch (error) {
        output.textContent = "Error: " + error.message;
    }
}
</script>
</body>
</html>
"""
