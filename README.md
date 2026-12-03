# Exnova Read-only Bridge (experimental)

Este servicio es un conector experimental separado. No modifica el servidor Node.js ni la base de datos existentes.

## Variables privadas en Render

- `EXNOVA_EMAIL`: correo de la cuenta de pruebas.
- `EXNOVA_PASSWORD`: contraseña de esa cuenta.
- `BRIDGE_SECRET`: secreto compartido para proteger `/candles`.
- `WORKER_TIMEOUT_SECONDS`: opcional; por defecto 35.

No pegues credenciales en el código ni en el chat.

## Despliegue

1. Sube estos archivos a un repositorio GitHub NUEVO, por ejemplo `jesus-exnova-bridge`.
2. En Render crea un Web Service conectado a ese repositorio.
3. Runtime Python; Build: `pip install -r requirements.txt`; Start: `uvicorn main:app --host 0.0.0.0 --port $PORT`.
4. Configura las tres variables privadas en Render.
5. Comprueba `/health`. Luego prueba `/candles?asset=EURUSD&interval=60&count=30` enviando el encabezado `X-Bridge-Secret` con el valor de `BRIDGE_SECRET`.

## Límites importantes

- Usa solo una cuenta PRACTICE/demo.
- El endpoint solo solicita velas; el código no invoca métodos de compra/venta.
- La biblioteca de terceros no es oficial. El conector intenta restaurar la validación TLS que la biblioteca desactiva por defecto; si Exnova rechaza la conexión segura, no se debe volver a desactivar TLS.
- El primer despliegue es experimental: todavía hay que comprobar que el login, la lista de activos y la respuesta de velas funcionan con la cuenta demo y los símbolos que Exnova entregue.
- No conectes este servicio a la app principal hasta que `/candles` devuelva velas reales y recientes.
