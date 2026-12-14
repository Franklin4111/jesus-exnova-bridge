"""Configuración por variables de entorno (en Railway: pestaña Variables)."""
import os
import secrets


def _bool(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "si", "sí")


# Clave para entrar a la app (protege tu cuenta si la URL es pública)
APP_PASSWORD = os.getenv("APP_PASSWORD", "").strip()
GENERATED_PASSWORD = False
if not APP_PASSWORD:
    APP_PASSWORD = secrets.token_urlsafe(6)
    GENERATED_PASSWORD = True

SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(16)
TOKEN_TTL = 60 * 60 * 24 * 7

# Tus credenciales de Exnova (se guardan en Railway, nunca en el código)
EXNOVA_EMAIL = os.getenv("EXNOVA_EMAIL", "").strip()
EXNOVA_PASSWORD = os.getenv("EXNOVA_PASSWORD", "").strip()

# Cuenta REAL: bloqueada por defecto
ALLOW_REAL = _bool("ALLOW_REAL", "0")
MAX_REAL_STAKE = float(os.getenv("MAX_REAL_STAKE", "5"))
REAL_CONFIRM_PHRASE = "OPERAR REAL"

# Chat IA (opcional). Sin clave usa el analista local.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
CHAT_MODEL = os.getenv("CHAT_MODEL", "claude-sonnet-5-5")

DATA_DIR = os.getenv("DATA_DIR", "data")
