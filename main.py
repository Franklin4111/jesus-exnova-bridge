
import os
import ssl
import time
import logging
import threading
import asyncio

import certifi

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes
)

from exnovaapi.api import ExnovaAPI
from exnovaapi.ws.client import WebsocketClient
import exnovaapi.global_value as global_value


# =====================================================
# CONFIGURACION
# =====================================================

APP_NAME = "JESUS EXNOVA"
APP_VERSION = "1.2.0-READONLY"

PORT = int(os.getenv("PORT", "10000"))

HTTP_CONNECT_TIMEOUT = 10
HTTP_READ_TIMEOUT = 20
CONNECT_TIMEOUT = 50

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(APP_NAME)

exnova_client = None
connect_thread = None
connect_event = threading.Event()
connect_result = None

state_lock = threading.Lock()


# =====================================================
# API EXNOVA CON TLS VERIFICADO
# =====================================================

class SecureExnovaAPI(ExnovaAPI):

    def start_websocket(self):

        global_value.check_websocket_if_connect = None
        global_value.check_websocket_if_error = False
        global_value.websocket_error_reason = None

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

        deadline = time.monotonic() + 15

        while time.monotonic() < deadline:

            if global_value.check_websocket_if_error:
                return (
                    False,
                    str(global_value.websocket_error_reason)
                )

            if global_value.check_websocket_if_connect == 1:
                return True, None

            if global_value.check_websocket_if_connect == 0:
                return False, "WebSocket cerrado."

            time.sleep(0.1)

        return False, "Tiempo agotado esperando el WebSocket."


# =====================================================
# CONEXION EXNOVA
# =====================================================

def connect_worker(email, password):

    global exnova_client
    global connect_result

    api = None

    try:

        logger.info("Iniciando conexion con Exnova.")

        api = SecureExnovaAPI(
            "ws.trade.exnova.com",
            email,
            password
        )

        api.session.verify = certifi.where()

        original_request = api.session.request

        def request_with_timeout(*args, **kwargs):

            kwargs.setdefault(
                "timeout",
                (HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
            )

            return original_request(*args, **kwargs)

        api.session.request = request_with_timeout

        status, reason = api.connect()

        if status is True:

            exnova_client = api

            connect_result = {
                "ok": True,
                "message": "Sesion Exnova conectada."
            }

            logger.info("Conexion Exnova establecida.")

        else:

            connect_result = {
                "ok": False,
                "message": str(reason)[:300]
            }

            logger.warning(
                "No se pudo confirmar la conexion: %s",
                str(reason)[:200]
            )

    except Exception as error:

        logger.exception("Error conectando con Exnova.")

        connect_result = {
            "ok": False,
            "message": str(error)[:300]
        }

        if api is not None:
            try:
                api.session.close()
            except Exception:
                pass

    finally:

        connect_event.set()


# =====================================================
# TELEGRAM /START
# =====================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "🔥 JESUS EXNOVA\n\n"
        "Puente de conexion Exnova.\n"
        "Modo: SOLO LECTURA.\n\n"
        "Comandos disponibles:\n"
        "/conectar - Conectar cuenta\n"
        "/estado - Consultar conexion"
    )


# =====================================================
# TELEGRAM /CONECTAR
# =====================================================

async def conectar(update: Update, context: ContextTypes.DEFAULT_TYPE):

    global connect_thread
    global connect_result

    email = os.getenv("EXNOVA_EMAIL")
    password = os.getenv("EXNOVA_PASSWORD")

    if not email or not password:

        await update.message.reply_text(
            "❌ Faltan EXNOVA_EMAIL o EXNOVA_PASSWORD "
            "en las variables de Render."
        )

        return

    with state_lock:

        if (
            exnova_client is not None
            and global_value.check_websocket_if_connect == 1
        ):

            await update.message.reply_text(
                "✅ Ya existe una sesion Exnova conectada."
            )

            return

        if connect_thread is not None and connect_thread.is_alive():

            await update.message.reply_text(
                "⏳ Hay un intento de conexion en curso. "
                "Espera a que termine."
            )

            return

        connect_event.clear()
        connect_result = None

        connect_thread = threading.Thread(
            target=connect_worker,
            args=(email, password),
            daemon=True
        )

        connect_thread.start()

    await update.message.reply_text(
        "⏳ Conectando con Exnova...\n"
        "Esperando confirmacion de sesion."
    )

    deadline = time.monotonic() + CONNECT_TIMEOUT

    while not connect_event.is_set():

        if time.monotonic() >= deadline:

            await update.message.reply_text(
                "⚠️ Exnova no confirmo la conexion a tiempo.\n"
                "La sesion sigue SIN VERIFICAR.\n"
                "Consulta los Logs de Render."
            )

            return

        await asyncio.sleep(0.25)

    result = connect_result

    if result and result.get("ok"):

        await update.message.reply_text(
            "✅ CONEXION EXNOVA ESTABLECIDA\n\n"
            "WebSocket: CONECTADO\n"
            "Sesion: AUTENTICADA\n"
            "Modo: SOLO LECTURA\n"
            "Operaciones: DESACTIVADAS\n\n"
            "Usa /estado para consultar."
        )

    else:

        message = (
            result.get("message", "Error desconocido")
            if result else "No se recibio respuesta."
        )

        await update.message.reply_text(
            "❌ NO SE PUDO CONFIRMAR LA CONEXION\n\n"
            + message
        )


# =====================================================
# TELEGRAM /ESTADO
# =====================================================

async def estado(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if (
        exnova_client is not None
        and global_value.check_websocket_if_connect == 1
    ):

        await update.message.reply_text(
            "🟢 EXNOVA CONECTADO\n"
            "WebSocket: ACTIVO\n"
            "Modo: SOLO LECTURA\n"
            "Operaciones: DESACTIVADAS"
        )

    else:

        await update.message.reply_text(
            "🔴 EXNOVA SIN CONEXION CONFIRMADA.\n"
            "Usa /conectar para intentar conectar."
        )


# =====================================================
# SERVIDOR HTTP RENDER
# =====================================================

class HealthHandler(BaseHTTPRequestHandler):

    def do_GET(self):

        if self.path == "/health":

            body = (
                '{"ok":true,'
                '"app":"JESUS EXNOVA",'
                '"version":"1.2.0-READONLY",'
                '"tradingEnabled":false}'
            ).encode("utf-8")

        else:

            body = (
                '{"app":"JESUS EXNOVA",'
                '"status":"online",'
                '"version":"1.2.0-READONLY"}'
            ).encode("utf-8")

        self.send_response(200)

        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8"
        )

        self.send_header("Content-Length", str(len(body)))

        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def run_server():

    server = ThreadingHTTPServer(
        ("0.0.0.0", PORT),
        HealthHandler
    )

    logger.info("Servidor HTTP activo en puerto %s", PORT)

    server.serve_forever()


# =====================================================
# INICIO PRINCIPAL
# =====================================================

def main():

    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN")

    if not token:

        logger.error("Falta BOT_TOKEN en Render.")

        return

    threading.Thread(
        target=run_server,
        daemon=True
    ).start()

    application = (
        Application.builder()
        .token(token)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        CommandHandler("conectar", conectar)
    )

    application.add_handler(
        CommandHandler("estado", estado)
    )

    logger.info(
        "%s %s iniciado.",
        APP_NAME,
        APP_VERSION
    )

    application.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
