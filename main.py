
import os
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
    MenuButtonWebApp,
)
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

APP_NAME = "JESUS EXNOVA"
APP_VERSION = "2.0.0-READONLY"

BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN", "")
WEB_APP_URL = os.getenv(
    "WEB_APP_URL",
    os.getenv("RENDER_EXTERNAL_URL", "")
).rstrip("/")

PORT = int(os.getenv("PORT", "10000"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(APP_NAME)


def json_response(handler, status, data):
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


class JesusHandler(BaseHTTPRequestHandler):

    def log_message(self, fmt, *args):
        logger.info("%s - %s", self.address_string(), fmt % args)

    def do_GET(self):
        path = urlparse(self.path).path

        if path in ("/", "/index.html"):
            try:
                with open("static/index.html", "rb") as file:
                    content = file.read()

                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    "text/html; charset=utf-8"
                )
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(content)
            except FileNotFoundError:
                json_response(self, 404, {
                    "ok": False,
                    "error": "No se encontró static/index.html"
                })
            return

        if path == "/health":
            json_response(self, 200, {
                "ok": True,
                "app": APP_NAME,
                "status": "online",
                "version": APP_VERSION,
                "tradingEnabled": False,
            })
            return

        if path == "/api/status":
            json_response(self, 200, {
                "ok": True,
                "app": APP_NAME,
                "version": APP_VERSION,
                "server": "ONLINE",
                "telegramConfigured": bool(BOT_TOKEN),
                "webAppConfigured": bool(WEB_APP_URL),
                "exnovaLogin": "EXTERNAL_OFFICIAL_PAGE",
                "marketDataConnected": False,
                "marketDataStatus": "NOT_VERIFIED",
                "tradingEnabled": False,
                "message": (
                    "La página oficial de Exnova puede abrirse, "
                    "pero iniciar sesión allí no comparte automáticamente "
                    "la sesión ni las velas con este servidor."
                ),
            })
            return

        json_response(self, 404, {
            "ok": False,
            "error": "Ruta no encontrada"
        })

    def do_POST(self):
        path = urlparse(self.path).path

        if path == "/api/analyze":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b"{}"
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                json_response(self, 400, {
                    "ok": False,
                    "error": "Solicitud JSON inválida"
                })
                return

            asset = str(payload.get("asset", "EURUSD"))[:30]
            timeframe = payload.get("timeframe", 60)

            json_response(self, 503, {
                "ok": False,
                "asset": asset,
                "timeframe": timeframe,
                "signal": "NO_DATA",
                "marketDataConnected": False,
                "tradingEnabled": False,
                "message": (
                    "SIN DATOS: todavía no existe una conexión "
                    "verificada que entregue velas nuevas de Exnova. "
                    "No se generará una señal falsa."
                ),
            })
            return

        json_response(self, 404, {
            "ok": False,
            "error": "Ruta no encontrada"
        })


async def start_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not update.message:
        return

    if WEB_APP_URL:
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "🚀 ABRIR JESÚS EXNOVA",
                web_app=WebAppInfo(url=WEB_APP_URL)
            )
        ]])

        await update.message.reply_text(
            "🤖 JESÚS EXNOVA\n\n"
            "Mini App preparada.\n"
            "Estado: SOLO LECTURA\n"
            "Operaciones: DESACTIVADAS\n\n"
            "Abre la aplicación desde el botón:",
            reply_markup=keyboard
        )
    else:
        await update.message.reply_text(
            "JESÚS EXNOVA está iniciado, pero falta configurar "
            "WEB_APP_URL en Render."
        )


async def app_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not update.message:
        return

    if not WEB_APP_URL:
        await update.message.reply_text(
            "Falta configurar WEB_APP_URL en Render."
        )
        return

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "🚀 ABRIR JESÚS EXNOVA",
            web_app=WebAppInfo(url=WEB_APP_URL)
        )
    ]])

    await update.message.reply_text(
        "Abre tu Mini App:",
        reply_markup=keyboard
    )


async def estado_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not update.message:
        return

    await update.message.reply_text(
        "📡 JESÚS EXNOVA\n\n"
        f"Servidor: ONLINE\n"
        f"Versión: {APP_VERSION}\n"
        f"Mini App: {'CONFIGURADA' if WEB_APP_URL else 'FALTA URL'}\n"
        "Datos de mercado: NO VERIFICADOS\n"
        "Operaciones: DESACTIVADAS"
    )


async def configure_telegram_menu(application):
    if not WEB_APP_URL:
        logger.warning("WEB_APP_URL no configurada; menú Mini App omitido.")
        return

    try:
        await application.bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="Abrir Jesús Exnova",
                web_app=WebAppInfo(url=WEB_APP_URL)
            )
        )
        logger.info("Menú de Telegram configurado.")
    except Exception:
        logger.exception("No se pudo configurar el menú de Telegram.")


def run_telegram():
    if not BOT_TOKEN:
        logger.warning("BOT_TOKEN no configurado. Telegram desactivado.")
        return

    try:
        application = Application.builder().token(BOT_TOKEN).build()

        application.add_handler(CommandHandler("start", start_command))
        application.add_handler(CommandHandler("app", app_command))
        application.add_handler(CommandHandler("estado", estado_command))

        async def post_init(app):
            await configure_telegram_menu(app)

        application.post_init = post_init

        logger.info("Iniciando bot de Telegram...")

        application.run_polling(
            drop_pending_updates=True,
            stop_signals=None
        )

    except Exception:
        logger.exception("Error ejecutando el bot de Telegram.")


def main():
    telegram_thread = threading.Thread(
        target=run_telegram,
        name="telegram-worker",
        daemon=True
    )
    telegram_thread.start()

    server = ThreadingHTTPServer(
        ("0.0.0.0", PORT),
        JesusHandler
    )

    logger.info(
        "%s versión %s iniciado en puerto %s",
        APP_NAME,
        APP_VERSION,
        PORT
    )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Cerrando servidor...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
