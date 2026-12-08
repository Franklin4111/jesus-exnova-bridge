"""Servidor: inicio de sesión oficial de Deriv (OAuth) y control del bot demo."""
import asyncio
import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from websockets.asyncio.client import connect

from bot import SIMBOLOS, Bot, es_url_demo

APP_ID = os.getenv("DERIV_APP_ID", "").strip()
APP_URL = os.getenv("APP_URL", "").strip().rstrip("/")
API = "https://api.derivws.com"
PUBLICO = "wss://api.derivws.com/trading/v1/options/ws/public"
INDEX = Path(__file__).parent / "static" / "index.html"

app = FastAPI(title="JESÚS DERIV BOT")
pendientes: dict[str, tuple[str, float]] = {}  # state -> (verifier, hora)
sesiones: dict[str, dict] = {}  # cookie -> token y bot (en memoria, nunca en disco)


def redireccion():
    return f"{APP_URL}/callback"


def http_json(url, datos=None, cabeceras=None, metodo="GET"):
    pedido = urllib.request.Request(url, data=datos, method=metodo, headers={
        "User-Agent": "jesus-deriv-bot/1.0", "Accept": "application/json", **(cabeceras or {})})
    try:
        with urllib.request.urlopen(pedido, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Deriv respondió {e.code}: {e.read(300).decode(errors='replace')}")


def api(ruta, token, metodo="GET"):
    return http_json(API + ruta, metodo=metodo,
                     cabeceras={"Authorization": f"Bearer {token}", "Deriv-App-ID": APP_ID})


def cuenta_demo(token):
    cuentas = api("/trading/v1/options/accounts", token).get("data", [])
    for c in cuentas if isinstance(cuentas, list) else [cuentas]:
        if c.get("account_type") == "demo":
            return {"id": c.get("account_id") or c.get("id") or c.get("loginid"),
                    "moneda": c.get("currency", "USD"), "saldo": c.get("balance")}
    raise RuntimeError("No encontré una cuenta demo de opciones en tu Deriv")


def sesion(request):
    s = sesiones.get(request.cookies.get("sid", ""))
    return s if s and s["vence"] > time.time() else None


def llamador(ws):
    """Envía una petición y devuelve la respuesta que corresponde a ella."""
    contador = 0

    async def llamar(peticion):
        nonlocal contador
        contador += 1
        mio = contador
        await ws.send(json.dumps({**peticion, "req_id": mio}))
        while True:
            r = json.loads(await asyncio.wait_for(ws.recv(), 20))
            if r.get("req_id") == mio:
                if "error" in r:
                    raise RuntimeError(r["error"].get("message", "error de Deriv"))
                return r

    return llamar


async def ejecutar(s, bot):
    try:
        otp = await asyncio.to_thread(
            api, f"/trading/v1/options/accounts/{s['cuenta']['id']}/otp", s["token"], "POST")
        url = otp["data"]["url"]
        if not es_url_demo(url):
            raise RuntimeError("Bloqueado: la conexión no es de una cuenta demo")
        async with connect(url, open_timeout=15) as privado, connect(PUBLICO, open_timeout=15) as publico:
            async def dormir(segundos):
                # Si cierras la app, el bot se apaga solo.
                if time.time() - s["visto"] > 60:
                    bot.detener("Detenido: se cerró la app")
                await asyncio.sleep(segundos)

            await bot.correr(llamador(privado), llamador(publico), dormir)
    except Exception as e:  # ante cualquier fallo se detiene; no se reintenta una compra
        bot.detener(f"Detenido por error: {e}")


@app.get("/")
async def inicio():
    return FileResponse(INDEX)


@app.get("/health")
async def salud():
    return {"ok": True}


@app.get("/login")
async def login():
    if not APP_ID or not APP_URL.startswith(("https://", "http://localhost")):
        return JSONResponse({"error": "Faltan DERIV_APP_ID o APP_URL en Railway"}, status_code=500)
    for k, (_, t) in list(pendientes.items()):
        if time.time() - t > 600:
            del pendientes[k]
    estado, verificador = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    pendientes[estado] = (verificador, time.time())
    reto = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).decode().rstrip("=")
    r = RedirectResponse("https://auth.deriv.com/oauth2/auth?" + urlencode({
        "response_type": "code", "client_id": APP_ID, "redirect_uri": redireccion(),
        "scope": "trade", "state": estado, "code_challenge": reto, "code_challenge_method": "S256"}))
    r.set_cookie("estado", estado, max_age=600, httponly=True, samesite="lax",
                 secure=APP_URL.startswith("https://"))
    return r


@app.get("/callback")
async def callback(request: Request):
    estado = request.query_params.get("state", "")
    codigo = request.query_params.get("code", "")
    dato = pendientes.pop(estado, None)
    if not codigo or not dato or request.cookies.get("estado") != estado:
        return RedirectResponse("/?error=Inicio+de+sesion+cancelado+o+vencido")
    try:
        cuerpo = urlencode({"grant_type": "authorization_code", "client_id": APP_ID, "code": codigo,
                            "code_verifier": dato[0], "redirect_uri": redireccion()}).encode()
        t = await asyncio.to_thread(
            http_json, "https://auth.deriv.com/oauth2/token", cuerpo,
            {"Content-Type": "application/x-www-form-urlencoded"}, "POST")
        cuenta = await asyncio.to_thread(cuenta_demo, t["access_token"])
    except Exception as e:
        return RedirectResponse("/?" + urlencode({"error": str(e)[:200]}))
    sid = secrets.token_urlsafe(32)
    sesiones[sid] = {"token": t["access_token"], "cuenta": cuenta, "bot": None, "visto": time.time(),
                     "vence": time.time() + int(t.get("expires_in", 3600))}
    r = RedirectResponse("/")
    r.set_cookie("sid", sid, httponly=True, samesite="lax", secure=APP_URL.startswith("https://"))
    return r


@app.get("/api/status")
async def status(request: Request):
    s = sesion(request)
    if not s:
        return {"conectado": False}
    s["visto"] = time.time()
    return {"conectado": True, "cuenta": s["cuenta"], "mercados": SIMBOLOS,
            "bot": s["bot"].resumen() if s["bot"] else None}


@app.post("/api/start")
async def start(request: Request):
    s = sesion(request)
    if not s:
        return JSONResponse({"error": "Conecta tu cuenta"}, status_code=401)
    if s.get("tarea") and not s["tarea"].done():
        return JSONResponse({"error": "El bot aún está activo o cerrando"}, status_code=409)
    try:
        d = await request.json()
        simbolo, monto, limite = d["simbolo"], round(float(d["monto"]), 2), float(d["limite"])
        assert simbolo in SIMBOLOS and 0.35 <= monto <= 100 and monto <= limite <= 10000
    except Exception:
        return JSONResponse({"error": "Revisa monto (0.35 a 100) y límite (igual o mayor al monto)"},
                            status_code=400)
    s["visto"] = time.time()
    s["bot"] = Bot(simbolo, monto, limite, s["cuenta"]["moneda"])
    s["tarea"] = asyncio.create_task(ejecutar(s, s["bot"]))
    return {"ok": True}


@app.post("/api/stop")
async def stop(request: Request):
    s = sesion(request)
    if s and s["bot"]:
        s["bot"].detener()
    return {"ok": True}


@app.post("/api/logout")
async def logout(request: Request):
    s = sesiones.pop(request.cookies.get("sid", ""), None)
    if s and s["bot"]:
        s["bot"].detener()
    r = JSONResponse({"ok": True})
    r.delete_cookie("sid")
    return r
