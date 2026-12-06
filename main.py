from __future__ import annotations
import os, hmac, hashlib, json, time, ssl, threading, multiprocessing as mp
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl
from urllib.request import Request, urlopen

import certifi
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, FileResponse

APP_VERSION = "1.0.0-practice"
BASE = Path(__file__).resolve().parent
EMAIL = os.getenv("EXNOVA_EMAIL", "").strip()
PASSWORD = os.getenv("EXNOVA_PASSWORD", "")
SECRET = os.getenv("BRIDGE_SECRET", "").strip()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEB_APP_URL = os.getenv("WEB_APP_URL", "").strip()

# Tiempos ajustados: 45 segundos máximo para el worker (antes 55)
# Así le damos 20 segundos de margen a la Mini App para recibir la respuesta
TIMEOUT = max(20, min(int(os.getenv("WORKER_TIMEOUT_SECONDS", "45")), 90))
CANDLE_SECONDS = 60
FRESH_LIMIT = 120
WATCHLIST = ["EURUSD","GBPUSD","USDJPY","USDCHF","AUDUSD","USDCAD",
             "NZDUSD","EURJPY","GBPJPY","EURGBP","EURCHF","AUDCAD"]

app = FastAPI(title="JESUS EXNOVA - PRACTICE READ ONLY", version=APP_VERSION)

def require_secret(value: Optional[str]):
    if not SECRET:
        raise HTTPException(503, "BRIDGE_SECRET no está configurado.")
    if not value or not hmac.compare_digest(value, SECRET):
        raise HTTPException(401, "Clave de acceso incorrecta.")

def telegram_user(init_data: Optional[str]):
    if not BOT_TOKEN:
        raise HTTPException(503, "BOT_TOKEN no está configurado.")
    if not init_data:
        raise HTTPException(401, "Abre la Mini App desde Telegram.")
    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True))
        received = values.pop("hash")
        auth_date = int(values.get("auth_date", "0"))
        now = int(time.time())
        if auth_date <= 0 or auth_date > now + 30 or now-auth_date > 86400:
            raise ValueError("auth_date inválido")
        check = "\n".join(f"{k}={v}" for k,v in sorted(values.items()))
        key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received):
            raise ValueError("firma inválida")
        user = json.loads(values.get("user", "{}"))
        if not user.get("id"):
            raise ValueError("usuario inválido")
        return user
    except Exception:
        raise HTTPException(401, "Autenticación de Telegram no válida.")

def telegram_call(method: str, payload: dict):
    if not BOT_TOKEN:
        raise HTTPException(503, "BOT_TOKEN no está configurado.")
    request = Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type":"application/json"}, method="POST"
    )
    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode())
    except Exception:
        raise HTTPException(502, "No se pudo contactar con Telegram.")
    if not result.get("ok"):
        raise HTTPException(502, "Telegram rechazó la solicitud.")
    return result

