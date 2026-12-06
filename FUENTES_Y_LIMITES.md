# Fuentes y límites técnicos

## Exnova
- Sitio público: https://exnova.app/
- Aplicación oficial Android: https://play.google.com/store/apps/details?id=com.exnova
- La página pública consultada describe la plataforma y sus activos, pero no publica en esa página un manual técnico para desarrolladores con endpoints, autenticación, permisos y esquemas verificables.

## Conector
- Repositorio comunitario original: https://github.com/CassDs/exnovaapi
- Fork fijado en `requirements.txt`: https://github.com/Franklin4111/exnovaapi
- Commit fijado: `0a7cfb90a64d4f9f1d677a60182396e66274fa63`
- No es un SDK oficial de Exnova. Su código implementa login, WebSocket, velas y también métodos de órdenes; este proyecto solo invoca los métodos de lectura.

## Carpetas revisadas en el paquete comunitario
- `exnovaapi/`: cliente principal, constantes, sincronización de tiempo y API estable.
- `exnovaapi/http/`: autenticación, perfil, sesión, balance y registro.
- `exnovaapi/ws/chanels/`: mensajes WebSocket salientes, incluyendo solicitud de velas y también mensajes de órdenes.
- `exnovaapi/ws/received/`: receptores de velas, tiempo, balance, posiciones y órdenes.
- `exnovaapi/ws/objects/`: almacenamiento de velas, perfil, balance y reloj.
- `test_all_methods.py`: batería de pruebas comunitaria. **No ejecutar completa**: incluye pruebas de métodos que colocan operaciones. Este ZIP no la incluye ni la llama.

## Hallazgo clave
`Exnova.get_candles()` del conector comunitario contiene un bucle de espera interno sin límite de tiempo. Por eso esta aplicación ejecuta la consulta en un proceso separado y termina el proceso si excede `WORKER_TIMEOUT_SECONDS`. No se elimina la protección de velas antiguas.

## No garantizado
El ZIP no puede confirmar por sí solo credenciales, 2FA, acceso desde Colombia, disponibilidad de activos, velas frescas ni funcionamiento futuro de endpoints privados. Esas comprobaciones requieren el servicio desplegado y una cuenta autorizada.
