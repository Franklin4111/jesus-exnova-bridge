
import os
import ssl
import time
import json
import logging
import threading
import socket
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import certifi
import requests
import exnovaapi.global_value as gv
import exnovaapi.constants as OP
from exnovaapi.api import ExnovaAPI
from exnovaapi.ws.client import WebsocketClient

APP_VERSION = "3.3.0-5S-BOUNCE-READONLY"
PORT = int(os.getenv("PORT", "10000"))
STATIC = Path(__file__).parent / "static"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("JESUS-EXNOVA")

api = None
last_error = None
connected_at = None
connect_lock = threading.Lock()
request_lock = threading.Lock()


class SecureAPI(ExnovaAPI):

    def start_websocket(self):
        gv.check_websocket_if_connect = None
        gv.check_websocket_if_error = False
        gv.websocket_error_reason = None

        self.websocket_client = WebsocketClient(self)

        self.websocket_thread = threading.Thread(
            target=self.websocket.run_forever,
            kwargs={
                "sslopt": {
                    "cert_reqs": ssl.CERT_REQUIRED,
                    "check_hostname": True,
                    "ca_certs": certifi.where()
                }
            },
            daemon=True
        )

        self.websocket_thread.start()

        deadline = time.monotonic() + 18

        while time.monotonic() < deadline:

            if gv.check_websocket_if_error:
                return False, str(gv.websocket_error_reason)

            if gv.check_websocket_if_connect == 1:
                return True, None

            time.sleep(0.1)

        return False, "Tiempo agotado esperando WebSocket"


def connect_exnova(email, password):

    global api, last_error, connected_at

    email = str(email or "").strip()
    password = str(password or "")

    if not email or not password:
        return False, "Escribe tu correo y contraseña."

    with connect_lock:

        if api is not None and gv.check_websocket_if_connect == 1:
            return True, "Sesión Exnova ya conectada."

        try:

            client = SecureAPI(
                "ws.trade.exnova.com",
                email,
                password
            )

            client.session.verify = certifi.where()
            client.session.trust_env = True

            original_request = client.session.request

            def timed_request(*args, **kwargs):
                kwargs.setdefault("timeout", (20, 25))
                return original_request(*args, **kwargs)

            client.session.request = timed_request

            ok, reason = client.connect()

            if not ok:
                last_error = str(
                    reason or "Exnova no confirmó la autenticación"
                )[:500]

                return False, last_error

            api = client
            connected_at = int(time.time())
            last_error = None

            return True, "Cuenta conectada. Modo de solo lectura."

        except requests.exceptions.ConnectTimeout as exc:

            last_error = "Tiempo agotado conectando con Exnova: " + str(exc)[:300]

            log.exception("Timeout Exnova")

            return False, last_error

        except Exception as exc:

            last_error = str(exc)[:500]

            log.exception("Error conectando con Exnova")

            return False, last_error


def disconnect_exnova():

    global api, last_error, connected_at

    with connect_lock:

        old_api = api
        api = None
        connected_at = None

        try:

            if old_api is not None:

                try:
                    old_api.websocket.close()
                except Exception:
                    pass

                try:
                    old_api.session.close()
                except Exception:
                    pass

            gv.check_websocket_if_connect = None

            return True

        except Exception as exc:

            last_error = str(exc)[:300]

            return False


def auth_network_check():

    host = "auth.trade.exnova.com"

    try:

        addresses = sorted({
            item[4][0]
            for item in socket.getaddrinfo(
                host,
                443,
                type=socket.SOCK_STREAM
            )
        })

    except Exception as exc:

        return {
            "ok": False,
            "stage": "dns",
            "host": host,
            "error": str(exc)[:300]
        }

    try:

        response = requests.get(
            "https://" + host + "/",
            timeout=(8, 8),
            verify=certifi.where(),
            allow_redirects=False
        )

        return {
            "ok": True,
            "stage": "https",
            "host": host,
            "resolved": addresses,
            "httpStatus": int(response.status_code)
        }

    except Exception as exc:

        return {
            "ok": False,
            "stage": "https",
            "host": host,
            "resolved": addresses,
            "error": str(exc)[:300]
        }


