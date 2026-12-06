
from __future__ import annotations

import os
import hmac
import time
import ssl
import threading
import multiprocessing as mp
from typing import Optional, Any

import certifi
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse

APP_VERSION = "0.5.0"
REFRESH_SECONDS = 60
CANDLE_INTERVAL = 60
CANDLE_COUNT = 100

app = FastAPI(
    title="JESUS EXNOVA - DEMO ONLY",
    version=APP_VERSION
)

BRIDGE_SECRET = os.getenv("BRIDGE_SECRET", "").strip()
EXNOVA_EMAIL = os.getenv("EXNOVA_EMAIL", "").strip()
EXNOVA_PASSWORD = os.getenv("EXNOVA_PASSWORD", "")

WATCHLIST = [
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF",
    "AUDUSD", "USDCAD", "NZDUSD", "EURJPY",
    "GBPJPY", "EURGBP", "EURCHF", "AUDCAD"
]

try:
    WORKER_TIMEOUT = max(
        15,
        min(int(os.getenv("WORKER_TIMEOUT_SECONDS", "45")), 90)
    )
except ValueError:
    WORKER_TIMEOUT = 45


# ---------------------------------------------------------
# SEGURIDAD: SOLO DEMO / PRACTICE
# ---------------------------------------------------------

def require_secret(secret: Optional[str]) -> None:
    if not BRIDGE_SECRET:
        raise HTTPException(
            status_code=503,
            detail="BRIDGE_SECRET no está configurado en Render."
        )

    if not secret or not hmac.compare_digest(secret, BRIDGE_SECRET):
        raise HTTPException(
            status_code=401,
            detail="Clave de acceso incorrecta."
        )


# ---------------------------------------------------------
# PROCESO AISLADO DE CONEXIÓN CON EXNOVA
# ---------------------------------------------------------

def _worker(queue, email, password, asset, interval, count):
    client = None

    try:
        import exnovaapi.api as api_module
        import exnovaapi.constants as constants
        import exnovaapi.global_value as global_value

        from exnovaapi.stable_api import Exnova
        from exnovaapi.ws.client import WebsocketClient

        # Verificación TLS para las conexiones HTTP.
        original_init = api_module.ExnovaAPI.__init__

        def secure_init(self, *args, **kwargs):
            original_init(self, *args, **kwargs)
            self.session.verify = certifi.where()

        api_module.ExnovaAPI.__init__ = secure_init

        # WebSocket con certificados verificados.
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
                    return (
                        False,
                        str(global_value.websocket_error_reason)[:200]
                    )

                if global_value.check_websocket_if_connect == 1:
                    return True, None

                if global_value.check_websocket_if_connect == 0:
                    return False, "WebSocket desconectado."

                time.sleep(0.05)

            return False, "Tiempo agotado esperando WebSocket."

        api_module.ExnovaAPI.start_websocket = verified_start_websocket

        # No se permite seleccionar REAL.
        client = Exnova(
            email,
            password,
            active_account_type="PRACTICE"
        )

        connected, reason = client.connect()

        if not connected:
            raise RuntimeError(
                "No se pudo conectar: " + str(reason)[:200]
            )

        client.change_balance("PRACTICE")

        actual_mode = client.get_balance_mode()

        if str(actual_mode).upper() != "PRACTICE":
            raise RuntimeError(
                "No se confirmó la cuenta DEMO. Lectura cancelada."
            )

        client.update_ACTIVES_OPCODE()

        active_list = getattr(constants, "ACTIVES", {})

        if asset not in active_list:
            raise RuntimeError(
                "El mercado no aparece disponible en Exnova: " + asset
            )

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

            try:
                candle_time = candle.get("from", candle.get("at"))

                item = {
                    "time": int(float(candle_time)),
                    "open": float(candle["open"]),
                    "close": float(candle["close"]),
                    "high": float(candle.get("max", candle.get("high"))),
                    "low": float(candle.get("min", candle.get("low"))),
                    "volume": candle.get("volume")
                }

                result.append(item)

            except (TypeError, ValueError, KeyError):
                continue

        result.sort(key=lambda x: x["time"])

        # Eliminar velas duplicadas.
        unique = {}
        for candle in result:
            unique[candle["time"]] = candle

        result = list(unique.values())

        if not result:
            raise RuntimeError("No hay velas válidas.")

        queue.put({
            "ok": True,
            "source": "Exnova",
            "mode": "PRACTICE",
            "tradingEnabled": False,
            "asset": asset,
            "intervalSeconds": interval,
            "candles": result
        })

    except Exception as exc:
        queue.put({
            "ok": False,
            "error": "Error al conectar o leer Exnova.",
            "detail": str(exc)[:250]
        })

    finally:
        if client is not None:
            try:
                client.api.websocket.close()
            except Exception:
                pass


