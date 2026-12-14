"""Análisis SIN operar: una señal por mercado, con filtro de confirmación en temporalidad mayor."""
from __future__ import annotations
from . import brain
from .settings import bar_for

# vela de confirmación (más lenta) para cada vela base
CONFIRM = {5: 15, 10: 30, 15: 60, 30: 120, 60: 300}

def analizar(broker, asset: str, expiry: int, payout: float, strict: bool = True) -> dict:
    bar, horizon = bar_for(expiry)
    bars = broker.bars(asset, bar, 400, True)
    if not bars:
        return {"asset": asset, "ok": False, "reason": "Sin datos de este mercado"}
    r = brain.analyze(bars, payout, horizon=horizon)
    r["asset"] = asset
    if not r.get("ok"):
        return r
    r["confirm"] = None
    cb = CONFIRM.get(bar)
    if cb:
        b2 = broker.bars(asset, cb, 300, True)
        if b2:
            r2 = brain.analyze(b2, payout, horizon=1)
            if r2.get("ok"):
                same = r2["side"] == r["side"]
                r["confirm"] = same
                if strict and r["direction"] != "WAIT" and not same:
                    r["direction"] = "WAIT"
                    r["reasons"].insert(0, {"dir": "down", "text": "Temporalidad mayor no confirma: mejor esperar"})
    # etiqueta clara para la esfera
    r["orb"] = {"CALL": "green", "PUT": "red"}.get(r["direction"], "gray")
    return r
