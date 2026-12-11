# Jesús Option

Eliges un mercado de la lista, le das **Analizar** y te dice si la próxima vela de 1 minuto
**SUBE (COMPRAR)**, **BAJA (VENDER)** o si conviene **NO ENTRAR**.

- Lista con todos los mercados de tu cuenta (Forex, Forex OTC, cripto, índices, materias primas, ETF y acciones).
  Los que están abiertos aparecen con 🟢.
- Confirma la señal de 1 minuto con la tendencia de 5 minutos. Si van en contra, dice NO ENTRAR.
- Muestra probabilidad, confianza, acierto histórico del mercado, pago y las últimas velas.
- Saldo arriba y botones **Demo / Real**.
- **No abre operaciones.** Solo lee datos de tu cuenta.

## Subir a Railway (desde GitHub)

1. Sube esta carpeta completa a un repositorio de GitHub (los archivos sueltos, no el ZIP).
2. En Railway: **New Project → Deploy from GitHub repo**.
3. En **Variables**:

| Variable | Valor | ¿Obligatoria? |
|---|---|---|
| `IQ_EMAIL` | tu correo de IQ Option | Sí |
| `IQ_PASSWORD` | tu contraseña de IQ Option | Sí |
| `CLAVE_APP` | una clave que tú inventas | Sí, para poder usar la cuenta Real |
| `IQ_BALANCE` | `PRACTICE` o `REAL` | No (por defecto PRACTICE) |
| `UMBRAL` | qué tan fuerte debe ser la señal para no decir NO ENTRAR (0.08) | No |
| `MODO_DEMO` | `1` para ver la página con datos simulados | No |

4. **Settings → Networking → Generate Domain** y abre el link en el celular.
   Si pusiste `CLAVE_APP`, la página la pide una vez.

## Probar en tu PC

```bash
pip install -r requirements.txt
export IQ_EMAIL="tu@correo.com" IQ_PASSWORD="tu_clave"
uvicorn app.main:app --port 8000
```

Abre http://localhost:8000. Sin correo y clave arranca en modo simulado (lo verás avisado).

## Cómo leerlo

- La probabilidad **nunca pasa de 75 %** a propósito.
- Mira el **acierto histórico**. Si anda en 50–52 %, esa señal no tiene ventaja.
- Con pagos de 80–85 % necesitas acertar más de 55 % solo para no perder.
- Cuando diga **NO ENTRAR**, no entres.
- Prueba en **Demo** antes de usar dinero real.

## Archivos

```
app/analisis.py   indicadores, probabilidad, confirmación con 5 min y backtest
app/broker.py     conexión con IQ Option (solo lectura) + modo simulado
app/mercados.py   lista de mercados agrupada
app/main.py       servidor y API
app/static/       la página
iqoptionapi/      la librería que enviaste
```

## Si no conecta

- Si tu cuenta tiene verificación en 2 pasos, la conexión automática falla. Avísame para agregarla.
- IQ Option puede cambiar su sistema y romper la librería (no es oficial). El error sale arriba en la página.
