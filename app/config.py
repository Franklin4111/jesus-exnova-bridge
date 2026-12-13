"""Configuración por variables de entorno."""
import os
import secrets


def _bool(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "si", "sí")


APP_PASSWORD = os.getenv("APP_PASSWORD", "").strip()
GENERATED_PASSWORD = False
if not APP_PASSWORD:
    APP_PASSWORD = secrets.token_urlsafe(6)
    GENERATED_PASSWORD = True

SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(16)
TOKEN_TTL = 60 * 60 * 24 * 7

# Candado de seguridad: sin esto la app NUNCA opera en cuenta real.
ALLOW_REAL = _bool("ALLOW_REAL", "0")
MAX_REAL_STAKE = float(os.getenv("MAX_REAL_STAKE", "5"))
REAL_CONFIRM_PHRASE = "OPERAR REAL"

PO_SSID_DEMO = os.getenv("PO_SSID_DEMO", "").strip()
PO_SSID_REAL = os.getenv("PO_SSID_REAL", "").strip()

# Login automático (sin pegar SSID): correo y contraseña de PocketOption
PO_EMAIL = (os.getenv("PocketOption_EMAIL") or os.getenv("PO_EMAIL") or "").strip()
PO_PASSWORD = os.getenv("PocketOption_PASSWORD") or os.getenv("PO_PASSWORD") or ""

# Chat IA (opcional). Sin clave, el chat usa el analista local.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
CHAT_MODEL = os.getenv("CHAT_MODEL", "claude-sonnet-5-5")

# Ajustes de historial de la librería PocketOption (si tu cuenta responde distinto, cámbialos)
HIST_OFFSET = int(os.getenv("HIST_OFFSET", "45000"))
HIST_PAGES = int(os.getenv("HIST_PAGES", "2"))

DATA_DIR = os.getenv("DATA_DIR", "data")
