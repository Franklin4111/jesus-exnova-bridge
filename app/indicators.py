"""Indicadores técnicos y construcción de features (solo numpy/pandas)."""
from __future__ import annotations

import numpy as np
import pandas as pd

WARMUP = 40

FEATURE_NAMES = [
    "ret1", "ret3", "ret5", "ret10",
    "ema_diff", "macd_hist", "rsi", "boll_pb",
    "stoch", "body", "wick_bias", "run", "vol_ratio",
]


def ema(x, n: int) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    out = np.empty_like(x)
    if len(x) == 0:
        return out
    a = 2.0 / (n + 1.0)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def rsi(c, n: int = 14) -> np.ndarray:
    c = np.asarray(c, dtype=float)
    d = np.diff(c, prepend=c[0])
    up, dn = np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)
    au, ad = np.zeros_like(c), np.zeros_like(c)
    a = 1.0 / n
    for i in range(1, len(c)):
        au[i] = a * up[i] + (1 - a) * au[i - 1]
        ad[i] = a * dn[i] + (1 - a) * ad[i - 1]
    rs = au / (ad + 1e-12)
    return 100.0 - 100.0 / (1.0 + rs)


def atr(h, l, c, n: int = 14) -> np.ndarray:
    h, l, c = (np.asarray(v, dtype=float) for v in (h, l, c))
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum.reduce([h - l, np.abs(h - pc), np.abs(l - pc)])
    out = np.empty_like(tr)
    a = 1.0 / n
    out[0] = tr[0]
    for i in range(1, len(tr)):
        out[i] = a * tr[i] + (1 - a) * out[i - 1]
    return out


def macd(c, fast=12, slow=26, sig=9):
    m = ema(c, fast) - ema(c, slow)
    s = ema(m, sig)
    return m, s, m - s


def bollinger(c, n=20, k=2.0):
    s = pd.Series(np.asarray(c, dtype=float))
    mid = s.rolling(n, min_periods=2).mean()
    sd = s.rolling(n, min_periods=2).std(ddof=0)
    return mid.bfill().values, sd.bfill().values


def stochastic(h, l, c, n=14) -> np.ndarray:
    hh = pd.Series(h).rolling(n, min_periods=1).max().values
    ll = pd.Series(l).rolling(n, min_periods=1).min().values
    return (np.asarray(c) - ll) / (hh - ll + 1e-12)


def run_length(c) -> np.ndarray:
    c = np.asarray(c, dtype=float)
    out = np.zeros(len(c))
    for i in range(1, len(c)):
        d = np.sign(c[i] - c[i - 1])
        if d == 0:
            out[i] = 0
        elif np.sign(out[i - 1]) == d:
            out[i] = out[i - 1] + d
        else:
            out[i] = d
    return out


def build_features(o, h, l, c):
    """Devuelve (F[n, k], raw) con features sin escala de precio (normalizadas por ATR)."""
    o, h, l, c = (np.asarray(v, dtype=float) for v in (o, h, l, c))
    n = len(c)
    a = atr(h, l, c, 14) + 1e-12
    a_slow = atr(h, l, c, 50) + 1e-12

    def ret(k):
        r = np.zeros(n)
        r[k:] = (c[k:] - c[:-k]) / a[k:]
        return np.clip(r, -6, 6)

    e5, e20 = ema(c, 5), ema(c, 20)
    ema_diff = np.clip((e5 - e20) / a, -6, 6)
    _, _, mh = macd(c)
    macd_hist = np.clip(mh / a, -4, 4)
    r = rsi(c, 14)
    mid, sd = bollinger(c, 20)
    pb = np.clip((c - mid) / (2 * sd + 1e-12), -2.5, 2.5)
    st = stochastic(h, l, c, 14)
    rng = (h - l) + 1e-12
    body = np.clip((c - o) / rng, -1, 1)
    upper = (h - np.maximum(o, c)) / rng
    lower = (np.minimum(o, c) - l) / rng
    wick = np.clip(lower - upper, -1, 1)
    run = np.clip(run_length(c), -6, 6) / 6.0
    vol_ratio = np.clip(a / a_slow - 1.0, -1, 2)

    F = np.column_stack([
        ret(1), ret(3), ret(5), ret(10),
        ema_diff, macd_hist, (r - 50) / 50.0, pb,
        st - 0.5, body, wick, run, vol_ratio,
    ])
    F = np.nan_to_num(F, nan=0.0, posinf=0.0, neginf=0.0)
    raw = {
        "rsi": r, "ema_diff": ema_diff, "macd_hist": macd_hist, "pb": pb,
        "stoch": st, "run": run_length(c), "atr": a, "vol_ratio": vol_ratio,
    }
    return F, raw
