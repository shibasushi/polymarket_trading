"""
Logging Configuration.

Sets up structured logging with rotation, formatting, and multiple outputs.
"""

import sys
from pathlib import Path
from typing import Optional

from loguru import logger

from config.settings import LogLevel, settings


def setup_logging(
    log_level: Optional[LogLevel] = None,
    log_file: Optional[Path] = None,
    rotation: str = "10 MB",
    retention: str = "7 days",
    console_output: bool = True,
) -> None:
    """
    Configure application logging.
    
    Args:
        log_level: Logging level (DEBUG, INFO, WARNING, ERROR)
        log_file: Path to log file
        rotation: Log rotation size
        retention: Log retention period
        console_output: Enable console logging
    """
    level = (log_level or settings.log_level).value
    file_path = log_file or settings.log_file
    
    logger.remove()

    log_format = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
        "<level>{message}</level>"
    )

    if console_output:
        logger.add(
            sys.stderr,
            format=log_format,
            level=level,
            colorize=True,
            backtrace=True,
            diagnose=True,
        )

    file_path.parent.mkdir(parents=True, exist_ok=True)

    file_format = (
        "{time:YYYY-MM-DD HH:mm:ss.SSS} | "
        "{level: <8} | "
        "{name}:{function}:{line} | "
        "{message}"
    )

    logger.add(
        str(file_path),
        format=file_format,
        level=level,
        rotation=rotation,
        retention=retention,
        compression="zip",
        backtrace=True,
        diagnose=True,
        enqueue=True,
    )

    error_log = file_path.parent / "errors.log"
    logger.add(
        str(error_log),
        format=file_format,
        level="ERROR",
        rotation=rotation,
        retention=retention,
        compression="zip",
        backtrace=True,
        diagnose=True,
        enqueue=True,
    )

    trades_log = file_path.parent / "trades.log"
    logger.add(
        str(trades_log),
        format="{time:YYYY-MM-DD HH:mm:ss} | {message}",
        level="INFO",
        rotation="1 day",
        retention="30 days",
        filter=lambda record: "trade" in record["extra"],
        enqueue=True,
    )

    logger.info(f"Logging configured: level={level}, file={file_path}")


def get_logger(name: str):
    """
    Get a logger instance with context.
    
    Args:
        name: Logger name/context
        
    Returns:
        Logger instance
    """
    return logger.bind(name=name)


class TradeLogger:
    """Specialized logger for trade events."""

    def __init__(self):
        self._logger = logger.bind(trade=True)

    def log_order(
        self,
        symbol: str,
        side: str,
        quantity: int,
        order_type: str,
        price: Optional[float] = None,
    ) -> None:
        """Log order submission."""
        price_str = f"@ ${price:.2f}" if price else "@ MKT"
        self._logger.info(
            f"ORDER | {symbol} | {side} {quantity} {order_type} {price_str}"
        )

    def log_fill(
        self,
        symbol: str,
        side: str,
        quantity: int,
        price: float,
        commission: float,
    ) -> None:
        """Log order fill."""
        self._logger.info(
            f"FILL | {symbol} | {side} {quantity} @ ${price:.2f} | "
            f"Commission: ${commission:.2f}"
        )

    def log_position_open(
        self,
        symbol: str,
        side: str,
        quantity: int,
        price: float,
    ) -> None:
        """Log position open."""
        self._logger.info(
            f"POSITION OPEN | {symbol} | {side} {quantity} @ ${price:.2f}"
        )

    def log_position_close(
        self,
        symbol: str,
        quantity: int,
        entry_price: float,
        exit_price: float,
        pnl: float,
    ) -> None:
        """Log position close."""
        pnl_str = f"+${pnl:.2f}" if pnl >= 0 else f"-${abs(pnl):.2f}"
        self._logger.info(
            f"POSITION CLOSE | {symbol} | {quantity} | "
            f"Entry: ${entry_price:.2f} -> Exit: ${exit_price:.2f} | "
            f"PnL: {pnl_str}"
        )

    def log_signal(
        self,
        strategy: str,
        symbol: str,
        signal_type: str,
        confidence: float,
    ) -> None:
        """Log trading signal."""
        self._logger.info(
            f"SIGNAL | {strategy} | {symbol} | {signal_type} | "
            f"Confidence: {confidence:.1%}"
        )


_trade_logger: Optional[TradeLogger] = None


def get_trade_logger() -> TradeLogger:
    """Get the trade logger instance."""
    global _trade_logger
    if _trade_logger is None:
        _trade_logger = TradeLogger()
    return _trade_logger
