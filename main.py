import os
import logging
import threading
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from iqoptionapi.api import IQOptionAPI
import websocket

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

async def probar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔍 Probando URLs de servidores...")
    
    email = os.getenv("EXNOVA_EMAIL")
    password = os.getenv("EXNOVA_PASSWORD")
    
    if not email or not password:
        await update.message.reply_text("❌ Faltan las credenciales.")
        return

    # Parche para que no explote
    def parche_on_close(self, *args, **kwargs):
        pass
    websocket.WebSocketApp.on_close = parche_on_close

    urls = [
        "iqoption.com",
        "ws.iqoption.com",
        "eu.iqoption.com",
        "ws.eu.iqoption.com",
        "exnova.com",
        "ws.exnova.com",
        "api.exnova.com"
    ]

    for url in urls:
        try:
            await update.message.reply_text(f"Probando: {url}...")
            api = IQOptionAPI(url, email, password)
            loop = asyncio.get_event_loop()
            
            # Intentamos conectar rápido (5 segundos)
            check, reason = await asyncio.wait_for(
                loop.run_in_executor(None, api.connect), 
                timeout=5.0
            )
            
            if check:
                await update.message.reply_text(f"✅ ¡ÉXITO! Conectado usando: {url}")
                return # Si funciona, paramos
            else:
                await update.message.reply_text(f"❌ Falló {url}: {reason}")
                
        except asyncio.TimeoutError:
            await update.message.reply_text(f"⏳ Timeout en {url}")
        except Exception as e:
            await update.message.reply_text(f"❌ Error en {url}: {str(e)[:50]}...")
            
    await update.message.reply_text("🏁 Prueba terminada. Ninguna URL funcionó.")

# Mantenemos el comando conectar por si acaso
async def conectar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Usa /probar para buscar el servidor correcto primero.")

def main():
    token = os.getenv("TELEGRAM_TOKEN")
    if not token:
        print("Falta TELEGRAM_TOKEN")
        return

    application = Application.builder().token(token).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("probar", probar))
    application.add_handler(CommandHandler("conectar", conectar))
    
    print("✅ Bot escuchando en Telegram...")
    application.run_polling(drop_pending_updates=True)

if __name__ == '__main__':
    threading.Thread(target=run_dummy_server, daemon=True).start()
    main()
