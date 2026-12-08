
import os, ssl, time, json, logging, threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import certifi, requests

APP="JESUS EXNOVA"
VERSION="4.0.0-TWELVE-DATA"
PORT=int(os.getenv("PORT","8080"))
KEY=os.getenv("TWELVE_DATA_API_KEY","").strip()
STATIC=Path(__file__).parent/"static"
logging.basicConfig(level=logging.INFO)
log=logging.getLogger(APP)
MARKETS={"EURUSD":"EUR/USD","GBPUSD":"GBP/USD","EURJPY":"EUR/JPY"}
exnova_api=None
login_error=None
connected_at=None
login_lock=threading.Lock()

def connect_exnova(email,password):
    global exnova_api,login_error,connected_at
    email=str(email or "").strip()
    if not email or not password: return False,"Escribe correo y contraseña."
    with login_lock:
        if exnova_api is not None: return True,"Sesión Exnova activa (solo lectura)."
        try:
            import exnovaapi.global_value as gv
            from exnovaapi.api import ExnovaAPI
            from exnovaapi.ws.client import WebsocketClient
            class SecureAPI(ExnovaAPI):
                def start_websocket(self):
                    gv.check_websocket_if_connect=None
                    gv.check_websocket_if_error=False
                    gv.websocket_error_reason=None
                    self.websocket_client=WebsocketClient(self)
                    self.websocket_thread=threading.Thread(
                        target=self.websocket.run_forever,
                        kwargs={"sslopt":{"cert_reqs":ssl.CERT_REQUIRED,
                        "check_hostname":True,"ca_certs":certifi.where()}},
                        daemon=True)
                    self.websocket_thread.start()
                    deadline=time.monotonic()+18
                    while time.monotonic()<deadline:
                        if gv.check_websocket_if_error: return False,str(gv.websocket_error_reason)
                        if gv.check_websocket_if_connect==1: return True,None
                        time.sleep(.1)
                    return False,"Tiempo agotado esperando WebSocket"
            client=SecureAPI("ws.trade.exnova.com",email,password)
            client.session.verify=certifi.where()
            client.session.trust_env=True
            original=client.session.request
            def timed(*args,**kwargs):
                kwargs.setdefault("timeout",(15,20))
                return original(*args,**kwargs)
            client.session.request=timed
            ok,reason=client.connect()
            if not ok:
                login_error=str(reason or "Exnova no confirmó la autenticación")[:350]
                return False,login_error
            exnova_api=client
            connected_at=int(time.time())
            login_error=None
            return True,"Cuenta Exnova conectada. Solo lectura."
        except Exception as e:
            login_error=str(e)[:350]
            log.exception("Error conectando Exnova")
            return False,login_error

def status():
    return {"ok":True,"app":APP,"version":VERSION,
            "twelveDataConfigured":bool(KEY),
            "exnovaConnected":exnova_api is not None,
            "exnovaConnectedAt":connected_at,"exnovaError":login_error,
            "tradingEnabled":False}

def candles(symbol):
    if not KEY: raise RuntimeError("Configura TWELVE_DATA_API_KEY en Railway.")
    if symbol not in MARKETS: raise ValueError("Mercado no permitido.")
    r=requests.get("https://api.twelvedata.com/time_series",
        params={"symbol":MARKETS[symbol],"interval":"1min","outputsize":100,
                "apikey":KEY,"format":"JSON","timezone":"UTC"},
        timeout=(8,18))
    r.raise_for_status()
    d=r.json()
    if d.get("status")=="error" or "values" not in d:
        raise RuntimeError(str(d.get("message") or d.get("code") or "Twelve Data sin velas")[:250])
    rows=[]
    for x in reversed(d["values"]):
        try:
            rows.append({"time":x["datetime"],"open":float(x["open"]),
                "high":float(x["high"]),"low":float(x["low"]),"close":float(x["close"])})
        except (KeyError,ValueError,TypeError): pass
    if len(rows)<35: raise RuntimeError("No hay suficientes velas para analizar.")
    return rows

