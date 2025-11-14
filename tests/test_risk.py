"""Tests for risk management system."""

import pytest
from datetime import datetime

from src.risk.manager import RiskManager, RiskCheck, RiskCheckResult
from src.data.models import OrderSide, OrderType, Position, PositionSide, TradeOrder
from config.settings import RiskSettings


class TestRiskCheck:
    """Tests for RiskCheck class."""

    def test_passed_check(self):
        check = RiskCheck(
            name="test_check",
            result=RiskCheckResult.PASSED,
            message="Check passed",
        )
        
        assert check.passed() is True
        assert check.result == RiskCheckResult.PASSED

    def test_failed_check(self):
        check = RiskCheck(
            name="test_check",
            result=RiskCheckResult.FAILED,
            message="Check failed",
        )
        
        assert check.passed() is False

    def test_to_dict(self):
        check = RiskCheck(
            name="test_check",
            result=RiskCheckResult.WARNING,
            message="Warning message",
            details={"key": "value"},
        )
        
        data = check.to_dict()
        
        assert data["name"] == "test_check"
        assert data["result"] == "WARNING"
        assert data["details"] == {"key": "value"}


class TestRiskManager:
    """Tests for RiskManager."""

    @pytest.fixture
    def risk_settings(self):
        return RiskSettings(
            max_position_size=10000,
            max_daily_loss=500,
            max_drawdown_percent=5.0,
            max_positions=10,
            max_order_size=1000,
            position_size_percent=2.0,
        )

    @pytest.fixture
    def risk_manager(self, risk_settings):
        return RiskManager(risk_settings=risk_settings)

    def test_initialization(self, risk_manager):
        assert risk_manager.is_trading_halted is False
        assert risk_manager.metrics.daily_pnl == 0.0

    def test_check_order_valid(self, risk_manager):
        order = TradeOrder(
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=100,
            order_type=OrderType.MARKET,
        )
        
        checks = risk_manager.check_order(order, portfolio_value=100000)
        
        all_passed = all(c.passed() for c in checks)
        assert all_passed is True

    def test_check_order_exceeds_size(self, risk_manager):
        order = TradeOrder(
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=2000,
            order_type=OrderType.MARKET,
        )
        
        checks = risk_manager.check_order(order, portfolio_value=100000)
        
        size_check = next(c for c in checks if c.name == "order_size")
        assert size_check.result == RiskCheckResult.FAILED

    def test_validate_order(self, risk_manager):
        valid_order = TradeOrder(
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=100,
            order_type=OrderType.MARKET,
        )
        
        assert risk_manager.validate_order(valid_order, 100000) is True

    def test_daily_loss_limit(self, risk_manager):
        risk_manager.update_daily_pnl(-600)
        
        assert risk_manager.is_trading_halted is True
        assert "Daily loss" in risk_manager._halt_reason

    def test_drawdown_limit(self, risk_manager):
        risk_manager.update_portfolio_value(100000)
        
        risk_manager.update_portfolio_value(94000)
        
        assert risk_manager.is_trading_halted is True
        assert "drawdown" in risk_manager._halt_reason.lower()

    def test_position_limit(self, risk_manager):
        positions = {
            f"SYM{i}": Position(symbol=f"SYM{i}", quantity=100)
            for i in range(10)
        }
        risk_manager.update_positions(positions)
        
        order = TradeOrder(
            symbol="NEW",
            side=OrderSide.BUY,
            quantity=100,
        )
        
        checks = risk_manager.check_order(order, 100000)
        
        pos_check = next(c for c in checks if c.name == "position_limit")
        assert pos_check.result == RiskCheckResult.FAILED

    def test_calculate_position_size(self, risk_manager):
        shares = risk_manager.calculate_position_size(
            price=100.0,
            portfolio_value=100000,
            stop_loss_percent=2.0,
        )
        
        assert shares > 0
        assert shares <= 1000

    def test_resume_trading(self, risk_manager):
        risk_manager._trading_halted = True
        risk_manager._halt_reason = "Test halt"
        
        risk_manager.resume_trading(force=True)
        
        assert risk_manager.is_trading_halted is False

    def test_reset_daily_metrics(self, risk_manager):
        risk_manager.update_daily_pnl(-200)
        
        risk_manager.reset_daily_metrics()
        
        assert risk_manager.metrics.daily_pnl == 0.0
        assert risk_manager.metrics.daily_loss == 0.0


class TestRiskMetrics:
    """Tests for risk metrics tracking."""

    @pytest.fixture
    def risk_manager(self):
        return RiskManager()

    def test_metrics_to_dict(self, risk_manager):
        risk_manager.update_daily_pnl(100)
        
        data = risk_manager.metrics.to_dict()
        
        assert "daily_pnl" in data
        assert "is_halted" in data
        assert data["daily_pnl"] == 100.0

    def test_position_tracking(self, risk_manager):
        positions = {
            "AAPL": Position(symbol="AAPL", quantity=100, current_price=150),
            "MSFT": Position(symbol="MSFT", quantity=50, current_price=300),
        }
        
        risk_manager.update_positions(positions)
        
        assert risk_manager.metrics.position_count == 2
        assert risk_manager.metrics.total_exposure > 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
