"""Ajustes que el usuario cambia desde la app (validados y acotados)."""
from __future__ import annotations

from dataclasses import dataclass, asdict, field
from typing import Optional

EXPIRIES = (5, 10, 15, 30, 60, 120, 180, 300)

# expiración (s) -> (tamaño de vela en s, velas de horizonte)
BAR_TABLE = {5: (5, 1), 10: (5, 2), 15: (5, 3), 30: (10, 3), 60: (60, 1), 120: (60, 2), 180: (60, 3), 300: (60, 5)}


def bar_for(expiry: int) -> tuple[int, int]:
    return BAR_TABLE.get(expiry, (60, max(1, round(expiry / 60))))


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


@dataclass
class Settings:
    mode: str = "manual"          # manual | auto
    stake: float = 1.0
    expiry: int = 60
    ops_per_round: int = 20
    max_losses: int = 4
    auto_continue: bool = True
    restart_delay: int = 30
    min_edge: float = 0.03        # ventaja mínima sobre 50% para dar señal
    min_payout: int = 75
    auto_pick: bool = True        # el bot elige el mejor mercado
    selected: Optional[str] = None
    include_otc: bool = True
    universe: int = 8
    cooldown: int = 3
    session_loss_limit: float = 50.0
    scan_mode: str = "mine"       # mine = solo mis mercados | all = todos
    selectivity: str = "estricta"  # normal | estricta | ultra
    watchlist: list = field(default_factory=list)

    def update(self, d: dict) -> list:
        """Aplica cambios validados. Devuelve la lista de claves que cambiaron."""
        changed = []
        for k, v in d.items():
            if not hasattr(self, k) or k in ("selected", "watchlist"):
                continue
            old = getattr(self, k)
            try:
                if k == "mode":
                    nv = v if v in ("manual", "auto") else old
                elif k == "scan_mode":
                    nv = v if v in ("mine", "all") else old
                elif k == "selectivity":
                    nv = v if v in ("normal", "estricta", "ultra") else old
                elif k == "expiry":
                    nv = int(v) if int(v) in EXPIRIES else old
                elif k == "stake":
                    nv = round(_clamp(float(v), 1.0, 1000.0), 2)
                elif k == "ops_per_round":
                    nv = int(_clamp(int(v), 1, 200))
                elif k == "max_losses":
                    nv = int(_clamp(int(v), 1, 50))
                elif k == "restart_delay":
                    nv = int(_clamp(int(v), 0, 600))
                elif k == "min_edge":
                    nv = round(_clamp(float(v), 0.0, 0.3), 3)
                elif k == "min_payout":
                    nv = int(_clamp(int(v), 0, 100))
                elif k == "universe":
                    nv = int(_clamp(int(v), 2, 20))
                elif k == "cooldown":
                    nv = int(_clamp(int(v), 0, 120))
                elif k == "session_loss_limit":
                    nv = round(_clamp(float(v), 1.0, 100000.0), 2)
                elif isinstance(old, bool):
                    nv = bool(v)
                else:
                    nv = old
            except (TypeError, ValueError):
                nv = old
            if nv != old:
                setattr(self, k, nv)
                changed.append(k)
        return changed

    def as_dict(self) -> dict:
        return asdict(self)
