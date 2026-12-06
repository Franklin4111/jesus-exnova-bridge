import websocket

# Guardamos la función original
original_on_close = websocket.WebSocketApp.on_close

# Creamos la nueva función que acepta los 3 argumentos
def parche_on_close(self, ws, close_status_code, close_msg):
    # Llamamos a la original si es necesario, pero capturando errores
    try:
        original_on_close(self, ws, close_status_code, close_msg)
    except TypeError:
        # Si la original falla, no hacemos nada
        pass

# Reemplazamos la función
websocket.WebSocketApp.on_close = parche_on_close
print("✅ Parche de WebSocket aplicado correctamente")
