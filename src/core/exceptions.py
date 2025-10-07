"""
Custom exceptions for the trading bot.

Hierarchical exception structure for precise error handling and logging.
"""

from typing import Any, Optional


class TradingBotError(Exception):
    """Base exception for all trading bot errors."""

    def __init__(
        self,
        message: str,
        code: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ):
        self.message = message
        self.code = code or self.__class__.__name__
        self.details = details or {}
        super().__init__(self.message)

    def __str__(self) -> str:
        if self.details:
            return f"[{self.code}] {self.message} | Details: {self.details}"
        return f"[{self.code}] {self.message}"


class ConfigurationError(TradingBotError):
    """Configuration or settings related errors."""

    pass


class ConnectionError(TradingBotError):
    """IB connection related errors."""

    pass


class DataError(TradingBotError):
    """Market data or historical data errors."""

    pass


class OrderError(TradingBotError):
    """Order submission or management errors."""

    pass


class ExecutionError(TradingBotError):
    """Trade execution errors."""

    pass


class RiskError(TradingBotError):
    """Risk management violations."""

    pass


class StrategyError(TradingBotError):
    """Strategy execution errors."""

    pass


class PositionError(TradingBotError):
    """Position management errors."""

    pass


class ValidationError(TradingBotError):
    """Data validation errors."""

    pass


class AuthenticationError(TradingBotError):
    """Authentication or authorization errors."""

    pass


class RateLimitError(TradingBotError):
    """API rate limit exceeded."""

    pass


class MarketClosedError(TradingBotError):
    """Market is closed for trading."""

    pass


class InsufficientFundsError(TradingBotError):
    """Insufficient funds for order."""

    pass


class SymbolNotFoundError(TradingBotError):
    """Symbol not found or invalid."""

    pass