# ---------------------------------------------------------
# LECTURA DE VELAS CON TIEMPO LÍMITE
# ---------------------------------------------------------

def read_demo_candles(
    asset: str,
    interval: int = CANDLE_INTERVAL,
    count: int = CANDLE_COUNT
) -> dict[str, Any]:

    if not EXNOVA_EMAIL or not EXNOVA_PASSWORD:
        raise HTTPException(
            status_code=503,
            detail="Faltan EXNOVA_EMAIL o EXNOVA_PASSWORD en Render."
        )

    asset = asset.strip().upper()

    if asset not in WATCHLIST:
        raise HTTPException(
            status_code=400,
            detail="Mercado no incluido en la lista permitida."
        )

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
            detail="Exnova tardó demasiado. No se mostrará una señal antigua."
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
            detail=result.get("detail", "Error leyendo Exnova.")
        )

    if result.get("mode") != "PRACTICE":
        raise HTTPException(
            status_code=403,
            detail="La cuenta no está confirmada como DEMO."
        )

    return result


# ---------------------------------------------------------
# INDICADORES TÉCNICOS
# ---------------------------------------------------------

def ema(values: list[float], period: int) -> float:
    if len(values) < period:
        raise ValueError("No hay suficientes datos para EMA.")

    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = (value * multiplier) + (result * (1 - multiplier))

    return result


def rsi(values: list[float], period: int = 14) -> float:
    if len(values) <= period:
        raise ValueError("No hay suficientes datos para RSI.")

    gains = []
    losses = []

    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        average_gain = (
            (average_gain * (period - 1)) + gains[i]
        ) / period

        average_loss = (
            (average_loss * (period - 1)) + losses[i]
        ) / period

    if average_loss == 0:
        return 100.0

    rs = average_gain / average_loss
    return 100 - (100 / (1 + rs))


def calculate_analysis(candles: list[dict]) -> dict[str, Any]:
    now = int(time.time())

    # Solo se analizan velas que ya cerraron.
    closed = [
        c for c in candles
        if int(c["time"]) + CANDLE_INTERVAL <= now
    ]

    if len(closed) < 55:
        raise ValueError("No hay 55 velas cerradas para analizar.")

    latest = closed[-1]
    age = now - (int(latest["time"]) + CANDLE_INTERVAL)

    # Si los datos están atrasados, no se genera señal.
    if age > CANDLE_INTERVAL * 2:
        raise ValueError("Las velas están atrasadas. SIN DATOS.")

    closes = [float(c["close"]) for c in closed]

    ema9 = ema(closes, 9)
    ema21 = ema(closes, 21)
    ema50 = ema(closes, 50)
    rsi14 = rsi(closes, 14)

    # MACD 12/26 y línea de señal 9.
    macd_values = []

    for i in range(26, len(closes) + 1):
        segment = closes[:i]
        macd_values.append(
            ema(segment, 12) - ema(segment, 26)
        )

    macd_line = macd_values[-1]
    macd_signal = ema(macd_values, 9)

    price = closes[-1]

    signal = "ESPERAR"
    trend = "LATERAL"
    reason = "Los indicadores no están alineados."

    bullish = (
        ema9 > ema21 > ema50
        and macd_line > macd_signal
        and price > ema9
        and 50 <= rsi14 <= 70
    )

    bearish = (
        ema9 < ema21 < ema50
        and macd_line < macd_signal
        and price < ema9
        and 30 <= rsi14 <= 50
    )

    if ema9 > ema21 > ema50:
        trend = "ALCISTA"
    elif ema9 < ema21 < ema50:
        trend = "BAJISTA"

    if bullish:
        signal = "COMPRA"
        reason = (
            "EMA 9, 21 y 50 alineadas al alza; "
            "MACD confirma y RSI está en rango."
        )

    elif bearish:
        signal = "VENTA"
        reason = (
            "EMA 9, 21 y 50 alineadas a la baja; "
            "MACD confirma y RSI está en rango."
        )

    return {
        "signal": signal,
        "trend": trend,
        "reason": reason,
        "price": price,
        "indicators": {
            "rsi14": round(rsi14, 2),
            "ema9": round(ema9, 6),
            "ema21": round(ema21, 6),
            "ema50": round(ema50, 6),
            "macd": round(macd_line, 8),
            "macdSignal": round(macd_signal, 8)
        },
        "lastCandleTime": int(latest["time"]),
        "candleAgeSeconds": age,
        "closedCandles": len(closed)
    }


