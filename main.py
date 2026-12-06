import os
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from iqoptionapi.stable_api import IQ_Option

# Configurar logs
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)

api = None

# --- EL TRUCO PARA ENGAÑAR A RENDER ---
class DummyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running")

def run_dummy_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(('0.0.0.0', port), DummyHandler)
    server.serve_forever()
# --------------------------------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔥 Bot real iniciado.\nEscribe /conectar para enlazar tu cuenta.")

async def conectar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global api
    await update.message.reply_text("⏳ Conectando a IQ Option... (espera unos segundos)")
    
    # Recuerda cambiar estas variables en Render por las de IQ Option
    email = os.getenv("EXNOVA_EMAIL")
    password = os.getenv("EXNOVA_PASSWORD")
    
    if not email or not password:
        await update.message.reply_text("❌ Faltan las credenciales en Render.")
        return

    try:
        # Creamos el objeto
        api = IQ_Option(email, password)
        
        # Al no forzar la URL, la librería va directo a IQ Option
        check, reason = api.connect()
        
        if check:
            saldo = api.get_balance()
            await update.message.reply_text(f"✅ ¡Conectado con éxito a IQ Option!\nSaldo actual: ${saldo}")
        else:
            await update.message.reply_text(f"❌ Error de conexión: {reason}")
            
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
    # Encendemos el servidor falso en un hilo para que Render no chille
    threading.Thread(target=run_dummy_server, daemon=True).start()
    main()