def ema(values,period):
    a=2/(period+1)
    out=values[0]
    for v in values[1:]: out=v*a+out*(1-a)
    return out

def rsi(values,n=14):
    changes=[values[i]-values[i-1] for i in range(1,len(values))]
    tail=changes[-n:]
    gains=sum(max(x,0) for x in tail)/n
    losses=sum(max(-x,0) for x in tail)/n
    if losses==0: return 100.0 if gains else 50.0
    return 100-100/(1+gains/losses)

def signal(symbol):
    rows=candles(symbol)
    closed=rows[:-1]  # no analizar la vela que todavía puede estar formándose
    c=[x["close"] for x in closed]
    if len(c)<30: raise RuntimeError("Velas cerradas insuficientes.")
    fast,slow=ema(c[-60:],9),ema(c[-60:],21)
    strength=rsi(c)
    last,prev=closed[-1],closed[-2]
    score=(1 if fast>slow else -1 if fast<slow else 0)
    score+=(1 if c[-1]>c[-6] else -1 if c[-1]<c[-6] else 0)
    score+=(1 if last["close"]>last["open"] else -1 if last["close"]<last["open"] else 0)
    score+=(1 if last["close"]>prev["close"] else -1 if last["close"]<prev["close"] else 0)
    score+=(1 if strength>=55 else -1 if strength<=45 else 0)
    result="COMPRAR" if score>=3 and strength<75 else "VENDER" if score<=-3 and strength>25 else "ESPERAR"
    return {"ok":True,"market":MARKETS[symbol],"symbol":symbol,"signal":result,
            "score":score,"rsi":round(strength,1),"price":round(c[-1],5),
            "candleTimeUTC":last["time"],"source":"Twelve Data",
            "note":"Señal orientativa; no garantiza resultados. No ejecuta operaciones."}

class Handler(BaseHTTPRequestHandler):
    def send_json(self,code,obj):
        b=json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Cache-Control","no-store"); self.send_header("Content-Length",str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p=urlparse(self.path)
        if p.path in ("/","/index.html"):
            f=STATIC/"index.html"
            if not f.exists(): return self.send_json(404,{"ok":False,"error":"Falta index.html"})
            b=f.read_bytes(); self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Content-Length",str(len(b))); self.end_headers(); return self.wfile.write(b)
        if p.path=="/health": return self.send_json(200,{"ok":True,"version":VERSION,"tradingEnabled":False})
        if p.path=="/api/status": return self.send_json(200,status())
        if p.path=="/api/signal":
            s=parse_qs(p.query).get("symbol",["EURUSD"])[0].upper()
            try: return self.send_json(200,signal(s))
            except Exception as e: return self.send_json(503,{"ok":False,"error":str(e)[:300],"signal":"ESPERAR"})
        return self.send_json(404,{"ok":False,"error":"Not found"})
    def do_POST(self):
        if urlparse(self.path).path!="/api/connect": return self.send_json(404,{"ok":False})
        try:
            n=int(self.headers.get("Content-Length","0"))
            if n<=0 or n>12000: raise ValueError("Solicitud no válida.")
            d=json.loads(self.rfile.read(n).decode())
            ok,msg=connect_exnova(d.get("email"),d.get("password"))
            return self.send_json(200 if ok else 503,{"ok":ok,"connected":ok,"message":msg,"error":None if ok else msg,"tradingEnabled":False})
        except Exception as e: return self.send_json(400,{"ok":False,"error":str(e)[:250]})
    def log_message(self,fmt,*args): log.info(fmt,*args)

if __name__=="__main__":
    server=ThreadingHTTPServer(("0.0.0.0",PORT),Handler)
    log.info("%s escuchando en %s",APP,PORT)
    server.serve_forever()
