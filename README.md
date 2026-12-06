# JESUS EXNOVA — paquete de lectura (1.0.0-readonly)

## Estado honesto
Este ZIP contiene el proyecto completo de la Mini App y su servicio FastAPI. Está preparado para instalarse y desplegarse en Render, pero **no está certificado como conexión funcional de velas actuales**: eso solo puede comprobarse desde la cuenta y el servidor Exnova del usuario. El diagnóstico histórico consiguió login + WebSocket + 100 velas, pero la última vela estaba atrasada unas 33 horas.

## Qué incluye
- `main.py`: FastAPI, autenticación de Telegram, consulta Exnova aislada en proceso con timeout, análisis y endpoints.
- `index.html`: Mini App para Telegram.
- `requirements.txt`: dependencias fijadas; instala el fork Exnova en un commit concreto.
- `render.yaml`: configuración de Render.
- `.env.example`: nombres de variables, sin secretos.
- `tests/test_analysis.py`: pruebas locales de cálculo y rechazo de velas viejas.
- `FUENTES_Y_LIMITES.md`: procedencia y limitaciones.

## Seguridad
- El proyecto selecciona la cuenta REAL para lectura porque así se pidió.
- `tradingEnabled` es siempre `false`.
- No contiene llamadas a `buy`, `sell`, `buy_digital_spot`, `buy_blitz` ni métodos para cerrar posiciones.
- No pegues `EXNOVA_PASSWORD`, `BOT_TOKEN` ni `BRIDGE_SECRET` en chats ni en el repositorio.
- El conector Python es una librería comunitaria/no oficial. La página pública oficial de Exnova no ofrece aquí documentación pública de endpoints de desarrollador que permita reemplazarla por un SDK oficial verificado.

## Despliegue
1. Descomprime el ZIP y sube el contenido a un repositorio GitHub nuevo o a una rama de pruebas.
2. En Render crea un Web Service conectado al repositorio.
3. Render detecta `render.yaml`; confirma que existan las variables `EXNOVA_EMAIL`, `EXNOVA_PASSWORD`, `BRIDGE_SECRET`, `BOT_TOKEN` y `WEB_APP_URL`.
4. `WEB_APP_URL` debe ser `https://TU-SERVICIO.onrender.com/app`.
5. Cuando esté desplegado, comprueba `/health`.
6. Configura el botón Menú con `POST /telegram/setup`, encabezado `X-Bridge-Secret: TU_BRIDGE_SECRET`.
7. Abre el bot y entra por el botón Menú.

## Endpoints
- `GET /health` — salud del servicio y variables configuradas (no expone secretos).
- `GET /markets` — lista permitida, protegida con `X-Bridge-Secret`.
- `GET /diagnose?asset=EURUSD` — diagnóstico de login/velas, protegido con `X-Bridge-Secret`.
- `GET /candles` no se expone directamente en esta versión.
- `GET /analyze?asset=EURUSD` — análisis, protegido con `X-Bridge-Secret`.
- `GET /app` — Mini App.
- `GET /app/analyze?asset=EURUSD` — análisis con firma Telegram.
- `POST /telegram/setup` — configura el botón Menú.

## Pruebas
Ejecuta localmente:
```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```
Las pruebas locales solo validan el cálculo y la regla de frescura; no inician sesión ni prueban los servidores de Exnova.

## Importante
La lista `WATCHLIST` es una lista de símbolos permitidos, no una confirmación de que el mercado esté abierto o cotizando. Si la vela más reciente supera 120 segundos de antigüedad, el sistema responde SIN DATOS y no genera COMPRA/VENTA.