# ---------------------------------------------------------
# RUTAS DE ESTADO
# ---------------------------------------------------------

@app.get("/")
def home():
    return {
        "app": "JESUS EXNOVA",
        "status": "online",
        "version": APP_VERSION,
        "accountMode": "PRACTICE_ONLY",
        "tradingEnabled": False,
        "refreshSeconds": REFRESH_SECONDS,
        "message": "Conector de lectura y análisis. Sin operaciones."
    }


@app.get("/health")
def health():
    return {
        "ok": True,
        "app": "JESUS EXNOVA",
        "version": APP_VERSION,
        "credentialsConfigured": bool(
            EXNOVA_EMAIL and EXNOVA_PASSWORD
        ),
        "bridgeSecretConfigured": bool(BRIDGE_SECRET),
        "accountMode": "PRACTICE_ONLY",
        "tradingEnabled": False,
        "refreshSeconds": REFRESH_SECONDS,
        "tlsVerification": "enabled"
    }


@app.get("/markets")
def markets(
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)

    return {
        "ok": True,
        "markets": WATCHLIST,
        "count": len(WATCHLIST),
        "note": "Lista permitida; disponibilidad real se comprueba al consultar."
    }


# ---------------------------------------------------------
# ENDPOINT DE VELAS
# ---------------------------------------------------------

@app.get("/candles")
def candles(
    asset: str = Query("EURUSD", min_length=3, max_length=12),
    interval: int = Query(60, ge=60, le=3600),
    count: int = Query(100, ge=55, le=200),
    mode: str = Query("PRACTICE"),
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)

    if mode.strip().upper() != "PRACTICE":
        raise HTTPException(
            status_code=403,
            detail="Este servidor solo permite DEMO / PRACTICE."
        )

    return read_demo_candles(
        asset=asset,
        interval=interval,
        count=count
    )


# ---------------------------------------------------------
# ENDPOINT DE ANÁLISIS
# ---------------------------------------------------------

@app.get("/analyze")
def analyze(
    asset: str = Query("EURUSD", min_length=3, max_length=12),
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)

    data = read_demo_candles(
        asset=asset,
        interval=CANDLE_INTERVAL,
        count=CANDLE_COUNT
    )

    try:
        analysis = calculate_analysis(data["candles"])
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="SIN DATOS: " + str(exc)[:200]
        )

    return {
        "ok": True,
        "app": "JESUS EXNOVA",
        "version": APP_VERSION,
        "asset": data["asset"],
        "source": "Exnova",
        "mode": "PRACTICE",
        "tradingEnabled": False,
        "refreshSeconds": REFRESH_SECONDS,
        "updatedAt": int(time.time()),
        **analysis
    }


# ---------------------------------------------------------
# PÁGINA DE PRUEBA CON ACTUALIZACIÓN AUTOMÁTICA
# ---------------------------------------------------------