def candles_for(asset, interval=5, count=100):

    if api is None or gv.check_websocket_if_connect != 1:
        raise RuntimeError("Primero conecta tu cuenta Exnova.")

    active_id = OP.ACTIVES.get(asset)

    if active_id is None:
        raise ValueError("Activo no reconocido: " + asset)

    interval = int(interval)
    count = min(200, max(30, int(count)))

    allowed = (
        5, 10, 15, 30, 60,
        300, 900, 1800, 3600
    )

    if interval not in allowed:
        raise ValueError("Temporalidad no permitida.")

    with request_lock:

        api.candles.candles_data = None

        api.getcandles(
            int(active_id),
            interval,
            count,
            int(time.time())
        )

        deadline = time.monotonic() + 12

        while time.monotonic() < deadline:

            rows = api.candles.candles_data

            if rows is not None:

                if not isinstance(rows, list) or not rows:
                    raise RuntimeError("Exnova devolvió velas vacías.")

                clean = []

                for c in rows:

                    try:

                        candle = {
                            "time": int(c.get("from", 0)),
                            "open": float(c.get("open", 0)),
                            "close": float(c.get("close", 0)),
                            "high": float(c.get("max", c.get("high", 0))),
                            "low": float(c.get("min", c.get("low", 0))),
                            "volume": float(c.get("volume", 0) or 0)
                        }

                    except (TypeError, ValueError):
                        continue

                    if (
                        candle["time"] > 0
                        and candle["high"] >= candle["low"]
                    ):
                        clean.append(candle)

                clean.sort(key=lambda x: x["time"])

                unique = {
                    c["time"]: c
                    for c in clean
                }

                clean = [
                    unique[t]
                    for t in sorted(unique)
                ]

                if len(clean) < 10:
                    raise RuntimeError(
                        "Exnova devolvió menos de 10 velas válidas."
                    )

                age = int(time.time()) - clean[-1]["time"]

                stale_limit = max(interval * 3, 15)

                if age < -interval or age > stale_limit:

                    raise RuntimeError(
                        "Velas desfasadas: %s segundos." % age
                    )

                return {
                    "ok": True,
                    "asset": asset,
                    "timeframe": interval,
                    "count": len(clean),
                    "lastCandleAgeSeconds": max(0, age),
                    "staleLimitSeconds": stale_limit,
                    "serverTime": int(time.time()),
                    "candles": clean
                }

            time.sleep(0.10)

    raise TimeoutError(
        "Exnova no respondió con velas dentro de 12 segundos."
    )


def analyze_rebound(candles, interval=5):

    now = int(time.time())

    closed = [
        c for c in candles
        if int(c["time"]) + int(interval) <= now
    ]

    if len(closed) < 25:

        return {
            "signal": "WAIT",
            "label": "ESPERAR",
            "reason": "Esperando velas cerradas para confirmar el rebote.",
            "score": 0
        }

    candles = closed

    closes = [
        float(c["close"])
        for c in candles
    ]

    def ema(values, period):

        alpha = 2.0 / (period + 1.0)

        value = values[0]

        for item in values[1:]:

            value = (
                item * alpha
                + value * (1.0 - alpha)
            )

        return value

    rejection = candles[-2]
    confirm = candles[-1]

    recent = candles[-14:-2]

    support = min(
        float(c["low"])
        for c in recent
    )

    resistance = max(
        float(c["high"])
        for c in recent
    )

    def parts(c):

        o = float(c["open"])
        h = float(c["high"])
        l = float(c["low"])
        cl = float(c["close"])

        body = abs(cl - o)
        span = max(h - l, 1e-12)

        lower_wick = min(o, cl) - l
        upper_wick = h - max(o, cl)

        return body, span, lower_wick, upper_wick

    body, span, lower, upper = parts(rejection)

    bullish_rejection = (
        float(rejection["low"]) <= support + span * 0.18
        and lower >= max(body * 1.15, span * 0.30)
        and float(rejection["close"]) >= float(rejection["open"])
        and float(confirm["close"]) > float(rejection["high"])
        and float(confirm["close"]) > float(confirm["open"])
    )

    bearish_rejection = (
        float(rejection["high"]) >= resistance - span * 0.18
        and upper >= max(body * 1.15, span * 0.30)
        and float(rejection["close"]) <= float(rejection["open"])
        and float(confirm["close"]) < float(rejection["low"])
        and float(confirm["close"]) < float(confirm["open"])
    )

    fast = ema(closes[-40:], 9)
    slow = ema(closes[-40:], 21)

    if bullish_rejection and fast >= slow:

        return {
            "signal": "CALL",
            "label": "POSIBLE COMPRA",
            "reason": "Rechazo de soporte y confirmación alcista.",
            "score": 4,
            "bounce": "BULLISH"
        }

    if bearish_rejection and fast <= slow:

        return {
            "signal": "PUT",
            "label": "POSIBLE VENTA",
            "reason": "Rechazo de resistencia y confirmación bajista.",
            "score": 4,
            "bounce": "BEARISH"
        }

    return {
        "signal": "WAIT",
        "label": "ESPERAR",
        "reason": "Todavía no hay rebote confirmado.",
        "score": 0,
        "bounce": "NONE"
    }


