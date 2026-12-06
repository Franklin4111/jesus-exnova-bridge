
import os
import ssl
import time
import json
import logging
import threading
import asyncio
import socket
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import certifi
import exnovaapi.global_value as gv
import exnovaapi.constants as OP
from exnovaapi.api import ExnovaAPI
from exnovaapi.ws.client import WebsocketClient
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, ContextTypes

APP_VERSION = "2.3.0-DIAGNOSTIC-READONLY"
PORT = int(os.getenv("PORT", "10000"))
STATIC = Path(__file__).parent / "static"
EXNOVA_AUTH_HOST = "auth.trade.exnova.com"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("JESUS-EXNOVA")

api = None
last_error = None
connected_at = None
connect_lock = threading.Lock()
request_lock = threading.Lock()


def diagnose_exnova():
    """Comprueba DNS, TCP y TLS desde el servidor Render."""
    result = {
        "host": EXNOVA_AUTH_HOST,
        "dns": "NOT_TESTED",
        "tcp": "NOT_TESTED",
        "tls": "NOT_TESTED",
        "http": "NOT_TESTED",
        "tradingEnabled": False
    }

    try:
        addresses = socket.getaddrinfo(
            EXNOVA_AUTH_HOST,
            443,
            type=socket.SOCK_STREAM
        )
        ips = list(dict.fromkeys(item[4][0] for item in addresses))
        result["dns"] = "OK"
        result["resolvedIPs"] = ips
    except Exception as exc:
        result["dns"] = "FAILED"
        result["error"] = "DNS: " + str(exc)[:250]
        return result

    raw_socket = None
    tls_socket = None

    try:
        raw_socket = socket.create_connection(
            (EXNOVA_AUTH_HOST, 443),
            timeout=7
        )
        result["tcp"] = "OK"
    except Exception as exc:
        result["tcp"] = "FAILED"
        result["error"] = "TCP: " + str(exc)[:250]
        return result

    try:
        context = ssl.create_default_context(cafile=certifi.where())
        tls_socket = context.wrap_socket(
            raw_socket,
            server_hostname=EXNOVA_AUTH_HOST
        )
        result["tls"] = "OK"
        result["tlsVersion"] = tls_socket.version()

        request = (
            "GET /api/v2/login HTTP/1.1\r\n"
            "Host: " + EXNOVA_AUTH_HOST + "\r\n"
            "Connection: close\r\n"
            "User-Agent: JESUS-EXNOVA-DIAGNOSTIC\r\n\r\n"
        )
        tls_socket.settimeout(7)
        tls_socket.sendall(request.encode("ascii"))

        response = tls_socket.recv(1024).decode(
            "iso-8859-1",
            errors="replace"
        )
        first_line = response.splitlines()[0] if response else "NO_RESPONSE"

        result["http"] = "RESPONSE_RECEIVED"
        result["httpStatusLine"] = first_line[:180]

    except Exception as exc:
        result["tls"] = "FAILED"
        result["error"] = "TLS/HTTPS: " + str(exc)[:250]

    finally:
        if tls_socket:
            try:
                tls_socket.close()
            except Exception:
                pass
        elif raw_socket:
            try:
                raw_socket.close()
            except Exception:
                pass

    return result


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


def connect_exnova():
    global api, last_error, connected_at

    email = os.getenv("EXNOVA_EMAIL")
    password = os.getenv("EXNOVA_PASSWORD")

    if not email or not password:
        last_error = "Faltan EXNOVA_EMAIL o EXNOVA_PASSWORD"
        return False, last_error

    with connect_lock:
        if api is not None and gv.check_websocket_if_connect == 1:
            return True, "Sesión ya conectada"

        try:
            client = SecureAPI(
                "ws.trade.exnova.com",
                email,
                password
            )
            client.session.verify = certifi.where()

            original = client.session.request

            def timed_request(*args, **kwargs):
                kwargs.setdefault("timeout", (15, 30))
                return original(*args, **kwargs)

            client.session.request = timed_request

            ok, reason = client.connect()

            if not ok:
                last_error = str(reason)[:500]
                return False, last_error

            api = client
            connected_at = int(time.time())
            last_error = None

            return True, "Conexión autenticada. Modo solo lectura."

        except Exception as exc:
            last_error = str(exc)[:500]
            log.exception("Error conectando con Exnova")
            return False, last_error


