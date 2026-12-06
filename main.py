
from __future__ import annotations

import os
import hmac
import hashlib
import json
import time
import ssl
import threading
import multiprocessing as mp
from pathlib import Path
from typing import Optional, Any
from urllib.parse import parse_qsl
from urllib.request import Request, urlopen

import certifi
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse

APP_VERSION = "0.6.1"
REFRESH_SECONDS = 60
CANDLE_INTERVAL = 60
CANDLE_COUNT = 100

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(
    title="JESUS EXNOVA - TELEGRAM MINI APP",
    version=APP_VERSION
)

BRIDGE_SECRET = os.getenv("BRIDGE_SECRET", "").strip()
EXNOVA_EMAIL = os.getenv("EXNOVA_EMAIL", "").strip()
EXNOVA_PASSWORD = os.getenv("EXNOVA_PASSWORD", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEB_APP_URL = os.getenv("WEB_APP_URL", "").strip()

WATCHLIST = [
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF",
    "AUDUSD", "USDCAD", "NZDUSD", "EURJPY",
    "GBPJPY", "EURGBP", "EURCHF", "AUDCAD"
]

try:
    WORKER_TIMEOUT = max(
        15, min(int(os.getenv("WORKER_TIMEOUT_SECONDS", "45")), 90)
    )
except ValueError:
    WORKER_TIMEOUT = 45


# ---------------------------------------------------------
# SEGURIDAD
# ---------------------------------------------------------

def require_secret(secret: Optional[str]) -> None:
    if not BRIDGE_SECRET:
        raise HTTPException(503, "BRIDGE_SECRET no configurado.")

    if not secret or not hmac.compare_digest(secret, BRIDGE_SECRET):
        raise HTTPException(401, "Clave de acceso incorrecta.")


def validate_telegram_init_data(init_data: Optional[str]) -> dict:
    if not BOT_TOKEN:
        raise HTTPException(503, "BOT_TOKEN no está configurado.")

    if not init_data:
        raise HTTPException(401, "Falta la autenticación de Telegram.")

    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)

        if not received_hash:
            raise ValueError("Firma ausente.")

        auth_date = int(parsed.get("auth_date", "0"))
        now = int(time.time())

        if (
            auth_date <= 0
            or auth_date > now + 30
            or now - auth_date > 86400
        ):
            raise ValueError("Autenticación caducada.")

        data_check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(parsed.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            raise ValueError("Firma de Telegram incorrecta.")

        user = json.loads(parsed.get("user", "{}"))

        if not isinstance(user, dict) or not user.get("id"):
            raise ValueError("Usuario de Telegram no válido.")

        return user

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            401,
            "Autenticación de Telegram no válida."
        )


def require_telegram(
    x_telegram_init_data: Optional[str]
) -> dict:
    return validate_telegram_init_data(x_telegram_init_data)


# ---------------------------------------------------------
# CONFIGURAR BOTÓN MENÚ DE TELEGRAM
# ---------------------------------------------------------

def telegram_api(method: str, payload: dict) -> dict:
    if not BOT_TOKEN:
        raise HTTPException(503, "Falta BOT_TOKEN en Render.")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    body = json.dumps(payload).encode("utf-8")

    request = Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urlopen(request, timeout=20) as response:
            result = json.loads(response.read().decode("utf-8"))
    except Exception:
        raise HTTPException(
            502,
            "No se pudo contactar con Telegram."
        )

    if not result.get("ok"):
        raise HTTPException(
            502,
            "Telegram rechazó la configuración."
        )

    return result


@app.post("/telegram/setup")
def telegram_setup(
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)

    if not WEB_APP_URL.startswith("https://"):
        raise HTTPException(
            503,
            "WEB_APP_URL debe ser una dirección HTTPS."
        )

    result = telegram_api(
        "setChatMenuButton",
        {
            "menu_button": {
                "type": "web_app",
                "text": "Abrir Jesús Exnova",
                "web_app": {"url": WEB_APP_URL}
            }
        }
    )

    return {
        "ok": True,
        "message": "Botón Menú configurado.",
        "telegram": result.get("ok")
    }


# ---------------------------------------------------------
# CONECTOR EXNOVA: SOLO PRACTICE / DEMO
# ---------------------------------------------------------

