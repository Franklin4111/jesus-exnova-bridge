
import os
import json
import time
import asyncio
from collections import defaultdict, deque

import websockets
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

API_KEY = os.getenv("TWELVE_DATA_API_KEY", "").strip()

SYMBOLS = [
    "EUR/USD",
    "GBP/USD",
    "USD/JPY",
    "AUD/USD",
    "BTC/USD",
    "ETH/USD",
    "XAU/USD",
]

WS_URL = "wss://ws.twelvedata.com/v1/quotes/price"

app = FastAPI(title="JESUS TWELVE DATA")

candles = defaultdict(lambda: deque(maxlen=300))
current_candle = {}
last_prices = {}
last_errors = {}
connection_status = "DISCONNECTED"
ws_task = None


def add_tick(symbol, price, timestamp):
    bucket = int(timestamp // 5) * 5

    candle = current_candle.get(symbol)

    if candle is None:
        current_candle[symbol] = {
            "time": bucket,
            "open": price,
            "high": price,
            "low": price,
            "close": price
        }

    elif candle["time"] == bucket:
        candle["high"] = max(candle["high"], price)
        candle["low"] = min(candle["low"], price)
        candle["close"] = price

    else:
        if bucket > candle["time"]:
            candles[symbol].append(candle)

        current_candle[symbol] = {
            "time": bucket,
            "open": price,
            "high": price,
            "low": price,
            "close": price
        }

    last_prices[symbol] = {
        "price": price,
        "timestamp": timestamp
    }


def ema(values, period):
    if len(values) < period:
        return None

    result = sum(values[:period]) / period
    multiplier = 2 / (period + 1)

    for value in values[period:]:
        result = (value - result) * multiplier + result

    return result


def analyze(symbol):
    data = list(candles[symbol])

    if len(data) < 25:
        return {
            "signal": "ESPERAR",
            "reason": "Esperando suficientes velas reales"
        }

    closes = [c["close"] for c in data]
    fast = ema(closes, 9)
    slow = ema(closes, 21)

    if fast is None or slow is None:
        return {"signal": "ESPERAR", "reason": "Datos insuficientes"}

    changes = [
        closes[i] - closes[i - 1]
        for i in range(1, len(closes))
    ]

    gains = [max(x, 0) for x in changes[-14:]]
    losses = [abs(min(x, 0)) for x in changes[-14:]]

    avg_gain = sum(gains) / 14
    avg_loss = sum(losses) / 14

    if avg_loss == 0:
        rsi = 100
    else:
        rsi = 100 - (100 / (1 + avg_gain / avg_loss))

    previous = closes[-2]
    last = closes[-1]

    if fast > slow and last > fast and last > previous and 52 <= rsi <= 70:
        signal = "COMPRAR"
        reason = "Tendencia alcista y confirmación"
    elif fast < slow and last < fast and last < previous and 30 <= rsi <= 48:
        signal = "VENDER"
        reason = "Tendencia bajista y confirmación"
    else:
        signal = "ESPERAR"
        reason = "No hay confirmación suficiente"

    return {
        "signal": signal,
        "reason": reason,
        "rsi": round(rsi, 2),
        "ema9": round(fast, 6),
        "ema21": round(slow, 6)
    }


async def market_stream():
    global connection_status

    while True:
        if not API_KEY:
            connection_status = "MISSING_API_KEY"
            await asyncio.sleep(10)
            continue

        try:
            url = f"{WS_URL}?apikey={API_KEY}"

            async with websockets.connect(
                url,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=10
            ) as ws:

                connection_status = "CONNECTED"

                await ws.send(json.dumps({
                    "action": "subscribe",
                    "params": {
                        "symbols": ",".join(SYMBOLS)
                    }
                }))

                async for message in ws:
                    data = json.loads(message)

                    if data.get("event") == "price":
                        symbol = data.get("symbol")
                        price = data.get("price")
                        timestamp = data.get("timestamp")

                        if symbol not in SYMBOLS:
                            continue

                        try:
                            price = float(price)
                            timestamp = float(timestamp)

                            add_tick(symbol, price, timestamp)

                        except (TypeError, ValueError):
                            continue

                    elif data.get("status") == "error":
                        last_errors["websocket"] = data.get(
                            "message", "Error de Twelve Data"
                        )

        except Exception as exc:
            connection_status = "DISCONNECTED"
            last_errors["websocket"] = str(exc)
            await asyncio.sleep(5)


@app.on_event("startup")
async def startup():
    global ws_task
    ws_task = asyncio.create_task(market_stream())


@app.on_event("shutdown")
async def shutdown():
    if ws_task:
        ws_task.cancel()


@app.get("/")
async def home():
    return FileResponse("index.html")


@app.get("/health")
async def health():
    return {"ok": True, "app": "JESUS TWELVE DATA"}


@app.get("/api/state")
async def state():
    now = time.time()

    prices = {}

    for symbol, item in last_prices.items():
        age = round(now - item["timestamp"], 2)
        prices[symbol] = {
            "price": item["price"],
            "age_seconds": age,
            "fresh": age <= 15
        }

    return {
        "connected": connection_status == "CONNECTED",
        "connection": connection_status,
        "symbols": SYMBOLS,
        "prices": prices,
        "errors": last_errors
    }


@app.get("/api/candles")
async def get_candles(
    symbol: str = Query(...),
    count: int = Query(60, ge=1, le=300)
):
    if symbol not in SYMBOLS:
        raise HTTPException(400, "Mercado no permitido")

    data = list(candles[symbol])[-count:]
    live = current_candle.get(symbol)

    if live:
        data.append(live)

    return {
        "symbol": symbol,
        "interval_seconds": 5,
        "candles": data,
        "analysis": analyze(symbol)
    }
