"""Tests for trading strategies."""

import pytest
import pandas as pd
from datetime import datetime, timedelta

from src.strategies.base import BaseStrategy, Signal, SignalType, StrategyState
from src.strategies.examples.moving_average import MovingAverageCrossover
from src.strategies.examples.mean_reversion import MeanReversionStrategy
from src.data.models import OrderSide, TimeFrame


def create_test_data(num_bars: int = 100, trend: str = "up") -> pd.DataFrame:
    """Create test OHLCV data."""
    dates = pd.date_range(end=datetime.now(), periods=num_bars, freq="5min")
    
    if trend == "up":
        base_prices = [100 + i * 0.5 + (i % 10) * 0.1 for i in range(num_bars)]
    elif trend == "down":
        base_prices = [150 - i * 0.5 - (i % 10) * 0.1 for i in range(num_bars)]
    else:
        base_prices = [100 + (i % 20) - 10 for i in range(num_bars)]
    
    data = []
    for i, (date, base) in enumerate(zip(dates, base_prices)):
        open_price = base
        high = base + abs(base * 0.01)
        low = base - abs(base * 0.01)
        close = base + (0.1 if trend == "up" else -0.1 if trend == "down" else 0)
        volume = 1000000 + i * 1000
        
        data.append({
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        })
    
    df = pd.DataFrame(data, index=dates)
    return df


class TestSignal:
    """Tests for Signal class."""

    def test_signal_creation(self):
        signal = Signal(
            signal_type=SignalType.LONG_ENTRY,
            symbol="AAPL",
            side=OrderSide.BUY,
            price=150.0,
            confidence=0.8,
        )
        
        assert signal.symbol == "AAPL"
        assert signal.side == OrderSide.BUY
        assert signal.price == 150.0
        assert signal.confidence == 0.8

    def test_signal_is_entry(self):
        entry_signal = Signal(signal_type=SignalType.LONG_ENTRY, symbol="AAPL")
        exit_signal = Signal(signal_type=SignalType.LONG_EXIT, symbol="AAPL")
        
        assert entry_signal.is_entry() is True
        assert entry_signal.is_exit() is False
        assert exit_signal.is_entry() is False
        assert exit_signal.is_exit() is True

    def test_signal_to_dict(self):
        signal = Signal(
            signal_type=SignalType.LONG_ENTRY,
            symbol="AAPL",
            side=OrderSide.BUY,
            confidence=0.9,
        )
        
        data = signal.to_dict()
        
        assert "signal_id" in data
        assert data["symbol"] == "AAPL"
        assert data["signal_type"] == "LONG_ENTRY"
        assert data["confidence"] == 0.9


class TestMovingAverageCrossover:
    """Tests for MA Crossover strategy."""

    def test_strategy_initialization(self):
        strategy = MovingAverageCrossover(
            symbols=["AAPL", "MSFT"],
            fast_period=10,
            slow_period=30,
        )
        
        assert strategy.name == "MA Crossover"
        assert len(strategy.symbols) == 2
        assert strategy.fast_period == 10
        assert strategy.slow_period == 30

    def test_strategy_lifecycle(self):
        strategy = MovingAverageCrossover(symbols=["AAPL"])
        
        assert strategy.state == StrategyState.CREATED
        
        strategy.initialize()
        assert strategy.state == StrategyState.INITIALIZED
        
        strategy.start()
        assert strategy.state == StrategyState.RUNNING
        assert strategy.is_running is True
        
        strategy.pause()
        assert strategy.state == StrategyState.PAUSED
        
        strategy.resume()
        assert strategy.state == StrategyState.RUNNING
        
        strategy.stop()
        assert strategy.state == StrategyState.STOPPED

    def test_generate_signals_insufficient_data(self):
        strategy = MovingAverageCrossover(
            symbols=["AAPL"],
            fast_period=10,
            slow_period=30,
        )
        strategy.initialize()
        
        short_data = create_test_data(num_bars=20)
        strategy.update_data("AAPL", short_data)
        
        signals = strategy.generate_signals("AAPL")
        assert len(signals) == 0

    def test_generate_signals_uptrend(self):
        strategy = MovingAverageCrossover(
            symbols=["AAPL"],
            fast_period=5,
            slow_period=15,
        )
        strategy.initialize()
        strategy.start()
        
        uptrend_data = create_test_data(num_bars=50, trend="up")
        strategy.update_data("AAPL", uptrend_data)
        
        signals = strategy.generate_signals("AAPL")

    def test_get_indicator_values(self):
        strategy = MovingAverageCrossover(
            symbols=["AAPL"],
            fast_period=10,
            slow_period=30,
        )
        
        data = create_test_data(num_bars=50)
        strategy.update_data("AAPL", data)
        
        indicators = strategy.get_indicator_values("AAPL")
        
        assert indicators is not None
        assert "fast_ma" in indicators
        assert "slow_ma" in indicators
        assert "price" in indicators
        assert "trend" in indicators


class TestMeanReversionStrategy:
    """Tests for Mean Reversion strategy."""

    def test_strategy_initialization(self):
        strategy = MeanReversionStrategy(
            symbols=["SPY"],
            bb_period=20,
            bb_std=2.0,
            rsi_period=14,
        )
        
        assert strategy.name == "Mean Reversion"
        assert strategy.bb_period == 20
        assert strategy.bb_std == 2.0
        assert strategy.rsi_period == 14

    def test_generate_signals_sideways(self):
        strategy = MeanReversionStrategy(
            symbols=["SPY"],
            bb_period=15,
            rsi_period=10,
        )
        strategy.initialize()
        strategy.start()
        
        sideways_data = create_test_data(num_bars=50, trend="sideways")
        strategy.update_data("SPY", sideways_data)
        
        signals = strategy.generate_signals("SPY")

    def test_get_indicator_values(self):
        strategy = MeanReversionStrategy(
            symbols=["SPY"],
            bb_period=15,
            rsi_period=10,
        )
        
        data = create_test_data(num_bars=50)
        strategy.update_data("SPY", data)
        
        indicators = strategy.get_indicator_values("SPY")
        
        assert indicators is not None
        assert "bb_upper" in indicators
        assert "bb_middle" in indicators
        assert "bb_lower" in indicators
        assert "rsi" in indicators
        assert "percent_b" in indicators


class TestStrategyMetrics:
    """Tests for strategy metrics tracking."""

    def test_metrics_initialization(self):
        strategy = MovingAverageCrossover(symbols=["AAPL"])
        
        metrics = strategy.metrics
        
        assert metrics.total_trades == 0
        assert metrics.winning_trades == 0
        assert metrics.total_pnl == 0.0

    def test_position_tracking(self):
        strategy = MovingAverageCrossover(symbols=["AAPL"])
        
        assert strategy.has_position("AAPL") is False
        assert strategy.get_position("AAPL") is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
