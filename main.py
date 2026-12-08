import os
from datetime import datetime, timezone
from pathlib import Path

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

APP_VERSION = "4.1.0-TWELVE-DATA-ONLY"
API_KEY = os.getenv("TWELVE_DATA_API_KEY", "").strip()
BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="JESUS EXNOVA", version=APP_VERSION)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

SYMBOLS = {
    "EURUSD": "EUR/USD",
    "GBPUSD": "GBP/USD",
    "EURJPY": "EUR/JPY",
}

@app.get("/", response_class=HTMLResponse)
def home():
    return (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/health")
def health():
    return {
        "ok": True,
        "app": "JESUS EXNOVA",
        "version": APP_VERSION,
        "dataProvider": "Twelve Data",
        "apiKeyConfigured": bool(API_KEY),
        "exnovaAccountConnected": False,
        "tradingEnabled": False,
    }

def ema(values, period):
    if len(values) < period:
        return None
    alpha = 2 / (period + 1)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = value * alpha + result * (1 - alpha)
    return result

def rsi(values, period=14):
    if len(values) <= period:
        return 50.0
    gains, losses = [], []
    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(change, 0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0)) / period
    if avg_loss == 0:
        return 100.0
    return 100 - (100 / (1 + avg_gain / avg_loss))

@app.get("/api/signal")
def get_signal(symbol: str = "EURUSD"):
    symbol = symbol.upper().replace("/", "")
    if symbol not in SYMBOLS:
        raise HTTPException(400, "Mercado no permitido")
    if not API_KEY:
        raise HTTPException(503, "Falta configurar TWELVE_DATA_API_KEY en Railway")

    try:
        response = requests.get(
            "https://api.twelvedata.com/time_series",
            params={
                "symbol": SYMBOLS[symbol],
                "interval": "1min",
                "outputsize": 100,
                "apikey": API_KEY,
                "format": "JSON",
            },
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise HTTPException(502, f"No se pudo consultar Twelve Data: {exc}")

    if payload.get("status") == "error" or not payload.get("values"):
        message = payload.get("message", "Twelve Data no devolvió velas")
        raise HTTPException(502, message)

    # Twelve Data normally returns newest first. Reverse to chronological order.
    candles = list(reversed(payload["values"]))
    # Ignore the newest candle because it may still be forming.
    candles = candles[:-1]
    if len(candles) < 30:
        raise HTTPException(503, "No hay suficientes velas completas para analizar")

    try:
        closes = [float(c["close"]) for c in candles]
        opens = [float(c["open"]) for c in candles]
    except (KeyError, TypeError, ValueError):
        raise HTTPException(502, "Formato de velas inesperado")

    e9, e21 = ema(closes, 9), ema(closes, 21)
    current_rsi = rsi(closes)
    score = 0
    score += 1 if e9 > e21 else -1
    score += 1 if closes[-1] > e9 else -1
    score += 1 if closes[-1] > closes[-6] else -1
    score += 1 if closes[-1] > opens[-1] else -1
    score += 1 if current_rsi >= 52 else (-1 if current_rsi <= 48 else 0)

    if score >= 3:
        signal = "COMPRAR"
    elif score <= -3:
        signal = "VENDER"
    else:
        signal = "ESPERAR"

    return {
        "symbol": symbol,
        "displaySymbol": SYMBOLS[symbol],
        "signal": signal,
        "timeframe": "1 minuto",
        "price": closes[-1],
        "rsi": round(current_rsi, 2),
        "score": score,
        "candleTime": candles[-1].get("datetime"),
        "provider": "Twelve Data",
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "note": "Señal informativa; no ejecuta operaciones ni se conecta a Exnova.",
    }