@app.get("/test", response_class=HTMLResponse)
def test_page():
    return """
<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>JESUS EXNOVA</title>
<style>
* { box-sizing: border-box; }

body {
    margin: 0;
    padding: 20px;
    background: #0b1020;
    color: #f4f5ff;
    font-family: Arial, sans-serif;
}

.container {
    max-width: 520px;
    margin: auto;
}

.panel {
    background: #151d35;
    border: 1px solid #293454;
    border-radius: 18px;
    padding: 18px;
    margin-bottom: 14px;
}

h1 {
    text-align: center;
    color: #a995ff;
    margin-bottom: 5px;
}

.subtitle {
    text-align: center;
    color: #9ba8c7;
    margin-top: 0;
}

input, select, button {
    width: 100%;
    padding: 14px;
    margin: 8px 0;
    border-radius: 10px;
    border: 1px solid #344263;
    background: #202b49;
    color: white;
    font-size: 15px;
}

button {
    background: #7658ff;
    border: 0;
    font-weight: bold;
    cursor: pointer;
}

.signal {
    text-align: center;
    font-size: 34px;
    font-weight: bold;
    padding: 22px 8px;
    border-radius: 14px;
    background: #202b49;
    margin: 12px 0;
}

.buy { color: #38e69b; }
.sell { color: #ff647d; }
.wait { color: #ffd166; }
.error { color: #ff647d; }

.info {
    color: #b9c5df;
    line-height: 1.8;
    overflow-wrap: anywhere;
}

.small {
    color: #8795b5;
    font-size: 12px;
    text-align: center;
}

</style>
</head>
<body>
<div class="container">

<h1>JESUS EXNOVA</h1>
<p class="subtitle">Análisis de mercado · Solo DEMO</p>

<div class="panel">
    <label>Clave BRIDGE_SECRET</label>
    <input id="secret" type="password" autocomplete="off"
    placeholder="Introduce tu clave privada">

    <label>Mercado</label>
    <select id="asset">
        <option value="EURUSD">EUR/USD</option>
        <option value="GBPUSD">GBP/USD</option>
        <option value="USDJPY">USD/JPY</option>
        <option value="USDCHF">USD/CHF</option>
        <option value="AUDUSD">AUD/USD</option>
        <option value="USDCAD">USD/CAD</option>
        <option value="NZDUSD">NZD/USD</option>
        <option value="EURJPY">EUR/JPY</option>
        <option value="GBPJPY">GBP/JPY</option>
        <option value="EURGBP">EUR/GBP</option>
        <option value="EURCHF">EUR/CHF</option>
        <option value="AUDCAD">AUD/CAD</option>
    </select>

    <button id="start" onclick="startAnalysis()">
        INICIAR ANÁLISIS
    </button>
</div>

<div class="panel">
    <div class="small" id="connection">ESPERANDO CONEXIÓN</div>
    <div class="signal wait" id="signal">SIN DATOS</div>
    <div class="info" id="details">
        Introduce tu clave y pulsa iniciar.
    </div>
    <div class="small" id="refresh">
        Actualización automática: cada 60 segundos
    </div>
</div>

<p class="small">
    Solo lectura · Sin operaciones · No es una garantía de resultados
</p>

</div>

<script>
let timer = null;
let busy = false;

function showNoData(message) {
    const signal = document.getElementById("signal");
    signal.textContent = "SIN DATOS";
    signal.className = "signal error";

    document.getElementById("connection").textContent =
        "CONEXIÓN O DATOS NO DISPONIBLES";

    document.getElementById("details").textContent =
        message || "No se pudo obtener información actual.";
}

async function updateAnalysis() {
    if (busy) return;

    const secret = document.getElementById("secret").value.trim();
    const asset = document.getElementById("asset").value;

    if (!secret) {
        showNoData("Introduce BRIDGE_SECRET.");
        return;
    }

    busy = true;

    // Borrar la señal anterior mientras se consulta.
    showNoData("Consultando Exnova DEMO...");

    document.getElementById("connection").textContent =
        "CONSULTANDO SERVIDOR";

    try {
        const response = await fetch(
            "/analyze?asset=" + encodeURIComponent(asset),
            {
                method: "GET",
                cache: "no-store",
                headers: {
                    "X-Bridge-Secret": secret
                }
            }
        );

        const data = await response.json();

        if (!response.ok || !data.ok) {
            throw new Error(
                data.detail || "No se pudo completar el análisis."
            );
        }

        const signal = document.getElementById("signal");
        signal.textContent = data.signal;

        if (data.signal === "COMPRA") {
            signal.className = "signal buy";
        } else if (data.signal === "VENTA") {
            signal.className = "signal sell";
        } else {
            signal.className = "signal wait";
        }

        document.getElementById("connection").textContent =
            "CONECTADO · DEMO · " + data.asset;

        const i = data.indicators;

        document.getElementById("details").innerHTML =
            "Tendencia: " + data.trend +
            "<br>Precio: " + data.price +
            "<br>RSI 14: " + i.rsi14 +
            "<br>EMA 9: " + i.ema9 +
            "<br>EMA 21: " + i.ema21 +
            "<br>EMA 50: " + i.ema50 +
            "<br>MACD: " + i.macd +
            "<br>MACD señal: " + i.macdSignal +
            "<br>Motivo: " + data.reason +
            "<br>Última vela: " +
            new Date(data.lastCandleTime * 1000).toLocaleString();

        document.getElementById("refresh").textContent =
            "Última consulta: " +
            new Date(data.updatedAt * 1000).toLocaleTimeString() +
            " · Próxima consulta en 60 segundos";

    } catch (error) {
        showNoData(error.message);
    } finally {
        busy = false;
    }
}

function startAnalysis() {
    if (timer) {
        clearInterval(timer);
        timer = null;
    }

    updateAnalysis();

    timer = setInterval(updateAnalysis, 60000);
}

document.getElementById("asset").addEventListener("change", function() {
    if (timer) {
        updateAnalysis();
    }
});
</script>
</body>
</html>
"""


@app.get("/robots.txt")
def robots():
    return JSONResponse(
        content={"message": "Private API. No indexing."},
        headers={"Cache-Control": "no-store"}
    )