def _worker(queue, email, password, asset, interval, count):
    client = None

    try:
        import exnovaapi.api as api_module
        import exnovaapi.constants as constants
        import exnovaapi.global_value as global_value

        from exnovaapi.stable_api import Exnova
        from exnovaapi.ws.client import WebsocketClient

        original_init = api_module.ExnovaAPI.__init__

        def secure_init(self, *args, **kwargs):
            original_init(self, *args, **kwargs)
            self.session.verify = certifi.where()

        api_module.ExnovaAPI.__init__ = secure_init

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

            return False, "Tiempo agotado esperando WebSocket."

        api_module.ExnovaAPI.start_websocket = verified_start_websocket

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

        if str(client.get_balance_mode()).upper() != "PRACTICE":
            raise RuntimeError("No se confirmó la cuenta DEMO.")

        client.update_ACTIVES_OPCODE()

        active_list = getattr(constants, "ACTIVES", {})

        if asset not in active_list:
            raise RuntimeError("Mercado no disponible: " + asset)

        candles = client.get_candles(
            asset, interval, count, int(time.time())
        )

        if not isinstance(candles, list) or not candles:
            raise RuntimeError("Exnova no devolvió velas.")

        result = []

        for candle in candles[-count:]:
            if not isinstance(candle, dict):
                continue

            try:
                result.append({
                    "time": int(
                        float(candle.get("from", candle.get("at")))
                    ),
                    "open": float(candle["open"]),
                    "close": float(candle["close"]),
                    "high": float(
                        candle.get("max", candle.get("high"))
                    ),
                    "low": float(
                        candle.get("min", candle.get("low"))
                    ),
                    "volume": candle.get("volume")
                })
            except (TypeError, ValueError, KeyError):
                continue

        unique = {c["time"]: c for c in result}
        result = sorted(
            unique.values(),
            key=lambda x: x["time"]
        )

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
            "detail": str(exc)[:250]
        })

    finally:
        if client is not None:
            try:
                client.api.websocket.close()
            except Exception:
                pass


def read_demo_candles(
    asset: str,
    interval: int = CANDLE_INTERVAL,
    count: int = CANDLE_COUNT
) -> dict[str, Any]:

    if not EXNOVA_EMAIL or not EXNOVA_PASSWORD:
        raise HTTPException(
            503,
            "Faltan credenciales de Exnova en Render."
        )

    asset = asset.strip().upper()

    if asset not in WATCHLIST:
        raise HTTPException(400, "Mercado no permitido.")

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
            504,
            "Exnova tardó demasiado. SIN DATOS."
        )

    try:
        result = queue.get(timeout=3)
    except Exception:
        result = None
    finally:
        queue.close()

    if not isinstance(result, dict) or not result.get("ok"):
        detail = (
            result.get("detail", "Error leyendo Exnova.")
            if isinstance(result, dict)
            else "El conector no devolvió respuesta."
        )
        raise HTTPException(502, detail)

    if result.get("mode") != "PRACTICE":
        raise HTTPException(
            403,
            "Cuenta DEMO no confirmada."
        )

    return result


# ---------------------------------------------------------
# INDICADORES
# ---------------------------------------------------------

def ema(values: list[float], period: int) -> float:
    if len(values) < period:
        raise ValueError("Datos insuficientes para EMA.")

    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = (
            value * multiplier
            + result * (1 - multiplier)
        )

    return result


def rsi(values: list[float], period: int = 14) -> float:
    if len(values) <= period:
        raise ValueError("Datos insuficientes para RSI.")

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
            average_gain * (period - 1) + gains[i]
        ) / period

        average_loss = (
            average_loss * (period - 1) + losses[i]
        ) / period

    if average_loss == 0:
        return 100.0

    rs = average_gain / average_loss
    return 100 - (100 / (1 + rs))


