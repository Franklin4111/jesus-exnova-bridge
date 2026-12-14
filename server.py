"""Analizador de señales (solo analiza, NO opera). Arranque: python server.py"""
import json, os, socket, threading, time, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from app.analisis import analizar
from app.settings import EXPIRIES
from app.brokers.exnova import ExnovaBroker
from app.brokers.sim import SimBroker

PORT = int(os.getenv("PORT", "8000"))
HERE = os.path.dirname(os.path.abspath(__file__))
state = {"broker": None, "pending": None, "source": None}
lock = threading.Lock()

def j(handler, obj, code=200):
    b = json.dumps(obj, default=float).encode()
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers(); handler.wfile.write(b)

def do_connect(d):
    src = d.get("source", "exnova")
    with lock:
        if state["broker"]:
            try: state["broker"].disconnect()
            except Exception: pass
            state["broker"] = None
        if src == "sim":
            b = SimBroker(); ok, err = b.connect()
            if ok: state.update(broker=b, source="sim")
            return ok, err or "Modo prueba listo"
        email = d.get("email") or os.getenv("EXNOVA_EMAIL", "")
        pw = d.get("password") or os.getenv("EXNOVA_PASSWORD", "")
        if not email or not pw:
            return False, "Pon tu email y contraseña de Exnova"
        sms = d.get("sms")
        if sms and state["pending"]:
            b = state["pending"]; ok, err = b.connect(sms_code=sms.strip())
        else:
            b = ExnovaBroker(email, pw, practice=True)   # SIEMPRE cuenta demo: solo analizamos
            ok, err = b.connect()
        if ok:
            state.update(broker=b, source="exnova", pending=None)
            return True, "Conectado (cuenta DEMO)"
        if err == "2FA":
            state["pending"] = b
        return False, err or "No se pudo conectar"

def do_markets(expiry):
    b = state["broker"]
    if not b: return []
    out = []
    for sym, a in b.assets(expiry).items():
        out.append({"id": sym, "name": a["name"], "payout": round(a["payout"] * 100),
                    "open": bool(a["available"]), "cat": a.get("category", "")})
    out.sort(key=lambda x: (not x["open"], -x["payout"], x["name"]))
    return out

def do_analyze(assets, expiry, strict):
    b = state["broker"]
    if not b: return {"error": "Primero conéctate"}
    table = b.assets(expiry)
    res = []
    for a in assets[:12]:
        try:
            if a in table: b.subscribe(a)
            res.append(analizar(b, a, expiry, table.get(a, {}).get("payout", 0.85), strict))
        except Exception as e:
            res.append({"asset": a, "ok": False, "reason": f"Error: {e}"})
    rank = {"CALL": 0, "PUT": 0, "WAIT": 1}
    res.sort(key=lambda r: (rank.get(r.get("direction"), 2), -(r.get("p_win") or 0)))
    return {"results": res, "t": time.time()}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def body(self):
        try: return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except Exception: return {}
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        try:
            if u.path == "/":
                b = open(os.path.join(HERE, "index.html"), "rb").read()
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b); return
            if u.path == "/api/meta":
                return j(self, {"expiries": list(EXPIRIES), "connected": bool(state["broker"]),
                                "env_login": bool(os.getenv("EXNOVA_EMAIL"))})
            if u.path == "/api/markets":
                return j(self, {"markets": do_markets(int(q.get("expiry", ["60"])[0]))})
            if u.path == "/api/analyze":
                assets = [a for a in q.get("assets", [""])[0].split(",") if a]
                exp = int(q.get("expiry", ["60"])[0])
                if exp not in EXPIRIES: exp = 60
                return j(self, do_analyze(assets, exp, q.get("strict", ["1"])[0] == "1"))
        except Exception as e:
            traceback.print_exc(); return j(self, {"error": str(e)}, 500)
        self.send_response(404); self.end_headers()
    def do_POST(self):
        if urlparse(self.path).path == "/api/connect":
            ok, msg = do_connect(self.body())
            return j(self, {"ok": ok, "message": msg, "need_2fa": msg == "2FA"}, 200 if ok else 400)
        self.send_response(404); self.end_headers()

def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s.connect(("8.8.8.8", 80)); return s.getsockname()[0]
    except Exception: return "127.0.0.1"
    finally: s.close()

if __name__ == "__main__":
    print(f"\nAbre en tu celular:  http://{lan_ip()}:{PORT}   (mismo WiFi)\n")
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
