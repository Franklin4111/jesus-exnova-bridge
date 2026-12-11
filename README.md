# Escáner IQ — probabilidad de sube / baja

Escanea varios pares de IQ Option en vivo (velas de 1 min y 5 min por defecto), calcula 7 indicadores
y te muestra en el celular, para la **próxima vela**:

- % de probabilidad de que **suba** o **baje**
- Señal: SUBE (CALL), BAJA (PUT) o ESPERAR
- **Acierto histórico**: cuántas veces esta misma lógica acertó la vela siguiente en las últimas ~240 velas de ese par
- Confianza (alta / media / baja) y el detalle de cada indicador ("Ver por qué")

Usa la librería `iqoptionapi` (la que enviaste) incluida en la carpeta `iqoptionapi/`.

## Modos

- **Manual**: solo ves las señales. No se abre ninguna operación.
- **Automático**: el bot opera solo con velas de 1 minuto (expiración 1 min), una operación a la vez:
  - Monto por operación: 1 USD (lo cambias en la app).
  - Rondas de 20 operaciones. Si en una ronda llega a **4 pérdidas, se apaga solo**.
    Si termina la ronda con menos de 4 pérdidas, empieza otra ronda y sigue.
  - Mercado: "Automático" elige en cada minuto el par más rentable (probabilidad × pago del bróker),
    o puedes fijar un par.
  - Si ningún par tiene ventaja ese minuto, **no opera** y espera la siguiente vela.
  - Se apaga también si el saldo no alcanza para el monto.
- Botón **Demo / Real** arriba a la derecha. Cambiar de cuenta apaga el bot.
  **Real solo se habilita si pusiste `CLAVE_APP`** (así nadie con tu link puede operar tu dinero) y pide confirmación.

Los contadores de ganadas/perdidas se borran si Railway reinicia la app; el historial oficial siempre está en IQ Option.

## Subir a Railway (desde GitHub)

1. Sube esta carpeta completa a un repositorio de GitHub (los archivos sueltos, no el ZIP).
2. En Railway: **New Project → Deploy from GitHub repo** → elige el repo.
3. En **Variables** agrega:

| Variable | Valor | ¿Obligatoria? |
|---|---|---|
| `IQ_EMAIL` | tu correo de IQ Option | Sí |
| `IQ_PASSWORD` | tu contraseña | Sí |
| `IQ_BALANCE` | `PRACTICE` (o `REAL`) | No, por defecto PRACTICE |
| `CLAVE_APP` | una clave que tú inventas para que nadie más use tu app | Sí, para usar la cuenta Real |
| `ACTIVOS` | lista separada por comas, ej. `EURUSD-OTC,GBPUSD-OTC` | No |
| `TIMEFRAMES` | segundos por vela, ej. `60,300` | No |
| `INTERVALO_SEG` | cada cuántos segundos escanea (20) | No |
| `UMBRAL` | qué tan fuerte debe ser la señal para no decir ESPERAR (0.08) | No |
| `MODO_DEMO` | `1` para velas simuladas sin conectarse | No |

4. **Settings → Networking → Generate Domain** y abre ese link en el celular.
   Si pusiste `CLAVE_APP`, la página te la pide una vez.

Railway detecta Python solo y arranca con el `Procfile`.

## Probar en tu PC

```bash
pip install -r requirements.txt
# Windows: set IQ_EMAIL=... & set IQ_PASSWORD=...
export IQ_EMAIL="tu@correo.com" IQ_PASSWORD="tu_clave"
uvicorn app.main:app --port 8000
```
Abre http://localhost:8000. Sin correo/clave arranca en modo simulado (lo verás avisado en amarillo).

## Cómo leerlo (importante)

- La probabilidad **nunca pasa de 75 %** a propósito: en velas de 1 minuto nadie predice mejor que eso de forma constante.
- Mira primero el **acierto histórico**. Si un par está en 50–52 %, sus señales no tienen ventaja: ignóralo.
  Con el payout típico de opciones (~80–85 %) necesitas acertar **más de ~55 %** solo para no perder.
- "Confianza alta" = probabilidad ≥ 62 % **y** acierto histórico ≥ 56 % con al menos 20 señales.
- Los pares sin "-OTC" cierran el fin de semana; aparecerán como "mercado cerrado".
- Prueba en cuenta PRACTICE antes de usar dinero real.

## Archivos

```
app/analisis.py   indicadores, probabilidad y backtest
app/broker.py     conexión con IQ Option (velas, saldo, operaciones) + modo simulado
app/bot.py        bot automático con rondas y límite de pérdidas
app/main.py       servidor y escaneo en segundo plano
app/static/       pantalla para el celular
iqoptionapi/      la librería que enviaste (sin tests ni docs)
```

## Si no conecta

- Si tu cuenta tiene verificación en 2 pasos (2FA) la conexión automática falla: desactívala o avísame para agregarla.
- IQ Option puede cambiar su sistema y romper la librería (no es oficial). El error sale arriba en la página y en los logs de Railway.