def _exnova_worker(queue, asset: str, interval: int, count: int):
    client = None
    diag = {"login":False, "websocket":False, "accountMode":None,
            "activeId":None, "clockSource":"EXNOVA_SERVER",
            "serverTime":None, "receivedCandles":0,
            "lastCandleTime":None, "lastCandleAgeSeconds":None}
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

        def secure_start(api):
            global_value.check_websocket_if_connect = None
            global_value.check_websocket_if_error = False
            global_value.websocket_error_reason = None
            api.websocket_client = WebsocketClient(api)
            opts = {"cert_reqs":ssl.CERT_REQUIRED,
                    "check_hostname":True, "ca_certs":certifi.where()}
            api.websocket_thread = threading.Thread(
                target=api.websocket.run_forever,
                kwargs={"sslopt":opts}, daemon=True)
            api.websocket_thread.start()
            deadline = time.monotonic()+25
            while time.monotonic() < deadline:
                if global_value.check_websocket_if_error:
                    return False, str(global_value.websocket_error_reason)[:200]
                if global_value.check_websocket_if_connect == 1:
                    return True, None
                if global_value.check_websocket_if_connect == 0:
                    return False, "WebSocket desconectado."
                time.sleep(.05)
            return False, "Tiempo agotado esperando WebSocket."

        api_module.ExnovaAPI.start_websocket = secure_start

        # CORRECCIÓN: Cambiado a PRACTICE (Demo)
        client = Exnova(EMAIL, PASSWORD, active_account_type="PRACTICE")
        connected, reason = client.connect()
        if not connected:
            raise RuntimeError("Exnova no permitió iniciar sesión: "+str(reason)[:180])
        diag["login"] = True
        diag["websocket"] = bool(client.check_connect())

        # CORRECCIÓN: Cambiado a PRACTICE (Demo)
        client.change_balance("PRACTICE")
        mode = str(client.get_balance_mode()).upper()
        diag["accountMode"] = mode
        if mode != "PRACTICE":
            raise RuntimeError("No se pudo confirmar el modo PRACTICE.")

        client.update_ACTIVES_OPCODE()
        active_map = getattr(constants, "ACTIVES", {})
        if asset not in active_map:
            raise RuntimeError("Exnova no publicó el activo "+asset)
        diag["activeId"] = int(active_map[asset])

        try:
            server_time = int(float(client.get_server_timestamp()))
        except Exception:
            server_time = int(time.time())
            diag["clockSource"] = "LOCAL_FALLBACK"
        diag["serverTime"] = server_time

        candles = client.get_candles(asset, interval, count, int(time.time()))
        if not isinstance(candles, list) or not candles:
            raise RuntimeError("Exnova no devolvió velas.")

        clean = []
        for c in candles:
            if not isinstance(c, dict):
                continue
            try:
                t = int(float(c.get("from", c.get("at"))))
                o = float(c["open"])
                cl = float(c["close"])
                hi = float(c.get("max", c.get("high")))
                lo = float(c.get("min", c.get("low")))
                clean.append({"time":t,"open":o,"close":cl,"high":hi,"low":lo,
                              "volume":c.get("volume")})
            except (TypeError, ValueError, KeyError):
                continue

        clean = sorted({c["time"]:c for c in clean}.values(), key=lambda x:x["time"])
        if not clean:
            raise RuntimeError("Exnova respondió con velas no válidas.")

        age = server_time - (clean[-1]["time"] + interval)
        diag.update(receivedCandles=len(clean), lastCandleTime=clean[-1]["time"],
                    lastCandleAgeSeconds=age)
        queue.put({"ok":True,"mode":mode,"asset":asset,"candles":clean,"diagnostics":diag})

    except Exception as exc:
        queue.put({"ok":False,"detail":str(exc)[:250],"diagnostics":diag})

    finally:
        # CORRECCIÓN: Cierre más seguro del socket
        if client is not None:
            try:
                client.api.close()
            except Exception:
                pass

def fetch_candles(asset: str, interval=60, count=100):
    if not EMAIL or not PASSWORD:
        raise HTTPException(503, "Configura EXNOVA_EMAIL y EXNOVA_PASSWORD en Render.")

    asset = asset.upper().strip()
    if asset not in WATCHLIST:
        raise HTTPException(400, "Activo no permitido en la lista de esta app.")

    if interval != 60 or count < 55 or count > 200:
        raise HTTPException(400, "Esta versión acepta velas de 1 minuto y entre 55 y 200 velas.")

    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    p = ctx.Process(target=_exnova_worker, args=(q,asset,interval,count), daemon=True)
    p.start()
    p.join(TIMEOUT)

    if p.is_alive():
        p.terminate()
        p.join(2) # Tiempo de gracia para cerrar
        q.close()
        raise HTTPException(504, "Tiempo agotado consultando Exnova. Intenta de nuevo.")

    try:
        result = q.get(timeout=2)
    except Exception:
        result = None
    finally:
        q.close()

    if not isinstance(result,dict) or not result.get("ok"):
        detail = result.get("detail","El conector terminó sin respuesta.") if isinstance(result,dict) else "El conector terminó sin respuesta."
        raise HTTPException(502, detail)

    if result.get("mode") != "PRACTICE":
        raise HTTPException(403, "La cuenta PRACTICE no quedó confirmada.")

    return result

def ema(values, period):
    if len(values)<period:
        raise ValueError("Datos insuficientes para EMA.")
    k=2/(period+1)
    out=sum(values[:period])/period
    for v in values[period:]:
        out=v*k+out*(1-k)
    return out

def rsi(values, period=14):
    if len(values)<=period:
        raise ValueError("Datos insuficientes para RSI.")
    changes=[values[i]-values[i-1] for i in range(1,len(values))]
    gains=[max(x,0) for x in changes]
    losses=[max(-x,0) for x in changes]
    ag=sum(gains[:period])/period
    al=sum(losses[:period])/period
    for i in range(period,len(gains)):
        ag=(ag*(period-1)+gains[i])/period
        al=(al*(period-1)+losses[i])/period
    if al==0:
        return 100.0
    rs=ag/al
    return 100-100/(1+rs)

