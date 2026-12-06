import os
import logging
import threading
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from iqoptionapi.api import IQOptionAPI

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)

api = None

class DummyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running")

def run_dummy_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(('0.0.0.0', port), DummyHandler)
    server.serve_forever()

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔥 Bot iniciado.\nEscribe /conectar para enlazar tu cuenta.")

async def conectar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global api
    await update.message.reply_text("⏳ Conectando a Exnova... (máximo 15 segundos)")
    
    email = os.getenv("EXNOVA_EMAIL")
    password = os.getenv("EXNOVA_PASSWORD")
    
    if not email or not password:
        await update.message.reply_text("❌ Faltan las credenciales en Render.")
        return

    try:
        # Creamos la API
        api = IQOptionAPI("ws.exnova.com", email, password)
        
        loop = asyncio.get_event_loop()
        
        # El truco: ejecutamos la conexión en un hilo. 
        # Si la librería lanza el error de on_close, el hilo se cae, pero el bot sigue vivo.
        # Al usar wait_for, esperamos el resultado o el timeout.
        try:
            check, reason = await asyncio.wait_for(
                loop.run_in_executor(None, api.connect), 
                timeout=15.0
            )
        except AttributeError as e:
            # Si el error es por el on_close, lo ignoramos y seguimos
            if "on_close" in str(e):
                await update.message.reply_text("⚠️ Error interno de la librería (on_close). Intentando reconectar...")
                # Aquí podrías intentar un segundo intento, pero por ahora avisamos.
                return
            else:
                raise e
        
        if check:
            saldo = api.get_balance()
            await update.message.reply_text(f"✅ ¡CONECTADO A EXNOVA!\nSaldo actual: ${saldo}")
        else:
            await update.message.reply_text(f"❌ Error de conexión: {reason}")
            
    except asyncio.TimeoutError:
        await update.message.reply_text("❌ Timeout: Exnova no respondió. La IP de Render puede estar bloqueada.")
    except Exception as e:
        await update.message.reply_text(f"❌ Error del sistema: {str(e)}")

def main():
    token = os.getenv("TELEGRAM_TOKEN")
    if not token:
        print("Falta TELEGRAM_TOKEN")
        return

    application = Application.builder().token(token).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("conectar", conectar))
    
    print("✅ Bot escuchando en Telegram...")
    application.run_polling(drop_pending_updates=True)

if __name__ == '__main__':
    threading.Thread(target=run_dummy_server, daemon=True).start()
    main()
