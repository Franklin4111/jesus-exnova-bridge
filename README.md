# Jesús Pocket Option

## Local
    pip install -r requirements.txt
    python app.py      # abre http://localhost:5000
Requiere Google Chrome instalado (la librería lo usa para iniciar sesión).

## Guardar correo y contraseña (hosting tipo Render/Railway)
No los pongas en el código. En el panel del hosting → *Environment Variables*:
    PocketOption_EMAIL = tucorreo
    PocketOption_PASSWORD = tuclave
Start command: `gunicorn app:app --workers 1 --threads 8 --timeout 180 --bind 0.0.0.0:$PORT`
(usa 1 worker siempre: el estado del bot vive en memoria). Protege la web con contraseña o acceso privado.