def calculate_analysis(candles: list[dict]) -> dict[str, Any]:
    now = int(time.time())

    closed = [
        c for c in candles
        if int(c["time"]) + CANDLE_INTERVAL <= now
    ]

    if len(closed) < 55:
        raise ValueError("No hay 55 velas cerradas.")

    latest = closed[-1]
    age = now - (
        int(latest["time"]) + CANDLE_INTERVAL
    )

    if age > CANDLE_INTERVAL * 2:
        raise ValueError("Velas atrasadas. SIN DATOS.")

    closes = [float(c["close"]) for c in closed]

    ema9 = ema(closes, 9)
    ema21 = ema(closes, 21)
    ema50 = ema(closes, 50)
    rsi14 = rsi(closes, 14)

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
            "EMAs alineadas al alza, MACD confirma "
            "y RSI en rango."
        )
    elif bearish:
        signal = "VENTA"
        reason = (
            "EMAs alineadas a la baja, MACD confirma "
            "y RSI en rango."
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
# RUTAS GENERALES
# ---------------------------------------------------------

@app.get("/")
def home():
    return {
        "app": "JESUS EXNOVA",
        "status": "online",
        "version": APP_VERSION,
        "telegramConfigured": bool(BOT_TOKEN),
        "webAppConfigured": bool(WEB_APP_URL),
        "accountMode": "PRACTICE_ONLY",
        "tradingEnabled": False,
        "refreshSeconds": REFRESH_SECONDS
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
        "telegramConfigured": bool(BOT_TOKEN),
        "webAppConfigured": bool(WEB_APP_URL),
        "accountMode": "PRACTICE_ONLY",
        "tradingEnabled": False,
        "refreshSeconds": REFRESH_SECONDS,
        "tlsVerification": "enabled"
    }


# ---------------------------------------------------------
# MINI APP: SERVIR INDEX.HTML
# ---------------------------------------------------------

@app.get("/app", response_class=HTMLResponse)
def mini_app():
    html_file = BASE_DIR / "index.html"

    if not html_file.is_file():
        raise HTTPException(
            404,
            "No se encontró index.html en la raíz del proyecto."
        )

    return FileResponse(
        html_file,
        media_type="text/html",
        headers={"Cache-Control": "no-store"}
    )


@app.get("/markets")
def markets(
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)

    return {
        "ok": True,
        "markets": WATCHLIST,
        "count": len(WATCHLIST)
    }


@app.get("/app/markets")
def app_markets(
    x_telegram_init_data: Optional[str] = Header(default=None)
):
    require_telegram(x_telegram_init_data)

    return {
        "ok": True,
        "markets": WATCHLIST,
        "accountMode": "PRACTICE_ONLY",
        "tradingEnabled": False
    }


# ---------------------------------------------------------
# ENDPOINTS DE VELAS Y ANÁLISIS
# ---------------------------------------------------------

def get_analysis(asset: str) -> dict:
    data = read_demo_candles(
        asset=asset,
        interval=CANDLE_INTERVAL,
        count=CANDLE_COUNT
    )

    try:
        analysis = calculate_analysis(data["candles"])
    except Exception as exc:
        raise HTTPException(
            503,
            "SIN DATOS: " + str(exc)[:200]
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


@app.get("/candles")
def candles(
    asset: str = Query(
        "EURUSD",
        min_length=3,
        max_length=12
    ),
    interval: int = Query(60, ge=60, le=3600),
    count: int = Query(100, ge=55, le=200),
    mode: str = Query("PRACTICE"),
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)

    if mode.strip().upper() != "PRACTICE":
        raise HTTPException(
            403,
            "Solo DEMO / PRACTICE."
        )

    return read_demo_candles(asset, interval, count)


@app.get("/analyze")
def analyze(
    asset: str = Query(
        "EURUSD",
        min_length=3,
        max_length=12
    ),
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)
    return get_analysis(asset)


@app.get("/app/analyze")
def app_analyze(
    asset: str = Query(
        "EURUSD",
        min_length=3,
        max_length=12
    ),
    x_telegram_init_data: Optional[str] = Header(default=None)
):
    require_telegram(x_telegram_init_data)
    return get_analysis(asset)


# ---------------------------------------------------------
# PÁGINA TEMPORAL DE DIAGNÓSTICO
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
body{margin:0;padding:20px;background:#0b1020;color:#fff;font-family:Arial}
main{max-width:500px;margin:auto}
section{background:#151d35;padding:18px;border-radius:16px;margin:12px 0}
input,select,button{width:100%;padding:13px;margin:7px 0;border-radius:9px}
button{background:#7658ff;color:white;border:0;font-weight:bold}
#signal{text-align:center;font-size:32px;padding:20px}
.info{line-height:1.8;overflow-wrap:anywhere}
</style>
</head>
<body>
<main>
<h1>JESUS EXNOVA</h1>
<p>Diagnóstico · Solo DEMO</p>
<section>
<input id="secret" type="password" placeholder="BRIDGE_SECRET">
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
<button onclick="start()">INICIAR ANÁLISIS</button>
</section>
<section>
<div id="status">ESPERANDO</div>
<div id="signal">SIN DATOS</div>
<div class="info" id="details">
Introduce tu clave y pulsa iniciar.
</div>
</section>
</main>
<script>
let timer=null,busy=false;

function noData(msg){
 document.getElementById("signal").textContent="SIN DATOS";
 document.getElementById("status").textContent="DATOS NO DISPONIBLES";
 document.getElementById("details").textContent=msg;
}

async function update(){
 if(busy)return;

 const secret=document.getElementById("secret").value.trim();
 const asset=document.getElementById("asset").value;

 if(!secret){
  noData("Introduce BRIDGE_SECRET.");
  return;
 }

 busy=true;
 noData("Consultando Exnova DEMO...");

 try{
  const r=await fetch(
   "/analyze?asset="+encodeURIComponent(asset),
   {
    cache:"no-store",
    headers:{"X-Bridge-Secret":secret}
   }
  );

  const d=await r.json();

  if(!r.ok||!d.ok){
   throw Error(d.detail||"Error de análisis.");
  }

  document.getElementById("signal").textContent=d.signal;
  document.getElementById("status").textContent="CONECTADO · DEMO";

  const i=d.indicators;

  document.getElementById("details").textContent=
   "Mercado: "+d.asset+
   " | Tendencia: "+d.trend+
   " | Precio: "+d.price+
   " | RSI: "+i.rsi14+
   " | EMA9: "+i.ema9+
   " | EMA21: "+i.ema21+
   " | EMA50: "+i.ema50+
   " | MACD: "+i.macd+
   " | Motivo: "+d.reason;

 }catch(e){
  noData(e.message);
 }finally{
  busy=false;
 }
}

function start(){
 if(timer)clearInterval(timer);
 update();
 timer=setInterval(update,60000);
}
</script>
</body>
</html>
"""


@app.get("/robots.txt")
def robots():
    return JSONResponse(
        {"message": "Private API. No indexing."},
        headers={"Cache-Control": "no-store"}
    )
