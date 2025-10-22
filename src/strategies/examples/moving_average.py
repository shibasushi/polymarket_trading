"""
Moving Average Crossover Strategy.

Classic trend-following strategy using dual moving average crossovers.
"""

from typing import Any, Optional

import pandas as pd
from loguru import logger

from src.data.models import Bar, OrderSide, Quote, TimeFrame
from src.strategies.base import BaseStrategy, Signal, SignalType


class MovingAverageCrossover(BaseStrategy):
    """
    Dual Moving Average Crossover Strategy.
    
    Generates buy signals when fast MA crosses above slow MA,
    and sell signals when fast MA crosses below slow MA.
    
    Parameters:
        fast_period: Fast moving average period (default: 10)
        slow_period: Slow moving average period (default: 30)
        ma_type: Moving average type ('sma' or 'ema', default: 'ema')
    """

    def __init__(
        self,
        symbols: list[str],
        fast_period: int = 10,
        slow_period: int = 30,
        ma_type: str = "ema",
        timeframe: TimeFrame = TimeFrame.MINUTE_5,
        **kwargs,
    ):
        super().__init__(
            name="MA Crossover",
            symbols=symbols,
            timeframe=timeframe,
            parameters={
                "fast_period": fast_period,
                "slow_period": slow_period,
                "ma_type": ma_type,
            },
            **kwargs,
        )
        
        self.fast_period = fast_period
        self.slow_period = slow_period
        self.ma_type = ma_type
        
        self._last_signal: dict[str, SignalType] = {}

    def on_init(self) -> None:
        """Initialize strategy state."""
        logger.info(
            f"MA Crossover initialized: fast={self.fast_period}, "
            f"slow={self.slow_period}, type={self.ma_type}"
        )

    def _calculate_ma(self, data: pd.Series, period: int) -> pd.Series:
        """Calculate moving average."""
        if self.ma_type == "ema":
            return data.ewm(span=period, adjust=False).mean()
        return data.rolling(window=period).mean()

    def generate_signals(self, symbol: str) -> list[Signal]:
        """Generate trading signals based on MA crossover."""
        signals = []
        
        data = self.get_data(symbol)
        if data is None or len(data) < self.slow_period + 2:
            return signals

        close = data["close"]
        fast_ma = self._calculate_ma(close, self.fast_period)
        slow_ma = self._calculate_ma(close, self.slow_period)

        current_fast = fast_ma.iloc[-1]
        current_slow = slow_ma.iloc[-1]
        prev_fast = fast_ma.iloc[-2]
        prev_slow = slow_ma.iloc[-2]

        bullish_cross = prev_fast <= prev_slow and current_fast > current_slow
        bearish_cross = prev_fast >= prev_slow and current_fast < current_slow

        has_position = self.has_position(symbol)
        last_signal = self._last_signal.get(symbol)

        if bullish_cross and not has_position:
            signal = Signal(
                signal_type=SignalType.LONG_ENTRY,
                symbol=symbol,
                side=OrderSide.BUY,
                price=close.iloc[-1],
                confidence=0.8,
                reason=f"Bullish MA crossover (fast={current_fast:.2f}, slow={current_slow:.2f})",
                metadata={
                    "fast_ma": current_fast,
                    "slow_ma": current_slow,
                    "crossover": "bullish",
                },
            )
            signals.append(signal)
            self.add_signal(signal)
            self._last_signal[symbol] = SignalType.LONG_ENTRY
            logger.info(f"[{symbol}] Bullish crossover signal generated")

        elif bearish_cross and has_position:
            signal = Signal(
                signal_type=SignalType.LONG_EXIT,
                symbol=symbol,
                side=OrderSide.SELL,
                price=close.iloc[-1],
                confidence=0.8,
                reason=f"Bearish MA crossover (fast={current_fast:.2f}, slow={current_slow:.2f})",
                metadata={
                    "fast_ma": current_fast,
                    "slow_ma": current_slow,
                    "crossover": "bearish",
                },
            )
            signals.append(signal)
            self.add_signal(signal)
            self._last_signal[symbol] = SignalType.LONG_EXIT
            logger.info(f"[{symbol}] Bearish crossover signal generated")

        return signals

    def on_bar(self, bar: Bar) -> Optional[Signal]:
        """Process new bar data."""
        data = self.get_data(bar.symbol)
        if data is None:
            return None

        new_row = pd.DataFrame([{
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume,
        }], index=[bar.timestamp])

        updated_data = pd.concat([data, new_row])
        self.update_data(bar.symbol, updated_data.tail(500))

        signals = self.generate_signals(bar.symbol)
        return signals[0] if signals else None

    def get_indicator_values(self, symbol: str) -> Optional[dict[str, Any]]:
        """Get current indicator values for a symbol."""
        data = self.get_data(symbol)
        if data is None or len(data) < self.slow_period:
            return None

        close = data["close"]
        fast_ma = self._calculate_ma(close, self.fast_period)
        slow_ma = self._calculate_ma(close, self.slow_period)

        return {
            "fast_ma": fast_ma.iloc[-1],
            "slow_ma": slow_ma.iloc[-1],
            "price": close.iloc[-1],
            "spread": fast_ma.iloc[-1] - slow_ma.iloc[-1],
            "trend": "bullish" if fast_ma.iloc[-1] > slow_ma.iloc[-1] else "bearish",
        }
