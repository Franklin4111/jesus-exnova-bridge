# JESÚS DERIV BOT (solo cuenta demo)

## 1. GitHub
Descomprime el ZIP, crea un repositorio y sube el contenido de la carpeta (incluida `static`).

## 2. Railway
New Project > Deploy from GitHub repo. Luego Settings > Networking > Generate Domain.

## 3. Deriv
En developers.deriv.com registra una aplicación OAuth:
- Redirect URI: `https://TU-DOMINIO.up.railway.app/callback` (exacta)
- Permiso (scope): `trade`
Copia el App ID.

## 4. Variables en Railway (pestaña Variables)
    DERIV_APP_ID=el App ID
    APP_URL=https://TU-DOMINIO.up.railway.app

Abre el enlace y toca "Conectar mi cuenta Deriv".

## Reglas
- 5 ticks por operación en índices Volatility (1s).
- Rondas de hasta 10 operaciones; corta a la 2.ª pérdida; pausa de 30 s.
- Se apaga al llegar al límite de pérdida, ante un error o si cierras la app.
- Solo acepta la conexión demo de Deriv.
- Si el servidor se reinicia, vuelve a conectar tu cuenta.
