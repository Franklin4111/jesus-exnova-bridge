"""Cerebro de análisis: probabilidad de que el precio suba o baje.

Importante (y esto se muestra en la app): ningún modelo predice el mercado de forma fiable.
Por eso el cerebro:
  * entrena una regresión logística por activo con las velas recientes,
  * la valida *fuera de muestra* (walk-forward 70/30) y mide su significancia estadística,
  * reduce su peso (o lo anula) si la validación no supera al azar,
  * compara la probabilidad con el punto de equilibrio que exige el payout.
"""
from __future__ import annotations

import math
from typing import Dict

import numpy as np

from .indicators import WARMUP, FEATURE_NAMES, build_features

MIN_BARS = 150


class Logit:
    """Regresión logística con L2 por IRLS (Newton), solo numpy."""

    def __init__(self, l2: float = 5.0, iters: int = 15):
        self.l2, self.iters = l2, iters
        self.mu = self.sd = self.w = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> "Logit":
        self.mu = X.mean(0)
        self.sd = X.std(0) + 1e-9
        Z = np.c_[np.ones(len(X)), (X - self.mu) / self.sd]
        w = np.zeros(Z.shape[1])
        pen = np.r_[0.0, np.ones(Z.shape[1] - 1)] * self.l2
        for _ in range(self.iters):
            p = 1.0 / (1.0 + np.exp(-np.clip(Z @ w, -30, 30)))
            W = p * (1 - p) + 1e-6
            g = Z.T @ (y - p) - pen * w
            H = (Z * W[:, None]).T @ Z + np.diag(pen)
            step = np.linalg.solve(H, g)
            w = w + step
            if np.max(np.abs(step)) < 1e-6:
                break
        self.w = w
        return self

    def proba(self, X: np.ndarray) -> np.ndarray:
        Z = np.c_[np.ones(len(X)), (X - self.mu) / self.sd]
        return 1.0 / (1.0 + np.exp(-np.clip(Z @ self.w, -30, 30)))


def _tech_score(raw, F_last) -> tuple[float, list]:
    """Voto técnico clásico en [-1, 1] + explicación legible."""
    votes, reasons = [], []
    i = -1
    ed, mh, r, pb, st = raw["ema_diff"][i], raw["macd_hist"][i], raw["rsi"][i], raw["pb"][i], raw["stoch"][i]
    run = int(raw["run"][i])

    v = math.tanh(ed)
    votes.append(0.5 * v)
    if abs(ed) > 0.35:
        reasons.append(("up" if ed > 0 else "down",
                        f"EMA5 {'sobre' if ed > 0 else 'bajo'} EMA20: tendencia {'alcista' if ed > 0 else 'bajista'}"))
    v = math.tanh(mh)
    votes.append(0.3 * v)
    if abs(mh) > 0.15:
        reasons.append(("up" if mh > 0 else "down",
                        f"MACD {'positivo' if mh > 0 else 'negativo'}: impulso {'comprador' if mh > 0 else 'vendedor'}"))
    if r < 30:
        votes.append(0.6); reasons.append(("up", f"RSI {r:.0f}: sobreventa (posible rebote)"))
    elif r > 70:
        votes.append(-0.6); reasons.append(("down", f"RSI {r:.0f}: sobrecompra (posible corrección)"))
    else:
        votes.append(0.0)
    if pb < -1.0:
        votes.append(0.5); reasons.append(("up", "Precio bajo la banda de Bollinger inferior"))
    elif pb > 1.0:
        votes.append(-0.5); reasons.append(("down", "Precio sobre la banda de Bollinger superior"))
    else:
        votes.append(0.0)
    if st < 0.15:
        votes.append(0.3); reasons.append(("up", "Estocástico en zona baja"))
    elif st > 0.85:
        votes.append(-0.3); reasons.append(("down", "Estocástico en zona alta"))
    else:
        votes.append(0.0)
    if abs(run) >= 4:
        reasons.append(("up" if run > 0 else "down", f"Racha de {abs(run)} velas {'alcistas' if run > 0 else 'bajistas'}"))
        votes.append(0.15 * np.sign(run))
    return float(np.clip(sum(votes) / 1.9, -1, 1)), reasons


