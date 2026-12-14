# Jesús Tu Papi · bot para Exnova

Panel móvil para operar en **Exnova** con piloto automático por rondas. Entra con tu **email y contraseña**
(sin buscar SSID), elige **demo o real**, elige **en qué mercados** opera y **cuánto dura cada operación**
(5 s, 10 s, 15 s, 30 s, 1, 2, 3 o 5 min). Muestra ganadas, perdidas, rondas e historial.

## Subir a Railway
1. Sube esta carpeta a GitHub y crea el proyecto en Railway desde el repo (usa el `Procfile`).
2. En **Variables** pon: `APP_PASSWORD`, `SECRET_KEY`, `EXNOVA_EMAIL`, `EXNOVA_PASSWORD` (ver `.env.example`).
3. Abre la URL, pon tu clave y entra solo a tu cuenta **DEMO**.

## Cómo se usa
- **Panel**: anillo de la ronda (verde ganada, rojo perdida), botón del piloto, señal y gráfico en vivo.
- **Mercados**: *Automático* (escanea los mejores pagos), *Mis mercados* (solo los que marques) o *Uno solo*.
- **Ajustes**: tiempo, monto, operaciones por ronda, parar con X pérdidas, límite de pérdida y meta de ganancia.
- **Historial**: ganadas, perdidas, acierto, total, rondas y cada operación (marcadas DEMO o REAL).
- **Analista**: chat que explica la señal (no opera por ti).

Menos de 60 s usa opciones **blitz**; de 1 a 5 min usa **turbo/binarias**.

## Seguridad (déjala puesta)
- La cuenta REAL está bloqueada hasta que pongas `ALLOW_REAL=1` y escribas `OPERAR REAL` en la app. Tope: `MAX_REAL_STAKE`.
- Si pides DEMO y Exnova abre una cuenta real (o al revés), la app se desconecta sola.
- Todo el API pide tu `APP_PASSWORD`. Tus credenciales de Exnova solo viven en las variables de Railway.
- Si tu cuenta tiene verificación por SMS (2FA), la app te pide el código.

## Honestidad
Ninguna IA acierta siempre. Lo normal es 50-60 %; con pago de 90 % necesitas ganar más de 52.6 % solo para empatar.
Los mercados OTC los genera el broker. Prueba semanas en demo y usa los límites de pérdida.

## Pendiente de verificar contigo
No pude probar contra tu cuenta real de Exnova. Probado: simulador completo (`python tests/test_core.py`) y el
adaptador con una librería falsa (`python tests/test_exnova_adapter.py`). Si algo falla en vivo, revisa el log de
Railway; lo más probable de ajustar es la lectura del resultado de operaciones blitz (si no llega, la app lo marca
"estimado") y los nombres de mercados. En `exnovaapi/stable_api.py` agregué tiempos límite a los bucles de espera.
