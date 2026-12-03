import os
import hmac
import time
import multiprocessing as mp
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Query

app = FastAPI(title="Jesus Trading Bot - Exnova Read-only Bridge", version="0.1.0")

BRIDGE_SECRET = os.getenv("BRIDGE_SECRET", "")
EXNOVA_EMAIL = os.getenv("EXNOVA_EMAIL", "")
EXNOVA_PASSWORD = os.getenv("EXNOVA_PASSWORD", "")
WORKER_TIMEOUT = int(os.getenv("WORKER_TIMEOUT_SECONDS", "35"))

def _worker(queue, email: str, password: str, asset: str, interval: int, count: int):
    """Runs the unofficial client in a killable child process; no order methods are called."""
    try:
        # Patch insecure TLS defaults BEFORE importing the third-party library.
        import pathlib
        import exnovaapi.api as api_module

        api_path = pathlib.Path(api_module.__file__)
        api_text = api_path.read_text(encoding="utf-8")
        old = "self.session.verify = False"
        if old in api_text:
            api_text = api_text.replace(old, "self.session.verify = True")
            api_path.write_text(api_text, encoding="utf-8")

        stable_path = pathlib.Path(__import__("exnovaapi.stable_api", fromlist=["__file__"]).__file__)
        stable_text = stable_path.read_text(encoding="utf-8")
        stable_text = stable_text.replace(
            '"check_hostname": False, "cert_reqs": ssl.CERT_NONE',
            '"check_hostname": True, "cert_reqs": ssl.CERT_REQUIRED'
        )
        stable_path.write_text(stable_text, encoding="utf-8")

        from exnovaapi.stable_api import Exnova
        import exnovaapi.constants as opcodes

        client = Exnova(email, password, active_account_type="PRACTICE")
        ok, reason = client.connect()
        if not ok:
            queue.put({"ok": False, "error": "Exnova no permitió conectar. Revisa credenciales/2FA.", "detail": str(reason)[:300]})
            return

        # Refresh available instruments and resolve only a read-only candle request.
        client.update_ACTIVES_OPCODE()
        if asset not in opcodes.ACTIVES:
            queue.put({"ok": False, "error": "Activo no encontrado en la lista devuelta por Exnova.", "asset": asset})
            return

        candles = client.get_candles(asset, interval, count, int(time.time()))
        if not isinstance(candles, list) or not candles:
            queue.put({"ok": False, "error": "Exnova no devolvió velas para ese activo.", "asset": asset})
            return

        safe_candles = []
        for candle in candles[-count:]:
            if isinstance(candle, dict):
                safe_candles.append({
                    "time": candle.get("from", candle.get("at")),
                    "open": candle.get("open"),
                    "close": candle.get("close"),
                    "high": candle.get("max", candle.get("high")),
                    "low": candle.get("min", candle.get("low")),
                    "volume": candle.get("volume")
                })
        queue.put({"ok": True, "source": "Exnova", "requestedAccountMode": "PRACTICE (verify in Exnova before testing)", "asset": asset,
                   "intervalSeconds": interval, "count": len(safe_candles), "candles": safe_candles})
        try:
            client.api.close()
        except Exception:
            pass
    except Exception as exc:
        queue.put({"ok": False, "error": "Fallo del conector Exnova.", "detail": str(exc)[:300]})

def require_secret(x_bridge_secret: Optional[str]):
    if not BRIDGE_SECRET:
        raise HTTPException(status_code=503, detail="BRIDGE_SECRET no está configurado.")
    if not x_bridge_secret or not hmac.compare_digest(x_bridge_secret, BRIDGE_SECRET):
        raise HTTPException(status_code=401, detail="No autorizado.")

@app.get("/health")
def health():
    return {
        "ok": True,
        "service": "exnova-read-only-bridge",
        "version": "0.1.0",
        "credentialsConfigured": bool(EXNOVA_EMAIL and EXNOVA_PASSWORD),
        "mode": "PRACTICE",
        "tradingEnabled": False
    }

@app.get("/candles")
def candles(
    asset: str = Query("EURUSD", min_length=3, max_length=30),
    interval: int = Query(60, ge=1, le=86400),
    count: int = Query(100, ge=1, le=500),
    x_bridge_secret: Optional[str] = Header(default=None)
):
    require_secret(x_bridge_secret)
    if not EXNOVA_EMAIL or not EXNOVA_PASSWORD:
        raise HTTPException(status_code=503, detail="Configura EXNOVA_EMAIL y EXNOVA_PASSWORD en el entorno privado.")
    asset = asset.strip().upper()
    ctx = mp.get_context("spawn")
    queue = ctx.Queue()
    proc = ctx.Process(target=_worker, args=(queue, EXNOVA_EMAIL, EXNOVA_PASSWORD, asset, interval, count), daemon=True)
    proc.start()
    proc.join(WORKER_TIMEOUT)
    if proc.is_alive():
        proc.terminate()
        proc.join(3)
        raise HTTPException(status_code=504, detail="Tiempo agotado conectando con Exnova. No se recibieron datos.")
    if queue.empty():
        raise HTTPException(status_code=502, detail="El proceso de Exnova terminó sin devolver datos.")
    result = queue.get()
    if not result.get("ok"):
        raise HTTPException(status_code=502, detail=result)
    return result
