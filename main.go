package main

import (
	"log"
	"os"
	"time"

	"github.com/mymmrac/telego"
	th "github.com/mymmrac/telego/telegohandler"
)

func main() {
	// 1. Obtener el token
	botToken := os.Getenv("TELEGRAM_TOKEN")
	if botToken == "" {
		log.Fatal("Falta TELEGRAM_TOKEN")
	}

	// 2. Crear el bot
	bot, err := telego.NewBot(botToken, telego.WithDefaultDebugLogger())
	if err != nil {
		log.Fatal("Error al crear el bot: ", err)
	}

	// 3. Inicializar Exnova (usará las variables de entorno de Render)
	exnova, err := NewExnovaClient()
	if err != nil {
		log.Println("⚠️ Advertencia: No se pudo conectar a Exnova:", err)
	} else {
		log.Println("✅ Exnova conectado (simulado)")
	}

	// 4. Configurar actualizaciones
	updates, _ := bot.UpdatesViaLongPolling(nil)
	bh, _ := th.NewBotHandler(bot, updates)
	defer bh.Stop()

	// 5. Comando /start
	bh.Handle(func(bot *telego.Bot, update telego.Update) {
		chatID := update.Message.Chat.ID
		bot.SendMessage(&telego.SendMessageParams{
			ChatID: telego.ChatID{ID: chatID},
			Text:   "🔥 Bot Exnova listo. Usa /operar para probar la conexión.",
		})
	}, th.CommandEqual("start"))

	// 6. Comando /operar
	bh.Handle(func(bot *telego.Bot, update telego.Update) {
		chatID := update.Message.Chat.ID
		
		if exnova != nil && exnova.IsLogged {
			bot.SendMessage(&telego.SendMessageParams{
				ChatID: telego.ChatID{ID: chatID},
				Text:   "✅ Cuenta conectada. ¡Listo para operar!",
			})
		} else {
			bot.SendMessage(&telego.SendMessageParams{
				ChatID: telego.ChatID{ID: chatID},
				Text:   "❌ Error: No estás conectado a Exnova. Revisa las credenciales en Render o la lógica de login.",
			})
		}
	}, th.CommandEqual("operar"))

	// 7. Iniciar
	log.Println("✅ Bot escuchando en Telegram...")
	bh.Start()
	
	for {
		time.Sleep(time.Second)
	}
}
