package main

import (
	"fmt"
	"log"
	"os"
	"time"

	"github.com/mymmrac/telego"
	th "github.com/mymmrac/telego/telegohandler"
)

// Variables globales para el control de riesgo
var (
	operacionesHoy = 0
	perdidasHoy    = 0
	botActivo      = false
	exnovaClient   *ExnovaClient
)

func main() {
	botToken := os.Getenv("TELEGRAM_TOKEN")
	if botToken == "" {
		log.Fatal("Falta TELEGRAM_TOKEN")
	}

	// Intentar conectar a Exnova al arrancar
	var err error
	exnovaClient, err = NewExnovaClient()
	if err != nil {
		log.Println("⚠️ Advertencia Exnova:", err)
	}

	bot, err := telego.NewBot(botToken, telego.WithDefaultDebugLogger())
	if err != nil {
		log.Fatal("Error al crear el bot: ", err)
	}

	updates, _ := bot.UpdatesViaLongPolling(nil)
	bh, _ := th.NewBotHandler(bot, updates)
	defer bh.Stop()

	// COMANDO /start
	bh.Handle(func(bot *telego.Bot, update telego.Update) {
		chatID := update.Message.Chat.ID
		bot.SendMessage(&telego.SendMessageParams{
			ChatID: telego.ChatID{ID: chatID},
			Text:   "🔥 ¡Bot de Exnova listo, Bro!\n\nUsa /operar para iniciar.\nUsa /detener para parar.\nUsa /estado para ver contadores.",
		})
	}, th.CommandEqual("start"))

	// COMANDO /operar
	bh.Handle(func(bot *telego.Bot, update telego.Update) {
		chatID := update.Message.Chat.ID
		if exnovaClient == nil || !exnovaClient.IsLogged {
			bot.SendMessage(&telego.SendMessageParams{
				ChatID: telego.ChatID{ID: chatID},
				Text:   "❌ Error: No estás conectado a Exnova (Revisa las variables en Render).",
			})
			return
		}
		
		botActivo = true
		operacionesHoy = 0
		perdidasHoy = 0
		
		bot.SendMessage(&telego.SendMessageParams{
			ChatID: telego.ChatID{ID: chatID},
			Text:   "🚀 MODO AUTOMÁTICO ACTIVADO.\nMáximo: 20 ops | Límite pérdidas: 2.\n(Simulando operaciones...)",
		})

		// Simulador de operaciones (para probar la lógica)
		go func() {
			for botActivo {
				time.Sleep(5 * time.Second) // Espera 5 segundos entre "operaciones"
				if !botActivo { break }

				// Simulamos una pérdida cada 3 operaciones para probar el límite
				perdio := (operacionesHoy+1)%3 == 0 
				
				operacionesHoy++
				msg := fmt.Sprintf("📊 Op #%d: ", operacionesHoy)

				if perdio {
					perdidasHoy++
					msg += "❌ PERDIÓ"
				} else {
					msg += "✅ GANÓ"
				}
				msg += fmt.Sprintf("\nProgreso: %d/20 ops | %d/2 pérdidas", operacionesHoy, perdidasHoy)

				bot.SendMessage(&telego.SendMessageParams{
					ChatID: telego.ChatID{ID: chatID},
					Text:   msg,
				})

				// Verificar límites
				if perdidasHoy >= 2 || operacionesHoy >= 20 {
					botActivo = false
					bot.SendMessage(&telego.SendMessageParams{
						ChatID: telego.ChatID{ID: chatID},
						Text:   "🛑 BOT DETENIDO AUTOMÁTICAMENTE (Límite alcanzado).\nEscribe /operar para reiniciar.",
					})
				}
			}
		}()
	}, th.CommandEqual("operar"))

	// COMANDO /detener
	bh.Handle(func(bot *telego.Bot, update telego.Update) {
		chatID := update.Message.Chat.ID
		botActivo = false
		bot.SendMessage(&telego.SendMessageParams{
			ChatID: telego.ChatID{ID: chatID},
			Text:   "🛑 Bot detenido manualmente.",
		})
	}, th.CommandEqual("detener"))

	// COMANDO /estado
	bh.Handle(func(bot *telego.Bot, update telego.Update) {
		chatID := update.Message.Chat.ID
		estado := "DETENIDO 🛑"
		if botActivo {
			estado = "OPERANDO 🟢"
		}
		bot.SendMessage(&telego.SendMessageParams{
			ChatID: telego.ChatID{ID: chatID},
			Text:   fmt.Sprintf("📈 Estado: %s\nOperaciones: %d/20\nPérdidas: %d/2", estado, operacionesHoy, perdidasHoy),
		})
	}, th.CommandEqual("estado"))

	log.Println("✅ Bot iniciado y escuchando...")
	bh.Start()
	
	for {
		time.Sleep(time.Second)
	}
}
