"""pypocketoption types and models module."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional

class OrderDirection(Enum):
    CALL = "call"
    PUT = "put"

class OrderStatus(Enum):
    ACTIVE = "active"
    WIN = "win"
    LOSE = "lose"
    DRAW = "draw"

@dataclass
class Balance:
    balance: float
    currency: str
    is_demo: bool
    last_updated: datetime

@dataclass
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    asset: str
    timeframe: int  # in seconds

@dataclass
class OrderResult:
    order_id: str
    asset: str
    amount: float
    direction: OrderDirection
    duration: int
    status: OrderStatus
    placed_at: datetime
    expires_at: datetime
    profit: Optional[float] = None
    payout: Optional[float] = None
    error_message: Optional[str] = None
