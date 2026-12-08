JESUS EXNOVA — TWELVE DATA ONLY

Esta versión NO contiene conexión a Exnova.
No pide correo, contraseña ni token de Exnova.
No ejecuta operaciones. Solo consulta Twelve Data y muestra COMPRAR / VENDER / ESPERAR.

ARCHIVOS
- main.py
- requirements.txt
- static/index.html

RAILWAY
1. Sube el contenido de esta carpeta a tu repositorio GitHub.
2. En Railway, abre el servicio y entra a Variables.
3. Añade TWELVE_DATA_API_KEY con tu clave privada de Twelve Data.
4. En Settings > Deploy, Start Command: python -m uvicorn main:app --host 0.0.0.0 --port $PORT
   Si Railway ya detecta el comando automáticamente, puedes dejarlo.
5. Haz Deploy.

RUTAS
/         panel web
/health   estado del servicio
/api/signal?symbol=EURUSD
Mercados permitidos: EURUSD, GBPUSD, EURJPY

NOTA
La señal es informativa, no garantiza resultados. El acceso a velas de 1 minuto depende del plan y límites de tu cuenta Twelve Data.
El proyecto se ha preparado y revisado sintácticamente, pero debe probarse desplegado con tu propia clave.
