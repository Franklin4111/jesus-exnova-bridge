async def conectar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global api
    await update.message.reply_text("⏳ Conectando a Exnova... (espera unos segundos)")
    
    email = os.getenv("EXNOVA_EMAIL")
    password = os.getenv("EXNOVA_PASSWORD")
    
    if not email or not password:
        await update.message.reply_text("❌ Faltan las credenciales en Render.")
        return

    try:
        # 1. Creamos el objeto
        api = IQ_Option(email, password)
        
        # 2. LA MAGIA: Forzamos la URL de Exnova
        api.api.host = "wss://ws.exnova.com" 
        
        # 3. Intentamos conectar
        check, reason = api.connect()
        
        if check:
            saldo = api.get_balance()
            await update.message.reply_text(f"✅ ¡Conectado con éxito a Exnova!\nSaldo actual: ${saldo}")
        else:
            # Si falla, te dirá exactamente por qué
            await update.message.reply_text(f"❌ Error de conexión: {reason}")
            
    except Exception as e:
        await update.message.reply_text(f"❌ Error del sistema: {str(e)}")
