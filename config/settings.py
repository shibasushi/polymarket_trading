"""
Application Settings - Centralized configuration management using Pydantic.

This module provides type-safe configuration with validation and environment variable support.
"""

from enum import Enum
from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class TradingMode(str, Enum):
    PAPER = "paper"
    LIVE = "live"


class LogLevel(str, Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class IBSettings(BaseSettings):
    """Interactive Brokers connection settings."""

    model_config = SettingsConfigDict(env_prefix="IB_")

    host: str = Field(default="127.0.0.1", description="IB Gateway/TWS host")
    port: int = Field(default=7497, description="IB Gateway/TWS port")
    client_id: int = Field(default=1, description="Unique client ID for this connection")
    account: Optional[str] = Field(default=None, description="IB account number")
    paper_port: int = Field(default=7497, description="Paper trading port")
    live_port: int = Field(default=7496, description="Live trading port")
    timeout: int = Field(default=30, description="Connection timeout in seconds")
    readonly: bool = Field(default=False, description="Read-only mode (no order submission)")


class RiskSettings(BaseSettings):
    """Risk management configuration."""

    model_config = SettingsConfigDict(env_prefix="")

    max_position_size: float = Field(
        default=10000.0, description="Maximum position size in USD"
    )
    max_daily_loss: float = Field(
        default=500.0, description="Maximum daily loss before trading halt"
    )
    max_drawdown_percent: float = Field(
        default=5.0, description="Maximum drawdown percentage"
    )
    max_positions: int = Field(default=10, description="Maximum number of open positions")
    max_order_size: int = Field(default=1000, description="Maximum shares per order")
    position_size_percent: float = Field(
        default=2.0, description="Position size as percentage of portfolio"
    )
    stop_loss_percent: float = Field(default=2.0, description="Default stop loss percentage")
    take_profit_percent: float = Field(default=4.0, description="Default take profit percentage")
    max_correlation: float = Field(
        default=0.7, description="Maximum correlation between positions"
    )
    max_sector_exposure: float = Field(
        default=30.0, description="Maximum sector exposure percentage"
    )


class NotificationSettings(BaseSettings):
    """Notification service configuration."""

    model_config = SettingsConfigDict(env_prefix="")

    telegram_bot_token: Optional[str] = Field(default=None)
    telegram_chat_id: Optional[str] = Field(default=None)
    slack_webhook_url: Optional[str] = Field(default=None)
    email_enabled: bool = Field(default=False)
    email_smtp_host: Optional[str] = Field(default=None)
    email_smtp_port: int = Field(default=587)
    email_username: Optional[str] = Field(default=None)
    email_password: Optional[str] = Field(default=None)
    email_recipient: Optional[str] = Field(default=None)


class DatabaseSettings(BaseSettings):
    """Database configuration."""

    model_config = SettingsConfigDict(env_prefix="")

    database_url: str = Field(default="sqlite:///./data/trading.db")
    echo_sql: bool = Field(default=False, description="Echo SQL queries for debugging")


class DashboardSettings(BaseSettings):
    """Web dashboard configuration."""

    model_config = SettingsConfigDict(env_prefix="DASHBOARD_")

    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8000)
    enabled: bool = Field(default=True)
    api_key: Optional[str] = Field(default=None, description="API key for dashboard access")


class AppSettings(BaseSettings):
    """Main application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    trading_mode: TradingMode = Field(default=TradingMode.PAPER)
    log_level: LogLevel = Field(default=LogLevel.INFO)
    log_file: Path = Field(default=Path("./logs/trading.log"))
    data_dir: Path = Field(default=Path("./data"))

    ib: IBSettings = Field(default_factory=IBSettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    dashboard: DashboardSettings = Field(default_factory=DashboardSettings)

    @field_validator("log_file", mode="before")
    @classmethod
    def create_log_dir(cls, v):
        path = Path(v)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @field_validator("data_dir", mode="before")
    @classmethod
    def create_data_dir(cls, v):
        path = Path(v)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def get_ib_port(self) -> int:
        """Get the appropriate IB port based on trading mode."""
        if self.trading_mode == TradingMode.LIVE:
            return self.ib.live_port
        return self.ib.paper_port

    def is_paper_trading(self) -> bool:
        """Check if running in paper trading mode."""
        return self.trading_mode == TradingMode.PAPER


def get_settings() -> AppSettings:
    """Get application settings singleton."""
    return AppSettings()


settings = get_settings()
