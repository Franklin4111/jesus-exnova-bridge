import os
import logging
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from iqoptionapi.stable_api import IQ_Option

# Configurar logs
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)

# Variables globales
api = None
usuario_actual = None

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔥 Bot real iniciado.\nEscribe /conectar para enlazar tu cuenta de Exnova.")

async def conectar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global api, usuario_actual
    
    await update.message.reply_text("⏳ Conectando a Exnova...")
    
    # Credenciales desde Render
    email = os.getenv("EXNOVA_EMAIL")
    password = os.getenv("EXNOVA_PASSWORD")
    
    if not email or not password:
        await update.message.reply_text("❌ Faltan las credenciales en Render.")
        return

    try:
        # Iniciar sesión real usando la librería
        api = IQ_Option(email, password)
        check, reason = api.connect()
        
        if check:
            usuario_actual = api.get_balance() # Verificar que responde
            await update.message.reply_text(f"✅ ¡Conectado con éxito a Exnova!\nSaldo actual: ${usuario_actual}")
        else:
            await update.message.reply_text(f"❌ Error de conexión: {reason}")
            
    except Exception as e:
        await update.message.reply_text(f"❌ Error del sistema: {str(e)}")

def main():
    # Token de Telegram desde Render
    token = os.getenv("TELEGRAM_TOKEN")
    if not token:
        print("Falta TELEGRAM_TOKEN")
        return

    # Iniciar el bot
    application = Application.builder().token(token).build()
    
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("conectar", conectar))
    
    print("✅ Bot escuchando en Telegram...")
    application.run_polling()

if __name__ == '__main__':
    main()
