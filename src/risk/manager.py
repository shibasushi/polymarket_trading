"""
Risk Management System.

Provides comprehensive risk controls including position limits, loss limits,
drawdown monitoring, and pre-trade risk checks.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum, auto
from typing import Any, Optional

from loguru import logger

from config.settings import RiskSettings, settings
from src.core.events import Event, EventBus, EventType, get_event_bus
from src.data.models import OrderSide, Position, TradeOrder


class RiskCheckResult(Enum):
    """Risk check result types."""

    PASSED = auto()
    FAILED = auto()
    WARNING = auto()


@dataclass
class RiskCheck:
    """Result of a risk check."""

    name: str
    result: RiskCheckResult
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.utcnow)

    def passed(self) -> bool:
        return self.result == RiskCheckResult.PASSED

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "result": self.result.name,
            "message": self.message,
            "details": self.details,
            "timestamp": self.timestamp.isoformat(),
        }


@dataclass
class RiskMetrics:
    """Current risk metrics."""

    daily_pnl: float = 0.0
    daily_loss: float = 0.0
    total_exposure: float = 0.0
    position_count: int = 0
    max_position_value: float = 0.0
    current_drawdown: float = 0.0
    peak_value: float = 0.0
    drawdown_percent: float = 0.0
    orders_today: int = 0
    trades_today: int = 0
    is_halted: bool = False
    halt_reason: str = ""
    updated_at: datetime = field(default_factory=datetime.utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "daily_pnl": round(self.daily_pnl, 2),
            "daily_loss": round(self.daily_loss, 2),
            "total_exposure": round(self.total_exposure, 2),
            "position_count": self.position_count,
            "current_drawdown": round(self.current_drawdown, 2),
            "drawdown_percent": round(self.drawdown_percent, 2),
            "is_halted": self.is_halted,
            "halt_reason": self.halt_reason,
        }


class RiskManager:
    """
    Comprehensive risk management system.
    
    Features:
    - Pre-trade risk validation
    - Position size limits
    - Daily loss limits
    - Drawdown monitoring
    - Exposure limits
    - Trading halt controls
    """

    def __init__(
        self,
        risk_settings: Optional[RiskSettings] = None,
        event_bus: Optional[EventBus] = None,
    ):
        self._settings = risk_settings or settings.risk
        self._event_bus = event_bus or get_event_bus()
        
        self._metrics = RiskMetrics()
        self._positions: dict[str, Position] = {}
        self._daily_trades: list[dict] = []
        self._peak_portfolio_value: float = 0.0
        self._trading_halted = False
        self._halt_reason = ""

    @property
    def metrics(self) -> RiskMetrics:
        """Get current risk metrics."""
        return self._metrics

    @property
    def is_trading_halted(self) -> bool:
        """Check if trading is halted."""
        return self._trading_halted

    def update_positions(self, positions: dict[str, Position]) -> None:
        """
        Update position tracking.
        
        Args:
            positions: Current positions dictionary
        """
        self._positions = positions
        self._update_metrics()

    def update_portfolio_value(self, value: float) -> None:
        """
        Update portfolio value for drawdown tracking.
        
        Args:
            value: Current portfolio value
        """
        if value > self._peak_portfolio_value:
            self._peak_portfolio_value = value

        if self._peak_portfolio_value > 0:
            self._metrics.current_drawdown = self._peak_portfolio_value - value
            self._metrics.drawdown_percent = (
                (self._metrics.current_drawdown / self._peak_portfolio_value) * 100
            )
            self._metrics.peak_value = self._peak_portfolio_value

        if self._metrics.drawdown_percent >= self._settings.max_drawdown_percent:
            self._halt_trading(
                f"Max drawdown exceeded: {self._metrics.drawdown_percent:.1f}%"
            )

    def update_daily_pnl(self, pnl: float) -> None:
        """
        Update daily P&L tracking.
        
        Args:
            pnl: Current daily P&L
        """
        self._metrics.daily_pnl = pnl
        
        if pnl < 0:
            self._metrics.daily_loss = abs(pnl)
            
            if self._metrics.daily_loss >= self._settings.max_daily_loss:
                self._halt_trading(
                    f"Daily loss limit reached: ${self._metrics.daily_loss:.2f}"
                )

    def _update_metrics(self) -> None:
        """Update internal risk metrics."""
        total_exposure = sum(
            abs(pos.market_value)
            for pos in self._positions.values()
        )
        
        max_position = max(
            (abs(pos.market_value) for pos in self._positions.values()),
            default=0.0,
        )
        
        self._metrics.total_exposure = total_exposure
        self._metrics.position_count = len(self._positions)
        self._metrics.max_position_value = max_position
        self._metrics.updated_at = datetime.utcnow()

    def check_order(self, order: TradeOrder, portfolio_value: float) -> list[RiskCheck]:
        """
        Perform pre-trade risk checks on an order.
        
        Args:
            order: Order to check
            portfolio_value: Current portfolio value
            
        Returns:
            List of risk check results
        """
        checks = []

        checks.append(self._check_trading_halted())
        checks.append(self._check_position_limit())
        checks.append(self._check_order_size(order))
        checks.append(self._check_position_size(order, portfolio_value))
        checks.append(self._check_daily_loss())
        checks.append(self._check_drawdown())
        checks.append(self._check_existing_position(order))

        failed = [c for c in checks if c.result == RiskCheckResult.FAILED]
        if failed:
            logger.warning(
                f"Risk check failed for {order.symbol}: "
                f"{[c.message for c in failed]}"
            )

        return checks

    def validate_order(self, order: TradeOrder, portfolio_value: float) -> bool:
        """
        Validate an order passes all risk checks.
        
        Args:
            order: Order to validate
            portfolio_value: Current portfolio value
            
        Returns:
            True if all checks pass
        """
        checks = self.check_order(order, portfolio_value)
        return all(c.passed() for c in checks)

    def _check_trading_halted(self) -> RiskCheck:
        """Check if trading is halted."""
        if self._trading_halted:
            return RiskCheck(
                name="trading_halted",
                result=RiskCheckResult.FAILED,
                message=f"Trading halted: {self._halt_reason}",
            )
        return RiskCheck(
            name="trading_halted",
            result=RiskCheckResult.PASSED,
            message="Trading not halted",
        )

    def _check_position_limit(self) -> RiskCheck:
        """Check maximum position count."""
        if self._metrics.position_count >= self._settings.max_positions:
            return RiskCheck(
                name="position_limit",
                result=RiskCheckResult.FAILED,
                message=f"Max positions reached: {self._metrics.position_count}",
                details={"max": self._settings.max_positions},
            )
        return RiskCheck(
            name="position_limit",
            result=RiskCheckResult.PASSED,
            message="Position count OK",
            details={
                "current": self._metrics.position_count,
                "max": self._settings.max_positions,
            },
        )

    def _check_order_size(self, order: TradeOrder) -> RiskCheck:
        """Check order size limits."""
        if order.quantity > self._settings.max_order_size:
            return RiskCheck(
                name="order_size",
                result=RiskCheckResult.FAILED,
                message=f"Order size exceeds limit: {order.quantity}",
                details={
                    "quantity": order.quantity,
                    "max": self._settings.max_order_size,
                },
            )
        return RiskCheck(
            name="order_size",
            result=RiskCheckResult.PASSED,
            message="Order size OK",
        )

    def _check_position_size(
        self,
        order: TradeOrder,
        portfolio_value: float,
    ) -> RiskCheck:
        """Check position size relative to portfolio."""
        if portfolio_value <= 0:
            return RiskCheck(
                name="position_size",
                result=RiskCheckResult.WARNING,
                message="Cannot calculate position size: no portfolio value",
            )

        estimated_value = order.quantity * (order.limit_price or 100)
        position_percent = (estimated_value / portfolio_value) * 100

        if estimated_value > self._settings.max_position_size:
            return RiskCheck(
                name="position_size",
                result=RiskCheckResult.FAILED,
                message=f"Position size exceeds limit: ${estimated_value:.2f}",
                details={
                    "value": estimated_value,
                    "max": self._settings.max_position_size,
                },
            )

        max_percent = self._settings.position_size_percent * 5
        if position_percent > max_percent:
            return RiskCheck(
                name="position_size",
                result=RiskCheckResult.WARNING,
                message=f"Large position: {position_percent:.1f}% of portfolio",
                details={"percent": position_percent},
            )

        return RiskCheck(
            name="position_size",
            result=RiskCheckResult.PASSED,
            message="Position size OK",
        )

    def _check_daily_loss(self) -> RiskCheck:
        """Check daily loss limit."""
        remaining = self._settings.max_daily_loss - self._metrics.daily_loss
        
        if self._metrics.daily_loss >= self._settings.max_daily_loss:
            return RiskCheck(
                name="daily_loss",
                result=RiskCheckResult.FAILED,
                message=f"Daily loss limit reached: ${self._metrics.daily_loss:.2f}",
            )
        
        if remaining < self._settings.max_daily_loss * 0.2:
            return RiskCheck(
                name="daily_loss",
                result=RiskCheckResult.WARNING,
                message=f"Approaching daily loss limit: ${remaining:.2f} remaining",
            )

        return RiskCheck(
            name="daily_loss",
            result=RiskCheckResult.PASSED,
            message="Daily loss OK",
        )

    def _check_drawdown(self) -> RiskCheck:
        """Check drawdown limits."""
        if self._metrics.drawdown_percent >= self._settings.max_drawdown_percent:
            return RiskCheck(
                name="drawdown",
                result=RiskCheckResult.FAILED,
                message=f"Max drawdown exceeded: {self._metrics.drawdown_percent:.1f}%",
            )
        
        warning_threshold = self._settings.max_drawdown_percent * 0.8
        if self._metrics.drawdown_percent >= warning_threshold:
            return RiskCheck(
                name="drawdown",
                result=RiskCheckResult.WARNING,
                message=f"Approaching max drawdown: {self._metrics.drawdown_percent:.1f}%",
            )

        return RiskCheck(
            name="drawdown",
            result=RiskCheckResult.PASSED,
            message="Drawdown OK",
        )

    def _check_existing_position(self, order: TradeOrder) -> RiskCheck:
        """Check for conflicting positions."""
        position = self._positions.get(order.symbol)
        
        if not position:
            return RiskCheck(
                name="existing_position",
                result=RiskCheckResult.PASSED,
                message="No existing position",
            )

        if position.quantity > 0 and order.side == OrderSide.BUY:
            new_size = position.quantity + order.quantity
            return RiskCheck(
                name="existing_position",
                result=RiskCheckResult.WARNING,
                message=f"Adding to long position: {position.quantity} -> {new_size}",
                details={"current_qty": position.quantity, "new_qty": new_size},
            )

        if position.quantity < 0 and order.side == OrderSide.SELL:
            new_size = position.quantity - order.quantity
            return RiskCheck(
                name="existing_position",
                result=RiskCheckResult.WARNING,
                message=f"Adding to short position: {position.quantity} -> {new_size}",
                details={"current_qty": position.quantity, "new_qty": new_size},
            )

        return RiskCheck(
            name="existing_position",
            result=RiskCheckResult.PASSED,
            message="Position direction OK",
        )

    def _halt_trading(self, reason: str) -> None:
        """Halt all trading."""
        if self._trading_halted:
            return

        self._trading_halted = True
        self._halt_reason = reason
        self._metrics.is_halted = True
        self._metrics.halt_reason = reason

        logger.critical(f"TRADING HALTED: {reason}")

        import asyncio
        asyncio.create_task(self._publish_event(EventType.RISK_LIMIT_REACHED, {
            "reason": reason,
            "metrics": self._metrics.to_dict(),
        }))

    def resume_trading(self, force: bool = False) -> bool:
        """
        Resume trading after halt.
        
        Args:
            force: Force resume even if conditions haven't improved
            
        Returns:
            True if trading resumed
        """
        if not self._trading_halted:
            return True

        if not force:
            if self._metrics.daily_loss >= self._settings.max_daily_loss:
                logger.warning("Cannot resume: daily loss limit still exceeded")
                return False
            if self._metrics.drawdown_percent >= self._settings.max_drawdown_percent:
                logger.warning("Cannot resume: drawdown limit still exceeded")
                return False

        self._trading_halted = False
        self._halt_reason = ""
        self._metrics.is_halted = False
        self._metrics.halt_reason = ""

        logger.info("Trading resumed")
        return True

    def calculate_position_size(
        self,
        price: float,
        portfolio_value: float,
        stop_loss_percent: Optional[float] = None,
    ) -> int:
        """
        Calculate optimal position size based on risk parameters.
        
        Args:
            price: Entry price
            portfolio_value: Total portfolio value
            stop_loss_percent: Stop loss percentage (uses default if not provided)
            
        Returns:
            Recommended number of shares
        """
        stop_loss_pct = stop_loss_percent or self._settings.stop_loss_percent
        risk_per_trade = self._settings.position_size_percent / 100
        
        risk_amount = portfolio_value * risk_per_trade
        stop_distance = price * (stop_loss_pct / 100)
        
        if stop_distance == 0:
            return 0
        
        shares = int(risk_amount / stop_distance)

        max_by_position_limit = int(self._settings.max_position_size / price)
        max_by_order_limit = self._settings.max_order_size
        
        return min(shares, max_by_position_limit, max_by_order_limit)

    def reset_daily_metrics(self) -> None:
        """Reset daily tracking metrics (call at start of trading day)."""
        self._metrics.daily_pnl = 0.0
        self._metrics.daily_loss = 0.0
        self._metrics.orders_today = 0
        self._metrics.trades_today = 0
        self._daily_trades.clear()
        
        if self._halt_reason.startswith("Daily"):
            self._trading_halted = False
            self._halt_reason = ""
            self._metrics.is_halted = False
            self._metrics.halt_reason = ""
        
        logger.info("Daily risk metrics reset")

    async def _publish_event(self, event_type: EventType, data: dict) -> None:
        """Publish event to event bus."""
        event = Event(
            event_type=event_type,
            data=data,
            source="RiskManager",
        )
        await self._event_bus.publish(event)


_risk_manager: Optional[RiskManager] = None


def get_risk_manager() -> RiskManager:
    """Get or create the global risk manager."""
    global _risk_manager
    if _risk_manager is None:
        _risk_manager = RiskManager()
    return _risk_manager
