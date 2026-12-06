package main

import (
	"fmt"
	"log"
	"os"
	"time"

	"github.com/mymmrac/telego"
	th "github.com/mymmrac/telego/telegohandler"
)

func main() {
	// 1. Obtener el token de Telegram desde las variables de entorno
	botToken := os.Getenv("TELEGRAM_TOKEN")
	if botToken == "" {
		log.Fatal("Falta la variable TELEGRAM_TOKEN")
	}

	// 2. Crear el bot
	bot, err := telego.NewBot(botToken, telego.WithDefaultDebugLogger())
	if err != nil {
		log.Fatal("Error al crear el bot: ", err)
	}

	// 3. Obtener actualizaciones (mensajes de Telegram)
	updates, _ := bot.UpdatesViaLongPolling(nil)

	// 4. Crear el manejador de comandos
	bh, _ := th.NewBotHandler(bot, updates)
	defer bh.Stop()

	// 5. Comando /start
	bh.Handle(func(bot *telego.Bot, update telego.Update) {
		chatID := update.Message.Chat.ID
		bot.SendMessage(&telego.SendMessageParams{
			ChatID: telego.ChatID{ID: chatID},
			Text:   "🔥 ¡Bot de Exnova listo, Bro! Escribe /operar para empezar.",
		})
	}, th.CommandEqual("start"))

	// 6. Comando /operar (por ahora solo responde, luego conectaremos Exnova)
	bh.Handle(func(bot *telego.Bot, update telego.Update) {
		chatID := update.Message.Chat.ID
		bot.SendMessage(&telego.SendMessageParams{
			ChatID: telego.ChatID{ID: chatID},
			Text:   "⏳ Conectando a Exnova... (esto lo programamos después)",
		})
	}, th.CommandEqual("operar"))

	// 7. Iniciar el bot
	log.Println("✅ Bot iniciado y escuchando...")
	bh.Start()
	
	// Mantener vivo el proceso
	for {
		time.Sleep(time.Second)
	}
}