def candles_for(asset, interval, count=100):
    if api is None or gv.check_websocket_if_connect != 1:
        raise RuntimeError("Exnova no está conectado")

    active_id = OP.ACTIVES.get(asset)

    if active_id is None:
        raise ValueError("Activo no reconocido: " + asset)

    with request_lock:
        api.candles.candles_data = None
        api.getcandles(
            int(active_id),
            int(interval),
            int(count),
            int(time.time())
        )

        deadline = time.monotonic() + 18

        while time.monotonic() < deadline:
            rows = api.candles.candles_data

            if rows is not None:
                if not isinstance(rows, list) or not rows:
                    raise RuntimeError("Exnova devolvió velas vacías")

                clean = []

                for candle in rows:
                    clean.append({
                        "time": int(candle.get("from", 0)),
                        "open": float(candle.get("open", 0)),
                        "close": float(candle.get("close", 0)),
                        "high": float(
                            candle.get("max", candle.get("high", 0))
                        ),
                        "low": float(
                            candle.get("min", candle.get("low", 0))
                        ),
                        "volume": float(candle.get("volume", 0))
                    })

                clean.sort(key=lambda item: item["time"])
                age = int(time.time()) - clean[-1]["time"]

                if age > max(int(interval) * 3, 180):
                    raise RuntimeError(
                        "Velas antiguas: última vela hace %s segundos" % age
                    )

                return {
                    "ok": True,
                    "asset": asset,
                    "timeframe": int(interval),
                    "count": len(clean),
                    "lastCandleAgeSeconds": age,
                    "candles": clean
                }

            time.sleep(0.15)

    raise TimeoutError("Exnova no respondió con velas")


def get_status():
    live = api is not None and gv.check_websocket_if_connect == 1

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


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = os.getenv("WEB_APP_URL")
    keyboard = None

    if url and url.startswith("https://"):
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "🚀 ABRIR JESÚS EXNOVA",
                web_app=WebAppInfo(url=url)
            )
        ]])

    await update.effective_message.reply_text(
        "🔥 JESÚS EXNOVA\n"
        "Modo SOLO LECTURA.\n"
        "Operaciones desactivadas.\n\n"
        "/conectar - Conectar cuenta\n"
        "/estado - Consultar conexión",
        reply_markup=keyboard
    )


async def conectar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("Conectando con Exnova...")
    ok, message = await asyncio.to_thread(connect_exnova)

    await update.effective_message.reply_text(
        ("✅ " if ok else "❌ ") + message
    )


async def estado_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    status = get_status()

    await update.effective_message.reply_text(
        ("🟢 CONECTADO" if status["connected"] else "🔴 DESCONECTADO")
        + "\nWebSocket: " + status["websocket"]
        + "\nModo: SOLO LECTURA"
        + "\nOperaciones: DESACTIVADAS"
        + ("\nError: " + str(last_error) if last_error else "")
    )


class Handler(BaseHTTPRequestHandler):
    def send_json(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode()

        self.send_response(code)
        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8"
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        parsed = urlparse(self.path)

        if parsed.path == "/api/connect":
            ok, message = connect_exnova()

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

        return self.send_json(
            404,
            {"ok": False, "error": "Not found"}
        )

    def do_GET(self):
        parsed = urlparse(self.path)

        if parsed.path in ("/", "/index.html"):
            file = STATIC / "index.html"

            if not file.exists():
                return self.send_json(
                    404,
                    {"ok": False, "error": "Falta static/index.html"}
                )

            body = file.read_bytes()
            self.send_response(200)
            self.send_header(
                "Content-Type",
                "text/html; charset=utf-8"
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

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
            return self.send_json(200, get_status())

        if parsed.path == "/api/diagnostics/exnova":
            diagnostic = diagnose_exnova()
            return self.send_json(200, diagnostic)

        if parsed.path == "/api/candles":
            q = parse_qs(parsed.query)
            asset = q.get("asset", ["EURUSD"])[0].upper()
            timeframe = int(q.get("timeframe", ["60"])[0])
            count = min(
                200,
                max(10, int(q.get("count", ["100"])[0]))
            )

            if timeframe not in (60, 300, 900, 1800, 3600):
                return self.send_json(
                    400,
                    {
                        "ok": False,
                        "error": "Marco temporal no permitido"
                    }
                )

            try:
                return self.send_json(
                    200,
                    candles_for(asset, timeframe, count)
                )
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


def run_http():
    server = ThreadingHTTPServer(
        ("0.0.0.0", PORT),
        Handler
    )
    server.serve_forever()


def main():
    threading.Thread(
        target=run_http,
        daemon=True
    ).start()

    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN")

    if not token:
        log.error("Falta BOT_TOKEN")
        return

    application = Application.builder().token(token).build()

    application.add_handler(CommandHandler("start", start_cmd))
    application.add_handler(CommandHandler("conectar", conectar_cmd))
    application.add_handler(CommandHandler("estado", estado_cmd))

    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
