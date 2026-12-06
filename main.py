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

APP_VERSION = "3.1.0-WEB-READONLY"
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
            kwargs={"sslopt": {
                "cert_reqs": ssl.CERT_REQUIRED,
                "check_hostname": True,
                "ca_certs": certifi.where()
            }},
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
        return False, "Escribe tu correo y contraseña de Exnova."

    with connect_lock:
        if api is not None and gv.check_websocket_if_connect == 1:
            return True, "Sesión Exnova ya conectada."
        try:
            client = SecureAPI("ws.trade.exnova.com", email, password)
            client.session.verify = certifi.where()

            # La biblioteca Exnova desactiva trust_env por defecto.
            # Activarlo permite usar HTTPS_PROXY/HTTP_PROXY si Render los define.
            client.session.trust_env = True

            original_request = client.session.request

            def timed_request(*args, **kwargs):
                kwargs.setdefault("timeout", (20, 25))
                return original_request(*args, **kwargs)

            client.session.request = timed_request
            ok, reason = client.connect()
            if not ok:
                last_error = str(reason or "Exnova no confirmó la autenticación")[:500]
                return False, last_error

            api = client
            connected_at = int(time.time())
            last_error = None
            return True, "Cuenta conectada. Modo de solo lectura."
        except requests.exceptions.ConnectTimeout as exc:
            last_error = "Render no pudo abrir conexión con el servidor de autenticación de Exnova. " + str(exc)[:300]
            log.exception("Tiempo agotado conectando con Exnova")
            return False, last_error
        except Exception as exc:
            last_error = str(exc)[:500]
            log.exception("Error conectando con Exnova")
            return False, last_error


def auth_network_check():
    """Comprueba DNS y acceso HTTPS desde el propio servidor Render."""
    host = "auth.trade.exnova.com"
    try:
        addresses = sorted({
            item[4][0]
            for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        })
    except Exception as exc:
        return {
            "ok": False, "stage": "dns", "host": host,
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
            "ok": True, "stage": "https", "host": host,
            "resolved": addresses,
            "httpStatus": int(response.status_code),
            "message": "Render alcanza el host HTTPS de autenticación."
        }
    except requests.exceptions.ConnectTimeout as exc:
        return {
            "ok": False, "stage": "connect_timeout", "host": host,
            "resolved": addresses, "error": str(exc)[:300]
        }
    except requests.exceptions.SSLError as exc:
        return {
            "ok": False, "stage": "tls", "host": host,
            "resolved": addresses, "error": str(exc)[:300]
        }
    except Exception as exc:
        return {
            "ok": False, "stage": "https", "host": host,
            "resolved": addresses, "error": str(exc)[:300]
        }


def candles_for(asset, interval, count=100):
    if api is None or gv.check_websocket_if_connect != 1:
        raise RuntimeError("Primero conecta tu cuenta Exnova.")
    active_id = OP.ACTIVES.get(asset)
    if active_id is None:
        raise ValueError("Activo no reconocido por la biblioteca: " + asset)

    with request_lock:
        api.candles.candles_data = None
        api.getcandles(int(active_id), int(interval), int(count), int(time.time()))
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            rows = api.candles.candles_data
            if rows is not None:
                if not isinstance(rows, list) or not rows:
                    raise RuntimeError("Exnova devolvió una lista de velas vacía.")
                clean = []
                for c in rows:
                    clean.append({
                        "time": int(c.get("from", 0)),
                        "open": float(c.get("open", 0)),
                        "close": float(c.get("close", 0)),
                        "high": float(c.get("max", c.get("high", 0))),
                        "low": float(c.get("min", c.get("low", 0))),
                        "volume": float(c.get("volume", 0))
                    })
                clean.sort(key=lambda x: x["time"])
                age = int(time.time()) - clean[-1]["time"]
                if age < 0 or age > max(int(interval) * 3, 180):
                    raise RuntimeError(
                        "Velas antiguas o desfasadas: última vela hace %s segundos." % age
                    )
                return {
                    "ok": True, "asset": asset, "timeframe": int(interval),
                    "count": len(clean), "lastCandleAgeSeconds": age,
                    "candles": clean
                }
            time.sleep(0.15)
    raise TimeoutError("Exnova no respondió con velas dentro del límite de espera.")


def status():
    live = api is not None and gv.check_websocket_if_connect == 1
    return {
        "ok": True, "app": "JESUS EXNOVA", "version": APP_VERSION,
        "connected": bool(live),
        "websocket": "CONNECTED" if live else "DISCONNECTED",
        "accountMode": "READ_ONLY", "tradingEnabled": False,
        "connectedAt": connected_at, "lastError": last_error
    }


class Handler(BaseHTTPRequestHandler):
    def send_json(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if urlparse(self.path).path != "/api/connect":
            return self.send_json(404, {"ok": False, "error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 12000:
                raise ValueError("Solicitud de inicio de sesión no válida.")
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            ok, message = connect_exnova(data.get("email"), data.get("password"))
            return self.send_json(200 if ok else 503, {
                "ok": bool(ok), "connected": bool(ok), "message": message,
                "error": None if ok else message, "tradingEnabled": False
            })
        except Exception as exc:
            return self.send_json(400, {
                "ok": False, "connected": False, "error": str(exc)[:250],
                "tradingEnabled": False
            })

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            page = STATIC / "index.html"
            if not page.exists():
                return self.send_json(404, {"ok": False, "error": "Falta static/index.html"})
            body = page.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)

        if parsed.path == "/health":
            return self.send_json(200, {
                "ok": True, "version": APP_VERSION, "tradingEnabled": False
            })
        if parsed.path == "/api/status":
            return self.send_json(200, status())
        if parsed.path == "/api/network-check":
            return self.send_json(200, auth_network_check())
        if parsed.path == "/api/candles":
            try:
                q = parse_qs(parsed.query)
                asset = q.get("asset", ["EURUSD"])[0].upper()
                tf = int(q.get("timeframe", ["60"])[0])
                count = min(200, max(10, int(q.get("count", ["100"])[0])))
                if tf not in (60, 300, 900, 1800, 3600):
                    raise ValueError("Marco temporal no permitido.")
                return self.send_json(200, candles_for(asset, tf, count))
            except Exception as exc:
                return self.send_json(503, {
                    "ok": False, "error": str(exc), "tradingEnabled": False
                })
        return self.send_json(404, {"ok": False, "error": "Not found"})

    def log_message(self, fmt, *args):
        log.info(fmt, *args)


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log.info("JESUS EXNOVA WEB listo en puerto %s", PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
