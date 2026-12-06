package main

import (
	"fmt"
	"log"
	"os"
)

// ExnovaClient maneja la sesión
type ExnovaClient struct {
	Email    string
	Password string
	IsLogged bool
}

// NewExnovaClient intenta hacer login real
func NewExnovaClient() (*ExnovaClient, error) {
	email := os.Getenv("EXNOVA_EMAIL")
	pass := os.Getenv("EXNOVA_PASSWORD")

	if email == "" || pass == "" {
		return nil, fmt.Errorf("faltan las credenciales EXNOVA_EMAIL o EXNOVA_PASSWORD en Render")
	}

	log.Println("🔌 Conectando a Exnova con:", email)
	
	// NOTA: Aquí irá la función real de la librería más adelante.
	// Por ahora, vamos a hacer que falle a propósito para que veas el mensaje en Telegram.
	
	return nil, fmt.Errorf("Falta implementar la función real de login de la librería")
}