def status():

    live = (
        api is not None
        and gv.check_websocket_if_connect == 1
    )

    return {
        "ok": True,
        "app": "JESUS EXNOVA",
        "version": APP_VERSION,
        "connected": bool(live),
        "websocket": "CONNECTED" if live else "DISCONNECTED",
        "accountMode": "READ_ONLY",
        "tradingEnabled": False,
        "connectedAt": connected_at,
        "lastError": last_error
    }


class Handler(BaseHTTPRequestHandler):

    def send_json(self, code, data):

        body = json.dumps(
            data,
            ensure_ascii=False
        ).encode("utf-8")

        self.send_response(code)

        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8"
        )

        self.send_header("Cache-Control", "no-store")

        self.send_header(
            "Content-Length",
            str(len(body))
        )

        self.end_headers()

        self.wfile.write(body)

    def do_POST(self):

        path = urlparse(self.path).path

        if path == "/api/connect":

            try:

                length = int(
                    self.headers.get("Content-Length", "0")
                )

                if length <= 0 or length > 12000:
                    raise ValueError("Solicitud no válida.")

                data = json.loads(
                    self.rfile.read(length).decode("utf-8")
                )

                ok, message = connect_exnova(
                    data.get("email"),
                    data.get("password")
                )

                return self.send_json(
                    200 if ok else 503,
                    {
                        "ok": bool(ok),
                        "connected": bool(ok),
                        "message": message,
                        "error": None if ok else message,
                        "tradingEnabled": False
                    }
                )

            except Exception as exc:

                return self.send_json(
                    400,
                    {
                        "ok": False,
                        "connected": False,
                        "error": str(exc)[:250],
                        "tradingEnabled": False
                    }
                )

        if path == "/api/disconnect":

            ok = disconnect_exnova()

            return self.send_json(
                200 if ok else 500,
                {
                    "ok": ok,
                    "connected": False,
                    "tradingEnabled": False
                }
            )

        return self.send_json(
            404,
            {"ok": False, "error": "Not found"}
        )

    def do_GET(self):

        parsed = urlparse(self.path)

        if parsed.path in ("/", "/index.html"):

            page = STATIC / "index.html"

            if not page.exists():

                return self.send_json(
                    404,
                    {"ok": False, "error": "Falta static/index.html"}
                )

            body = page.read_bytes()

            self.send_response(200)

            self.send_header(
                "Content-Type",
                "text/html; charset=utf-8"
            )

            self.send_header(
                "Content-Length",
                str(len(body))
            )

            self.end_headers()

            return self.wfile.write(body)

        if parsed.path == "/health":

            return self.send_json(
                200,
                {
                    "ok": True,
                    "version": APP_VERSION,
                    "tradingEnabled": False
                }
            )

        if parsed.path == "/api/status":
            return self.send_json(200, status())

        if parsed.path == "/api/network-check":
            return self.send_json(200, auth_network_check())

        if parsed.path == "/api/candles":

            try:

                q = parse_qs(parsed.query)

                asset = q.get(
                    "asset",
                    ["EURUSD"]
                )[0].upper()

                tf = int(
                    q.get("timeframe", ["5"])[0]
                )

                count = min(
                    200,
                    max(30, int(q.get("count", ["100"])[0]))
                )

                if tf not in (
                    5, 10, 15, 30, 60,
                    300, 900, 1800, 3600
                ):
                    raise ValueError("Marco temporal no permitido.")

                result = candles_for(
                    asset,
                    tf,
                    count
                )

                result["analysis"] = analyze_rebound(
                    result["candles"],
                    tf
                )

                return self.send_json(200, result)

            except Exception as exc:

                return self.send_json(
                    503,
                    {
                        "ok": False,
                        "error": str(exc),
                        "tradingEnabled": False
                    }
                )

        return self.send_json(
            404,
            {"ok": False, "error": "Not found"}
        )

    def log_message(self, fmt, *args):
        log.info(fmt, *args)


def main():

    server = ThreadingHTTPServer(
        ("0.0.0.0", PORT),
        Handler
    )

    log.info(
        "JESUS EXNOVA WEB listo en puerto %s",
        PORT
    )

    server.serve_forever()


if __name__ == "__main__":
    main()
