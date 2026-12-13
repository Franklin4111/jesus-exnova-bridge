import asyncio, threading, time, os
from flask import Flask, request, jsonify, send_from_directory
from pypocketoption import PocketOption
from analysis import analyze

app = Flask(__name__, static_folder="static")
loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()
def run(coro, t=150): return asyncio.run_coroutine_threadsafe(coro, loop).result(t)

# Credenciales SOLO en memoria (o variables de entorno del hosting). Nunca se escriben a disco.
S = {"email": os.getenv("PocketOption_EMAIL"), "password": os.getenv("PocketOption_PASSWORD"),
     "clients": {}, "mode": "demo", "history": [],
     "auto": {"running": False, "wins": 0, "losses": 0, "cycle_trades": 0, "cycle_losses": 0,
              "status": "Apagado", "asset": None, "task": None}}

def err(e, code=400): return jsonify(error=str(e)), code
def client(mode=None): return S["clients"].get(mode or S["mode"])

async def _connect(mode):
    c = PocketOption(email=S["email"], password=S["password"], is_demo=(mode == "demo"), headless=True)
    await c.connect(); S["clients"][mode] = c

async def _signal(asset, tf):
    c = client()
    candles = await c.get_candles(asset, tf, 120)
    return analyze([x.close for x in candles])

@app.get("/")
def index(): return send_from_directory("static", "index.html")

@app.post("/api/login")
def login():
    d = request.json or {}
    S["email"], S["password"] = d.get("email"), d.get("password")
    S["mode"] = "demo"
    try: run(_connect("demo")); return jsonify(ok=True)
    except Exception as e: return err(e)

@app.post("/api/mode")
def mode():
    d = request.json or {}; m = d.get("mode")
    if m not in ("demo", "real"): return err("Modo inválido")
    if m == "real" and not d.get("confirm"): return err("Confirma el modo REAL")
    try:
        if m not in S["clients"]: run(_connect(m))
        S["mode"] = m; return jsonify(ok=True)
    except Exception as e: return err(e)

@app.get("/api/state")
def state():
    out = {"mode": S["mode"], "balances": {}, "connected": list(S["clients"])}
    for m, c in S["clients"].items():
        try:
            b = run(c.get_balance(), 15); out["balances"][m] = {"balance": b.balance, "currency": b.currency}
        except Exception: pass
    a = S["auto"]
    out["auto"] = {k: a[k] for k in ("running", "wins", "losses", "cycle_trades", "cycle_losses", "status", "asset")}
    out["wins"] = sum(1 for h in S["history"] if h["result"] == "win")
    out["losses"] = sum(1 for h in S["history"] if h["result"] == "lose")
    return jsonify(out)

@app.get("/api/assets")
def assets():
    c = client()
    if not c: return err("Conecta primero", 401)
    try: lst = c.get_highest_payout_assets(min_payout=60.0)
    except Exception: lst = []
    if not lst: lst = [{"symbol": a["symbol"], "payout": None} for a in c.get_assets()[:60]]
    return jsonify([{"symbol": a["symbol"], "payout": a.get("payout")} for a in lst])

@app.get("/api/signal")
def signal():
    if not client(): return err("Conecta primero", 401)
    try: return jsonify(run(_signal(request.args["asset"], int(request.args.get("tf", 60))), 60))
    except Exception as e: return err(e)

@app.get("/api/history")
def history(): return jsonify(S["history"][::-1][:200])

async def _auto(cfg):
    a = S["auto"]; c = client(); a["running"] = True; a["status"] = "Escaneando"
    try:
        while a["running"]:
            if a["cycle_losses"] >= cfg["max_losses"]:
                a["status"] = f"CERRADO: {cfg['max_losses']} pérdidas. Activa de nuevo manualmente."; break
            if a["cycle_trades"] >= cfg["cycle"]:   # ciclo de 20 ok -> sigue con otro
                a["cycle_trades"] = a["cycle_losses"] = 0
            sg = await _signal(cfg["asset"], cfg["tf"])
            if sg["signal"] == "ESPERAR" or sg["confidence"] < cfg["min_conf"]:
                a["status"] = "Escaneando…"; await asyncio.sleep(3); continue
            a["status"] = f"Operando {sg['signal']}"
            act = "call" if sg["signal"] == "COMPRAR" else "put"
            try:
                o = await c.buy(cfg["amount"], cfg["asset"], act, cfg["tf"])
                r = await c.check_win(o.order_id, timeout=cfg["tf"] + 90)
            except Exception as e:
                a["status"] = f"Error: {e}"; await asyncio.sleep(5); continue
            res = r.status.value
            a["cycle_trades"] += 1
            if res == "win": a["wins"] += 1
            elif res == "lose": a["losses"] += 1; a["cycle_losses"] += 1
            S["history"].append({"time": time.strftime("%H:%M:%S"), "asset": cfg["asset"], "side": sg["signal"],
                "amount": cfg["amount"], "tf": cfg["tf"], "result": res, "profit": r.profit,
                "mode": S["mode"], "source": "auto"})
    finally:
        a["running"] = False

@app.post("/api/auto/start")
def auto_start():
    d = request.json or {}
    if not client(): return err("Conecta primero", 401)
    if S["auto"]["running"]: return err("Ya está corriendo")
    if S["mode"] == "real" and not d.get("confirm"): return err("Confirma operar en REAL")
    cfg = {"asset": d["asset"], "amount": float(d["amount"]), "tf": int(d.get("tf", 60)),
           "max_losses": 4, "cycle": 20, "min_conf": int(d.get("min_conf", 50))}
    a = S["auto"]; a.update(cycle_trades=0, cycle_losses=0, asset=cfg["asset"])
    asyncio.run_coroutine_threadsafe(_auto(cfg), loop); return jsonify(ok=True)

@app.post("/api/auto/stop")
def auto_stop(): S["auto"]["running"] = False; S["auto"]["status"] = "Detenido por ti"; return jsonify(ok=True)

@app.post("/api/chat")
def chat():
    q = (request.json or {}).get("q", "").lower(); a = S["auto"]
    w = sum(1 for h in S["history"] if h["result"] == "win"); l = sum(1 for h in S["history"] if h["result"] == "lose")
    if any(k in q for k in ("operaci", "va ", "cómo", "como", "estado")):
        t = f"Auto: {a['status']}. Ciclo: {a['cycle_trades']}/20 operaciones, {a['cycle_losses']}/4 pérdidas. Total: {w} ganadas, {l} perdidas."
    elif "saldo" in q or "balance" in q:
        t = "Saldos: " + (", ".join(f"{m}: {run(c.get_balance(), 15).balance}" for m, c in S["clients"].items()) or "no conectado")
    elif "pérdida" in q or "perdida" in q or "cerr" in q:
        t = "El auto-bot se cierra al llegar a 4 pérdidas en el ciclo y no reabre hasta que lo actives tú."
    elif "mercado" in q and a["asset"]: t = f"Mercado automático actual: {a['asset']}."
    else: t = "Pregúntame por: estado de operaciones, saldo, pérdidas o mercado actual."
    return jsonify(a=t)

if __name__ == "__main__": app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)))
