from __future__ import annotations
from datetime import datetime
from typing import Optional, Tuple
from pypocketoption.types import Candle

class CandleAggregator:
    """Aggregates a stream of price ticks into OHLC candles for a specific timeframe."""

    def __init__(self, asset: str, period_seconds: int = 60) -> None:
        self.asset = asset
        self.period_seconds = period_seconds
        self.current_candle: Optional[Candle] = None

    def reset(self) -> None:
        """Reset the current aggregator candle state."""
        self.current_candle = None

    def add_tick(self, price: float, timestamp: float) -> Tuple[Candle, bool]:
        """Add a price tick and return the (candle, is_closed) state.

        Args:
            price: Current quote price.
            timestamp: Quote timestamp in seconds.

        Returns:
            Tuple[Candle, bool]: The current/closed candle and whether it closed.
        """
        candle_time = int(timestamp // self.period_seconds) * self.period_seconds
        dt = datetime.fromtimestamp(candle_time)

        if self.current_candle is None:
            self.current_candle = Candle(
                timestamp=dt,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=0.0,
                asset=self.asset,
                timeframe=self.period_seconds
            )
            return self.current_candle, False

        curr_time = int(self.current_candle.timestamp.timestamp())

        if candle_time > curr_time:
            # Current candle is closed, start a new one
            closed_candle = self.current_candle
            self.current_candle = Candle(
                timestamp=dt,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=0.0,
                asset=self.asset,
                timeframe=self.period_seconds
            )
            return closed_candle, True
        else:
            # Update values of the current active candle
            self.current_candle.high = max(self.current_candle.high, price)
            self.current_candle.low = min(self.current_candle.low, price)
            self.current_candle.close = price
            return self.current_candle, False
