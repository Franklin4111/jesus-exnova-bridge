# JESÚS EXNOVA AI

Análisis de mercado con ticks reales. No entra a tu cuenta de Exnova ni opera.

## Qué se puede y qué no
- Saldo y login de Exnova: no se encontró API oficial (solo librerías de terceros), así que no se incluyen.
- Datos: WebSocket público de Deriv, sin clave. Son precios de Deriv, no de Exnova; no sirven para OTC.
- Mercados: hasta 20 pares forex y metales que Deriv reporte. Confirma en Exnova que el par exista.
- Fines de semana (forex cerrado): verás SIN DATOS.

- Temporalidades: 5, 10, 30, 45 segundos y 1 minuto.

## Subir a Railway
1. Descomprime el ZIP y sube el contenido de la carpeta a un repositorio de GitHub.
2. En railway.com: New Project > Deploy from GitHub repo.
3. En el servicio: Settings > Networking > Generate Domain.
4. Abre ese enlace en tu Android. Para Telegram: en @BotFather usa /setmenubutton con el mismo enlace.

## Probar en un computador
    pip install -r requirements.txt
    uvicorn main:app --reload
Abre http://localhost:8000
