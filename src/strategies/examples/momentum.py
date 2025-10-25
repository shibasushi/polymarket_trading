"""
Momentum Strategy.

Trend-following strategy based on price momentum and volume confirmation.
"""

from typing import Any, Optional

import pandas as pd
from loguru import logger

from src.data.models import Bar, OrderSide, TimeFrame
from src.strategies.base import BaseStrategy, Signal, SignalType


class MomentumStrategy(BaseStrategy):
    """
    Momentum Strategy with Volume Confirmation.
    
    Identifies strong trends using momentum indicators and confirms
    with volume analysis.
    
    Parameters:
        momentum_period: Momentum lookback period (default: 14)
        volume_period: Volume MA period (default: 20)
        volume_threshold: Volume spike multiplier (default: 1.5)
        atr_period: ATR period for stops (default: 14)
        atr_multiplier: ATR multiplier for stops (default: 2.0)
    """

    def __init__(
        self,
        symbols: list[str],
        momentum_period: int = 14,
        volume_period: int = 20,
        volume_threshold: float = 1.5,
        atr_period: int = 14,
        atr_multiplier: float = 2.0,
        timeframe: TimeFrame = TimeFrame.MINUTE_15,
        **kwargs,
    ):
        super().__init__(
            name="Momentum",
            symbols=symbols,
            timeframe=timeframe,
            parameters={
                "momentum_period": momentum_period,
                "volume_period": volume_period,
                "volume_threshold": volume_threshold,
                "atr_period": atr_period,
                "atr_multiplier": atr_multiplier,
            },
            **kwargs,
        )
        
        self.momentum_period = momentum_period
        self.volume_period = volume_period
        self.volume_threshold = volume_threshold
        self.atr_period = atr_period
        self.atr_multiplier = atr_multiplier
        
        self._trailing_stops: dict[str, float] = {}

    def on_init(self) -> None:
        logger.info(
            f"Momentum strategy initialized: period={self.momentum_period}, "
            f"volume_threshold={self.volume_threshold}"
        )

    def _calculate_momentum(self, close: pd.Series) -> pd.Series:
        """Calculate rate of change (momentum)."""
        return close.pct_change(periods=self.momentum_period) * 100

    def _calculate_roc(self, close: pd.Series, period: int = 10) -> pd.Series:
        """Calculate Rate of Change."""
        return ((close - close.shift(period)) / close.shift(period)) * 100

    def _calculate_atr(self, data: pd.DataFrame) -> pd.Series:
        """Calculate Average True Range."""
        high = data["high"]
        low = data["low"]
        close = data["close"]
        
        tr1 = high - low
        tr2 = abs(high - close.shift())
        tr3 = abs(low - close.shift())
        
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.rolling(window=self.atr_period).mean()

    def _calculate_volume_ratio(self, volume: pd.Series) -> pd.Series:
        """Calculate volume ratio vs moving average."""
        volume_ma = volume.rolling(window=self.volume_period).mean()
        return volume / volume_ma

    def _calculate_adx(self, data: pd.DataFrame, period: int = 14) -> pd.Series:
        """Calculate ADX (trend strength indicator)."""
        high = data["high"]
        low = data["low"]
        close = data["close"]

        plus_dm = high.diff()
        minus_dm = low.diff().abs()

        plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0)
        minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0)

        tr = pd.concat([
            high - low,
            (high - close.shift()).abs(),
            (low - close.shift()).abs(),
        ], axis=1).max(axis=1)

        atr = tr.rolling(window=period).mean()
        plus_di = 100 * (plus_dm.rolling(window=period).mean() / atr)
        minus_di = 100 * (minus_dm.rolling(window=period).mean() / atr)

        dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di)
        adx = dx.rolling(window=period).mean()

        return adx

    def generate_signals(self, symbol: str) -> list[Signal]:
        """Generate momentum signals."""
        signals = []
        
        data = self.get_data(symbol)
        if data is None or len(data) < max(
            self.momentum_period, self.volume_period, self.atr_period
        ) + 2:
            return signals

        close = data["close"]
        volume = data["volume"] if "volume" in data.columns else pd.Series([0] * len(data))

        momentum = self._calculate_momentum(close)
        roc = self._calculate_roc(close)
        atr = self._calculate_atr(data)
        volume_ratio = self._calculate_volume_ratio(volume)
        adx = self._calculate_adx(data)

        current_price = close.iloc[-1]
        current_momentum = momentum.iloc[-1]
        current_roc = roc.iloc[-1]
        current_atr = atr.iloc[-1]
        current_volume_ratio = volume_ratio.iloc[-1]
        current_adx = adx.iloc[-1] if not pd.isna(adx.iloc[-1]) else 20

        has_position = self.has_position(symbol)

        if not has_position:
            strong_momentum = current_momentum > 2 and current_roc > 1
            volume_confirmed = current_volume_ratio > self.volume_threshold
            trending = current_adx > 25

            if strong_momentum and volume_confirmed and trending:
                stop_loss = current_price - (current_atr * self.atr_multiplier)
                take_profit = current_price + (current_atr * self.atr_multiplier * 2)

                confidence = min(1.0, (current_adx / 50) * 0.5 + (current_momentum / 10) * 0.5)

                signal = Signal(
                    signal_type=SignalType.LONG_ENTRY,
                    symbol=symbol,
                    side=OrderSide.BUY,
                    price=current_price,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    confidence=confidence,
                    reason=(
                        f"Strong momentum breakout: ROC={current_roc:.1f}%, "
                        f"ADX={current_adx:.1f}, Vol={current_volume_ratio:.1f}x"
                    ),
                    metadata={
                        "momentum": current_momentum,
                        "roc": current_roc,
                        "adx": current_adx,
                        "volume_ratio": current_volume_ratio,
                        "atr": current_atr,
                    },
                )
                signals.append(signal)
                self.add_signal(signal)
                self._trailing_stops[symbol] = stop_loss
                logger.info(
                    f"[{symbol}] Momentum entry: ROC={current_roc:.1f}%, "
                    f"ADX={current_adx:.1f}"
                )

        else:
            position = self.get_position(symbol)
            
            new_stop = current_price - (current_atr * self.atr_multiplier)
            if symbol in self._trailing_stops:
                if new_stop > self._trailing_stops[symbol]:
                    self._trailing_stops[symbol] = new_stop
                    logger.debug(f"[{symbol}] Trailing stop updated: {new_stop:.2f}")

            current_stop = self._trailing_stops.get(symbol, 0)
            if current_price < current_stop:
                signal = Signal(
                    signal_type=SignalType.STOP_LOSS,
                    symbol=symbol,
                    side=OrderSide.SELL,
                    price=current_price,
                    confidence=1.0,
                    reason=f"Trailing stop hit at {current_stop:.2f}",
                    metadata={
                        "stop_price": current_stop,
                        "current_price": current_price,
                    },
                )
                signals.append(signal)
                self.add_signal(signal)
                del self._trailing_stops[symbol]
                logger.info(f"[{symbol}] Trailing stop triggered")

            elif current_momentum < -2:
                signal = Signal(
                    signal_type=SignalType.LONG_EXIT,
                    symbol=symbol,
                    side=OrderSide.SELL,
                    price=current_price,
                    confidence=0.8,
                    reason=f"Momentum reversal: {current_momentum:.1f}%",
                    metadata={
                        "momentum": current_momentum,
                        "roc": current_roc,
                    },
                )
                signals.append(signal)
                self.add_signal(signal)
                if symbol in self._trailing_stops:
                    del self._trailing_stops[symbol]
                logger.info(f"[{symbol}] Momentum reversal exit")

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
        if data is None:
            return None

        close = data["close"]
        volume = data["volume"] if "volume" in data.columns else pd.Series([0] * len(data))

        momentum = self._calculate_momentum(close)
        roc = self._calculate_roc(close)
        atr = self._calculate_atr(data)
        volume_ratio = self._calculate_volume_ratio(volume)
        adx = self._calculate_adx(data)

        return {
            "price": close.iloc[-1],
            "momentum": momentum.iloc[-1],
            "roc": roc.iloc[-1],
            "atr": atr.iloc[-1],
            "volume_ratio": volume_ratio.iloc[-1],
            "adx": adx.iloc[-1] if not pd.isna(adx.iloc[-1]) else 0,
            "trailing_stop": self._trailing_stops.get(symbol),
        }