def analyze_candles(candles, now=None):
    now=int(now or time.time())
    closed=[c for c in candles if int(c["time"])+60<=now]

    if len(closed)<55:
        raise ValueError("No hay 55 velas cerradas.")

    last=closed[-1]
    age=now-(int(last["time"])+60)

    if age<0 or age>FRESH_LIMIT:
        raise ValueError(f"Vela atrasada ({age} segundos). SIN DATOS.")

    closes=[float(c["close"]) for c in closed]
    e9,e21,e50=ema(closes,9),ema(closes,21),ema(closes,50)
    rv=rsi(closes,14)

    macds=[]
    for n in range(26,len(closes)+1):
        part=closes[:n]
        macds.append(ema(part,12)-ema(part,26))

    if len(macds)<9:
        raise ValueError("Datos insuficientes para MACD.")

    ml=macds[-1]
    ms=ema(macds,9)

    trend="ALCISTA" if e9>e21>e50 else "BAJISTA" if e9<e21<e50 else "LATERAL"
    signal="ESPERAR"
    reason="Los indicadores no están alineados."

    if e9>e21>e50 and ml>ms and closes[-1]>e9 and 50<=rv<=70:
        signal="COMPRA"
        reason="EMAs, MACD y RSI están alineados al alza."
    elif e9<e21<e50 and ml<ms and closes[-1]<e9 and 30<=rv<=50:
        signal="VENTA"
        reason="EMAs, MACD y RSI están alineados a la baja."

    return {"signal":signal,"trend":trend,"reason":reason,"price":closes[-1],
            "indicators":{"rsi14":round(rv,2),"ema9":round(e9,6),
            "ema21":round(e21,6),"ema50":round(e50,6),
            "macd":round(ml,8),"macdSignal":round(ms,8)},
            "lastCandleTime":int(last["time"]),"candleAgeSeconds":age,
            "closedCandles":len(closed)}

def get_result(asset):
    result = fetch_candles(asset)
    diag = result["diagnostics"]

    try:
        analysis = analyze_candles(
            result["candles"],
            diag.get("serverTime")
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc)
        )

    return {
        "ok": True,
        "app": "JESUS EXNOVA",
        "version": APP_VERSION,
        "asset": asset,
        "source": "Exnova community connector",
        "mode": "PRACTICE", # CORRECCIÓN
        "accountMode": "PRACTICE_READ_ONLY", # CORRECCIÓN
        "tradingEnabled": False,
        "updatedAt": int(time.time()),
        "diagnostics": diag,
        **analysis
    }

@app.get("/")
def root():
    return {"app":"JESUS EXNOVA","status":"online","version":APP_VERSION,
            "credentialsConfigured":bool(EMAIL and PASSWORD),
            "telegramConfigured":bool(BOT_TOKEN),
            "accountMode":"PRACTICE_READ_ONLY","tradingEnabled":False}

@app.get("/health")
def health():
    return {"ok":True,"version":APP_VERSION,
            "credentialsConfigured":bool(EMAIL and PASSWORD),
            "bridgeSecretConfigured":bool(SECRET),
            "telegramConfigured":bool(BOT_TOKEN),
            "accountMode":"PRACTICE_READ_ONLY","tradingEnabled":False,
            "tlsVerification":"enabled"}

@app.get("/app", response_class=HTMLResponse)
def mini_app():
    file=BASE/"index.html"
    if not file.exists():
        raise HTTPException(404,"Falta index.html")
    return FileResponse(file,media_type="text/html",headers={"Cache-Control":"no-store"})

@app.get("/markets")
def markets(x_bridge_secret: Optional[str]=Header(default=None)):
    require_secret(x_bridge_secret)
    return {"ok":True,"markets":WATCHLIST,"count":len(WATCHLIST),
            "note":"Lista permitida; no confirma apertura ni cotización en tiempo real."}

@app.get("/diagnose")
def diagnose(asset: str=Query("EURUSD"), x_bridge_secret: Optional[str]=Header(default=None)):
    require_secret(x_bridge_secret)
    data=fetch_candles(asset)
    return {"ok":True,"stage":"CONNECTED","message":"Login y solicitud de velas completados.",
            "asset":data["asset"],"accountMode":data["mode"],
            "candlesReceived":len(data["candles"]),"diagnostics":data["diagnostics"]}

@app.get("/analyze")
def analyze(asset: str=Query("EURUSD"), x_bridge_secret: Optional[str]=Header(default=None)):
    require_secret(x_bridge_secret)
    return get_result(asset)

@app.get("/app/analyze")
def app_analyze(asset: str=Query("EURUSD"), x_telegram_init_data: Optional[str]=Header(default=None)):
    telegram_user(x_telegram_init_data)
    return get_result(asset)

@app.post("/telegram/setup")
def setup_telegram(x_bridge_secret: Optional[str]=Header(default=None)):
    require_secret(x_bridge_secret)
    if not WEB_APP_URL.startswith("https://"):
        raise HTTPException(503,"WEB_APP_URL debe ser HTTPS.")
    telegram_call("setChatMenuButton",{"menu_button":{"type":"web_app",
        "text":"Abrir Jesús Exnova","web_app":{"url":WEB_APP_URL}}})
    return {"ok":True,"message":"Botón Menú configurado.","telegram":True}
