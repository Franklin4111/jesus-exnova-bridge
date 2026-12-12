"""NEXUS AI · servidor (Starlette/ASGI). Arranque: uvicorn app.main:app"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import time
from collections import defaultdict

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import chat, config
from .engine import Engine
from .settings import EXPIRIES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("nexus")

STATIC = os.path.join(os.path.dirname(__file__), "static")
engine = Engine()

# ----------------------------------------------------------------------------- auth
_fails: dict = defaultdict(list)


def make_token() -> str:
    exp = int(time.time()) + config.TOKEN_TTL
    sig = hmac.new(config.SECRET_KEY.encode(), str(exp).encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{exp}.{sig}".encode()).decode()


def check_token(tok: str | None) -> bool:
    if not tok:
        return False
    try:
        exp, sig = base64.urlsafe_b64decode(tok.encode()).decode().split(".", 1)
        good = hmac.new(config.SECRET_KEY.encode(), exp.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, good) and int(exp) > time.time()
    except Exception:
        return False


def authed(request: Request) -> bool:
    h = request.headers.get("authorization", "")
    tok = h[7:] if h.lower().startswith("bearer ") else request.query_params.get("token")
    return check_token(tok)


def need_auth(fn):
    async def wrapper(request: Request):
        if not authed(request):
            return JSONResponse({"ok": False, "error": "No autorizado"}, status_code=401)
        return await fn(request)
    return wrapper


async def body(request: Request) -> dict:
    try:
        d = await request.json()
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


# ----------------------------------------------------------------------------- rutas
async def index(request: Request):
    return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-store"})


async def health(request: Request):
    return JSONResponse({"ok": True, "t": time.time()})


async def login(request: Request):
    ip = request.client.host if request.client else "?"
    now = time.time()
    _fails[ip] = [t for t in _fails[ip] if now - t < 300]
    if len(_fails[ip]) >= 8:
        return JSONResponse({"ok": False, "error": "Demasiados intentos. Espera 5 minutos."}, status_code=429)
    d = await body(request)
    if hmac.compare_digest(str(d.get("password", "")), config.APP_PASSWORD):
        return JSONResponse({"ok": True, "token": make_token()})
    _fails[ip].append(now)
    return JSONResponse({"ok": False, "error": "Contraseña incorrecta"}, status_code=401)


async def ssid_push(request: Request):
    """Lo llama el script del navegador. Autentica con la contraseña de la app."""
    ip = request.client.host if request.client else "?"
    now = time.time()
    _fails[ip] = [t for t in _fails[ip] if now - t < 300]
    if len(_fails[ip]) >= 8:
        return JSONResponse({"ok": False, "error": "Demasiados intentos"}, status_code=429)
    d = await body(request)
    if not hmac.compare_digest(str(d.get("password", "")), config.APP_PASSWORD):
        _fails[ip].append(now)
        return JSONResponse({"ok": False, "error": "Contraseña incorrecta"}, status_code=401)
    ok, msg = engine.push_ssid(str(d.get("ssid", "")))
    return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 400)


@need_auth
async def state(request: Request):
    return JSONResponse(engine.snapshot())


@need_auth
async def stream(request: Request):
    async def gen():
        yield "retry: 2000\n\n"
        while True:
            if await request.is_disconnected():
                break
            try:
                data = json.dumps(engine.snapshot(), default=str)
                yield f"data: {data}\n\n"
            except Exception:
                log.exception("snapshot")
            await asyncio.sleep(1.0)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@need_auth
async def connect(request: Request):
    d = await body(request)
    ok, msg = await run_in_threadpool(
        engine.connect, d.get("source", "sim"), d.get("account", "demo"), d.get("ssid"), d.get("confirm"), d.get("session"), d.get("uid"))
    return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 400)


@need_auth
async def set_config(request: Request):
    d = await body(request)
    changed = engine.settings.update(d)
    if "mode" in changed and engine.settings.mode != "auto":
        engine.trader.stop("Modo manual")
    return JSONResponse({"ok": True, "changed": changed, "settings": engine.settings.as_dict()})


@need_auth
async def po_login(request: Request):
    d = await body(request)
    ok, msg = await run_in_threadpool(engine.login_connect, str(d.get("email", "")), str(d.get("password", "")),
                                      str(d.get("account", "demo")), d.get("confirm"))
    return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 400)


@need_auth
async def po_logout(request: Request):
    engine.forget_login()
    return JSONResponse({"ok": True})


@need_auth
async def assets_route(request: Request):
    return JSONResponse({"ok": True, "assets": await run_in_threadpool(engine.all_assets)})


@need_auth
async def watch(request: Request):
    d = await body(request)
    ok = engine.set_watch(str(d.get("asset", "")), bool(d.get("on")))
    return JSONResponse({"ok": ok, "watchlist": engine.settings.watchlist}, status_code=200 if ok else 400)


@need_auth
async def select(request: Request):
    d = await body(request)
    a = d.get("asset")
    if a and a in (engine.broker.assets() if engine.broker else {}):
        engine.settings.selected = a
        return JSONResponse({"ok": True})
    return JSONResponse({"ok": False, "error": "Activo no disponible"}, status_code=400)


@need_auth
async def trader_start(request: Request):
    ok, msg = engine.trader.start()
    return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 400)


@need_auth
async def trader_stop(request: Request):
    engine.trader.stop("Detenido por ti")
    return JSONResponse({"ok": True})


@need_auth
async def trade(request: Request):
    d = await body(request)
    ok, msg = await run_in_threadpool(engine.trader.manual, str(d.get("direction", "")))
    return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 400)


@need_auth
async def chat_route(request: Request):
    d = await body(request)
    msg = str(d.get("message", "")).strip()
    if not msg:
        return JSONResponse({"ok": False, "error": "Mensaje vacío"}, status_code=400)
    ctx = engine.context_text()
    r = await run_in_threadpool(chat.reply, msg, d.get("history") or [], ctx)
    return JSONResponse({"ok": True, **r})


async def meta(request: Request):
    return JSONResponse({"expiries": list(EXPIRIES), "real_phrase": config.REAL_CONFIRM_PHRASE})


routes = [
    Route("/", index),
    Route("/api/health", health),
    Route("/api/meta", meta),
    Route("/api/login", login, methods=["POST"]),
    Route("/api/ssid-push", ssid_push, methods=["POST"]),
    Route("/api/state", state),
    Route("/api/stream", stream),
    Route("/api/connect", connect, methods=["POST"]),
    Route("/api/config", set_config, methods=["POST"]),
    Route("/api/select", select, methods=["POST"]),
    Route("/api/po-login", po_login, methods=["POST"]),
    Route("/api/po-logout", po_logout, methods=["POST"]),
    Route("/api/assets", assets_route),
    Route("/api/watch", watch, methods=["POST"]),
    Route("/api/trader/start", trader_start, methods=["POST"]),
    Route("/api/trader/stop", trader_stop, methods=["POST"]),
    Route("/api/trade", trade, methods=["POST"]),
    Route("/api/chat", chat_route, methods=["POST"]),
    Mount("/static", StaticFiles(directory=STATIC), name="static"),
]

app = Starlette(routes=routes)

if config.GENERATED_PASSWORD:
    log.warning("APP_PASSWORD no está definido. Contraseña temporal de esta sesión: %s", config.APP_PASSWORD)
