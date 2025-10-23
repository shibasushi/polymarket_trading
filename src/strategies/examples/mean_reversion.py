"""
Mean Reversion Strategy.

Trades on the assumption that prices revert to their mean over time.
Uses Bollinger Bands and RSI for signal generation.
"""

from typing import Any, Optional

import pandas as pd
from loguru import logger

from src.data.models import Bar, OrderSide, TimeFrame
from src.strategies.base import BaseStrategy, Signal, SignalType


class MeanReversionStrategy(BaseStrategy):
    """
    Mean Reversion Strategy using Bollinger Bands and RSI.
    
    Enters long when price touches lower band and RSI is oversold.
    Exits when price returns to middle band or hits upper band.
    
    Parameters:
        bb_period: Bollinger Bands period (default: 20)
        bb_std: Bollinger Bands standard deviation (default: 2.0)
        rsi_period: RSI period (default: 14)
        rsi_oversold: RSI oversold level (default: 30)
        rsi_overbought: RSI overbought level (default: 70)
    """

    def __init__(
        self,
        symbols: list[str],
        bb_period: int = 20,
        bb_std: float = 2.0,
        rsi_period: int = 14,
        rsi_oversold: int = 30,
        rsi_overbought: int = 70,
        timeframe: TimeFrame = TimeFrame.MINUTE_15,
        **kwargs,
    ):
        super().__init__(
            name="Mean Reversion",
            symbols=symbols,
            timeframe=timeframe,
            parameters={
                "bb_period": bb_period,
                "bb_std": bb_std,
                "rsi_period": rsi_period,
                "rsi_oversold": rsi_oversold,
                "rsi_overbought": rsi_overbought,
            },
            **kwargs,
        )
        
        self.bb_period = bb_period
        self.bb_std = bb_std
        self.rsi_period = rsi_period
        self.rsi_oversold = rsi_oversold
        self.rsi_overbought = rsi_overbought

    def on_init(self) -> None:
        logger.info(
            f"Mean Reversion initialized: BB({self.bb_period}, {self.bb_std}), "
            f"RSI({self.rsi_period})"
        )

    def _calculate_bollinger_bands(
        self,
        close: pd.Series,
    ) -> tuple[pd.Series, pd.Series, pd.Series]:
        """Calculate Bollinger Bands."""
        middle = close.rolling(window=self.bb_period).mean()
        std = close.rolling(window=self.bb_period).std()
        upper = middle + (std * self.bb_std)
        lower = middle - (std * self.bb_std)
        return upper, middle, lower

    def _calculate_rsi(self, close: pd.Series) -> pd.Series:
        """Calculate RSI."""
        delta = close.diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=self.rsi_period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=self.rsi_period).mean()
        rs = gain / loss
        return 100 - (100 / (1 + rs))

    def _calculate_percent_b(
        self,
        close: float,
        upper: float,
        lower: float,
    ) -> float:
        """Calculate %B indicator (position within bands)."""
        if upper == lower:
            return 0.5
        return (close - lower) / (upper - lower)

    def generate_signals(self, symbol: str) -> list[Signal]:
        """Generate mean reversion signals."""
        signals = []
        
        data = self.get_data(symbol)
        if data is None or len(data) < max(self.bb_period, self.rsi_period) + 2:
            return signals

        close = data["close"]

        upper, middle, lower = self._calculate_bollinger_bands(close)
        rsi = self._calculate_rsi(close)

        current_price = close.iloc[-1]
        current_rsi = rsi.iloc[-1]
        current_upper = upper.iloc[-1]
        current_middle = middle.iloc[-1]
        current_lower = lower.iloc[-1]

        percent_b = self._calculate_percent_b(
            current_price, current_upper, current_lower
        )

        has_position = self.has_position(symbol)

        if not has_position:
            if current_price <= current_lower and current_rsi <= self.rsi_oversold:
                confidence = min(
                    1.0,
                    (self.rsi_oversold - current_rsi) / 30 + 0.5
                )
                
                signal = Signal(
                    signal_type=SignalType.LONG_ENTRY,
                    symbol=symbol,
                    side=OrderSide.BUY,
                    price=current_price,
                    stop_loss=current_lower * 0.98,
                    take_profit=current_middle,
                    confidence=confidence,
                    reason=(
                        f"Oversold bounce: Price at lower BB, "
                        f"RSI={current_rsi:.1f}"
                    ),
                    metadata={
                        "rsi": current_rsi,
                        "percent_b": percent_b,
                        "bb_lower": current_lower,
                        "bb_middle": current_middle,
                        "bb_upper": current_upper,
                    },
                )
                signals.append(signal)
                self.add_signal(signal)
                logger.info(
                    f"[{symbol}] Long entry signal: RSI={current_rsi:.1f}, "
                    f"%B={percent_b:.2f}"
                )

        else:
            position = self.get_position(symbol)
            
            if current_price >= current_middle:
                signal = Signal(
                    signal_type=SignalType.LONG_EXIT,
                    symbol=symbol,
                    side=OrderSide.SELL,
                    price=current_price,
                    confidence=0.8,
                    reason="Price returned to middle band",
                    metadata={
                        "rsi": current_rsi,
                        "percent_b": percent_b,
                    },
                )
                signals.append(signal)
                self.add_signal(signal)
                logger.info(f"[{symbol}] Exit at middle band")

            elif current_price >= current_upper or current_rsi >= self.rsi_overbought:
                signal = Signal(
                    signal_type=SignalType.TAKE_PROFIT,
                    symbol=symbol,
                    side=OrderSide.SELL,
                    price=current_price,
                    confidence=0.9,
                    reason=(
                        f"Take profit: Price at upper BB or overbought "
                        f"(RSI={current_rsi:.1f})"
                    ),
                    metadata={
                        "rsi": current_rsi,
                        "percent_b": percent_b,
                    },
                )
                signals.append(signal)
                self.add_signal(signal)
                logger.info(f"[{symbol}] Take profit triggered")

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
        """Get current indicator values."""
        data = self.get_data(symbol)
        if data is None or len(data) < max(self.bb_period, self.rsi_period):
            return None

        close = data["close"]
        upper, middle, lower = self._calculate_bollinger_bands(close)
        rsi = self._calculate_rsi(close)

        current_price = close.iloc[-1]
        percent_b = self._calculate_percent_b(
            current_price, upper.iloc[-1], lower.iloc[-1]
        )

        return {
            "price": current_price,
            "bb_upper": upper.iloc[-1],
            "bb_middle": middle.iloc[-1],
            "bb_lower": lower.iloc[-1],
            "rsi": rsi.iloc[-1],
            "percent_b": percent_b,
            "bandwidth": (upper.iloc[-1] - lower.iloc[-1]) / middle.iloc[-1] * 100,
        }
