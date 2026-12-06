async def conectar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global api
    await update.message.reply_text("⏳ Conectando... (espera unos segundos)")
    
    email = os.getenv("EXNOVA_EMAIL")
    password = os.getenv("EXNOVA_PASSWORD")
    
    if not email or not password:
        await update.message.reply_text("❌ Faltan las credenciales en Render.")
        return

    try:
        # Importamos requests para forzar la cabecera
        import requests
        
        # TRUCO: Le decimos a la librería que somos un navegador web real
        # Esto engaña a Cloudflare y evita que bloquee la conexión desde Render
        api = IQ_Option(email, password)
        api.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })
        
        # Intentamos conectar
        check, reason = api.connect()
        
        if check:
            saldo = api.get_balance()
            await update.message.reply_text(f"✅ ¡Conectado con éxito!\nSaldo actual: ${saldo}")
        else:
            await update.message.reply_text(f"❌ Error de conexión: {reason}")
            
    except Exception as e:
        await update.message.reply_text(f"❌ Error del sistema: {str(e)}")
