# NEXUS AI · mini app de trading con PocketOption

Radar con IA: escanea mercados, estima la probabilidad de que suba o baje, la compara con el
equilibrio del payout y la VALIDA con datos que el modelo no vio. Orbe 3D, velas 3D, chat analista,
modo manual (señales) y automático por rondas.

## Probar en 1 minuto (sin broker)
    pip install -r requirements.txt
    APP_PASSWORD=miclave uvicorn app.main:app --port 8000
Abre http://localhost:8000 → entra → pestaña **Cuenta** → **Simulador** → Conectar.

## Subir a Railway
1. Sube esta carpeta a GitHub y crea el proyecto en Railway desde el repo (usa el `Procfile`).
2. Variables: `APP_PASSWORD`, `SECRET_KEY` (ver `.env.example`).
3. Abre la URL, entra con tu clave, pestaña **Cuenta**.

## Conectar PocketOption
Pestaña Cuenta → PocketOption → Demo → pega tu SSID (`42["auth",{...}]`) → Conectar.
La app comprueba que el SSID coincida con demo/real.

## Piloto automático (pestaña Auto)
Rondas de N operaciones (por defecto 20 de $1), se detiene con X pérdidas (por defecto 4),
si la ronda sale en positivo sigue con otra tras una pausa; elige el mercado de mayor valor esperado;
límite de pérdida de sesión; botón de parada.

## Seguridad
- Cuenta REAL bloqueada salvo `ALLOW_REAL=1`, más frase "OPERAR REAL" y stake máx. `MAX_REAL_STAKE`.
- Toda la API exige la contraseña. El SSID solo vive en memoria.

## Honestidad
Ninguna IA acierta siempre. Lo normal es 50-60%; con payout 92% necesitas >52.1% solo para empatar.
La app muestra el acierto fuera de muestra y un marcador en vivo. Los mercados OTC los genera el
broker, así que el análisis técnico ahí vale aún menos. Prueba semanas en demo.

## Pendiente de verificar contigo
La conexión real a PocketOption NO pude probarla (sin acceso a tu cuenta). El resto se probó con
el simulador (`python tests/test_core.py`). Si el historial de velas falla, ajusta `HIST_OFFSET`/`HIST_PAGES`.
Si el resultado de ganada/perdida sale raro, revisa `parse_deal` en `app/brokers/pocket.py`.

Para el chat con IA en la nube define `ANTHROPIC_API_KEY`; sin ella usa el analista local.

## Reconexión automática (cuenta DEMO)
Instala Violentmonkey o Tampermonkey en Firefox/Chrome (gratis), crea un script nuevo y pega
`extras/nexus-ssid-sync.user.js` (pon tu APP_PASSWORD). Cada vez que PocketOption (demo) se conecte en tu
navegador, el script manda el SSID a tu app y la app se reconecta sola si la sesión se cae.
Requiere dejar PocketOption abierto en una pestaña. Solo demo; la cuenta real nunca se reconecta sola.

## Novedades
- **Mis mercados:** en Radar eliges qué mercados escanear (★). "Solo mis mercados" no recorre el resto.
- **¿Cuándo operar?** Semáforo LUZ VERDE / NO OPERAR. Exigencia Normal / Estricta / Ultra en la pestaña Auto.
  Pausa de 60 s tras 2 pérdidas seguidas. Más exigente = menos operaciones, no garantiza ganar.
- **Entrar con correo y clave** (pestaña Cuenta): experimental, la clave vive solo en memoria del servidor.
  Renueva el SSID demo sola (máx. 3 intentos fallidos seguidos). Puede fallar si PocketOption pide captcha.
- **Demo / Real en 3D** y orbe/velas con más efectos.
