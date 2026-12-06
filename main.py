async def conectar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global api
    await update.message.reply_text("⏳ Conectando a IQ Option... (espera)")
    
    email = os.getenv("EXNOVA_EMAIL")
    password = os.getenv("EXNOVA_PASSWORD")
    
    if not email or not password:
        await update.message.reply_text("❌ Faltan las credenciales en Render.")
        return

    try:
        api = IQ_Option(email, password)
        
        # FORZAMOS UN TIMEOUT PARA QUE NO SE QUEDE COLGADO
        api.api.socket.set_timeout(10) 
        
        check, reason = api.connect()
        
        if check:
            saldo = api.get_balance()
            await update.message.reply_text(f"✅ ¡Conectado con éxito!\nSaldo actual: ${saldo}")
        else:
            await update.message.reply_text(f"❌ Error de conexión: {reason}")
            
    except Exception as e:
        await update.message.reply_text(f"❌ Error del sistema: {str(e)}")