def _regime(raw) -> str:
    vr = float(raw["vol_ratio"][-1])
    ed = abs(float(raw["ema_diff"][-1]))
    if vr > 0.5:
        return "Volátil"
    if ed > 1.0:
        return "Tendencia"
    return "Rango"


def analyze(bars: Dict[str, np.ndarray], payout: float, horizon: int = 1, min_edge: float = 0.03) -> dict:
    """bars: dict con arrays t,o,h,l,c (velas CERRADAS). payout: fracción (0.92)."""
    c = np.asarray(bars["c"], dtype=float)
    n = len(c)
    if n < MIN_BARS:
        return {"ok": False, "reason": f"Reuniendo datos ({n}/{MIN_BARS} velas)", "n_bars": n}

    F, raw = build_features(bars["o"], bars["h"], bars["l"], c)
    idx = np.arange(WARMUP, n - horizon)
    X = F[idx]
    y = (c[idx + horizon] > c[idx]).astype(float)
    split = int(len(idx) * 0.7)
    tr_end = max(split - horizon, 10)

    m_oos = Logit().fit(X[:tr_end], y[:tr_end])
    p_te = m_oos.proba(X[split:])
    y_te = y[split:]
    n_te = len(y_te)
    oos_acc = float(np.mean((p_te > 0.5) == (y_te > 0.5))) if n_te else 0.5
    z = (oos_acc - 0.5) / math.sqrt(0.25 / max(n_te, 1))
    conf_mask = np.abs(p_te - 0.5) > 0.03
    oos_conf_n = int(conf_mask.sum())
    oos_conf_acc = float(np.mean((p_te[conf_mask] > 0.5) == (y_te[conf_mask] > 0.5))) if oos_conf_n >= 10 else None

    final = Logit().fit(X, y)
    p_raw = float(final.proba(F[-1:])[0])
    edge_w = float(np.clip((z - 0.5) / 2.0, 0.0, 1.0))
    p_model = 0.5 + (p_raw - 0.5) * edge_w

    tech, reasons = _tech_score(raw, F[-1])
    p_tech = 0.5 + 0.05 * tech
    p_up = float(np.clip(0.5 + (p_model - 0.5) + (p_tech - 0.5) * 0.6, 0.02, 0.98))

    breakeven = 1.0 / (1.0 + payout)
    side = "CALL" if p_up >= 0.5 else "PUT"
    p_win = p_up if side == "CALL" else 1.0 - p_up
    ev = p_win * payout - (1.0 - p_win)
    ok_signal = p_win >= 0.5 + min_edge and p_win > breakeven + 0.005
    direction = side if ok_signal else "WAIT"
    if p_win >= 0.60 and edge_w > 0.5:
        grade = "A"
    elif p_win >= 0.56:
        grade = "B"
    else:
        grade = "C"

    return {
        "ok": True,
        "n_bars": n,
        "p_up": round(p_up, 4),
        "p_win": round(p_win, 4),
        "side": side,
        "direction": direction,
        "ev": round(float(ev), 4),
        "breakeven": round(breakeven, 4),
        "grade": grade,
        "regime": _regime(raw),
        "oos_acc": round(oos_acc, 4),
        "oos_n": int(n_te),
        "oos_z": round(float(z), 2),
        "oos_conf_acc": None if oos_conf_acc is None else round(oos_conf_acc, 4),
        "oos_conf_n": oos_conf_n,
        "edge_w": round(edge_w, 3),
        "tech": round(tech, 3),
        "reasons": [{"dir": d, "text": t} for d, t in reasons][:6],
        "ind": {
            "rsi": round(float(raw["rsi"][-1]), 1),
            "ema_diff": round(float(raw["ema_diff"][-1]), 2),
            "macd": round(float(raw["macd_hist"][-1]), 2),
            "pb": round(float(raw["pb"][-1]), 2),
            "stoch": round(float(raw["stoch"][-1]) * 100, 1),
        },
        "last_close": float(c[-1]),
        "bar_key": int(bars["t"][-1]),
    }
