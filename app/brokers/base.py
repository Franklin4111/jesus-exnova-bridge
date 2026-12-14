"""Interfaz común de broker + utilidades de velas."""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple

import numpy as np


def ticks_to_bars(ticks: List[Tuple[float, float]], bar: int, closed_only: bool = True,
                  now: Optional[float] = None) -> Optional[Dict[str, np.ndarray]]:
    """Agrupa ticks (ts, precio) en velas de `bar` segundos."""
    if len(ticks) < 2:
        return None
    arr = np.asarray(ticks, dtype=float)
    ts, px = arr[:, 0], arr[:, 1]
    b = np.floor(ts / bar).astype(np.int64)
    starts = np.r_[0, np.flatnonzero(np.diff(b)) + 1]
    ends = np.r_[starts[1:] - 1, len(px) - 1]
    out = {
        "t": b[starts] * bar,
        "o": px[starts],
        "h": np.maximum.reduceat(px, starts),
        "l": np.minimum.reduceat(px, starts),
        "c": px[ends],
    }
    if closed_only and len(out["t"]) > 1:
        out = {k: v[:-1] for k, v in out.items()}
    return out


def candles_to_bars(candles: List[dict], bar: int, closed_only: bool, now: Optional[float]) -> Optional[Dict[str, np.ndarray]]:
    if not candles:
        return None
    rows = sorted(({"t": float(c["time"]), "o": float(c["open"]), "h": float(c["high"]),
                    "l": float(c["low"]), "c": float(c["close"])} for c in candles
                   if all(k in c for k in ("time", "open", "high", "low", "close"))),
                  key=lambda r: r["t"])
    if not rows:
        return None
    if closed_only and now is not None and rows[-1]["t"] + bar > now:
        rows = rows[:-1]
    if not rows:
        return None
    return {k: np.asarray([r[k] for r in rows], dtype=float) for k in ("t", "o", "h", "l", "c")}


class Broker:
    kind = "base"
    is_demo = True

    # --- conexión
    def connect(self) -> Tuple[bool, Optional[str]]:
        raise NotImplementedError

    def disconnect(self) -> None:
        pass

    def connected(self) -> bool:
        return False

    # --- cuenta / mercado
    def balance(self) -> Optional[float]:
        return None

    def server_time(self) -> float:
        import time
        return time.time()

    currency = "$"

    def assets(self, expiry: Optional[int] = None) -> Dict[str, dict]:
        """{symbol: {name, payout (fracción), available, category}} para esa expiración (s)."""
        return {}

    def refresh_balance(self) -> None:
        pass

    def subscribe(self, asset: str) -> None:
        pass

    def price(self, asset: str) -> Optional[float]:
        return None

    def ticks(self, asset: str, limit: int = 200) -> List[Tuple[float, float]]:
        return []

    def bars(self, asset: str, bar: int, count: int = 400, closed_only: bool = True) -> Optional[Dict[str, np.ndarray]]:
        return None

    # --- operar
    def buy(self, amount: float, asset: str, direction: str, expiry: int,
            on_result: Callable[[dict], None]) -> Optional[dict]:
        """Abre una operación. Devuelve {'id', 'open_price'} o None.
        `on_result` se llama luego con {'win': bool|None, 'tie': bool, 'profit': float}."""
        raise NotImplementedError
