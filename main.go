package main

import (
	"fmt"
	"os"
)

// ExnovaClient maneja la sesión
type ExnovaClient struct {
	Email    string
	Password string
	IsLogged bool
}

// NewExnovaClient se prepara para conectar
func NewExnovaClient() (*ExnovaClient, error) {
	email := os.Getenv("EXNOVA_EMAIL")
	pass := os.Getenv("EXNOVA_PASSWORD")

	if email == "" || pass == "" {
		return nil, fmt.Errorf("faltan las credenciales en Render")
	}

	// AQUI IREMOS EL LOGIN REAL. Por ahora simulamos que conectó bien
	// para que puedas ver el bot funcionando en Telegram.
	fmt.Println("✅ Credenciales de Exnova detectadas:", email)
	
	return &ExnovaClient{
		Email:    email,
		Password: pass,
		IsLogged: true, // Simulamos que está conectado para que el bot responda
	}, nil
}
