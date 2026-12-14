# Analizador (solo analiza, no opera)
1. `pip install -r requirements.txt`
2. `python server.py`  → te muestra una dirección tipo http://192.168.x.x:8000
3. Ábrela en el celular (mismo WiFi). Conecta con tu email/clave de Exnova (siempre cuenta DEMO)
   o pulsa "Probar con datos simulados".
4. Elige duración (5 s a 5 min) y uno o varios mercados → ACTUALIZAR.
   Esfera verde = CALL, roja = PUT, gris = esperar.

En Termux (Android): `pkg install python python-numpy python-pandas` y luego `pip install requests websocket-client`.
