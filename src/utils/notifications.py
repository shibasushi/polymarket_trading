"""
Notification System.

Provides multi-channel notifications for trading events via Telegram, Slack, and email.
"""

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto
from typing import Any, Optional

from loguru import logger

from config.settings import NotificationSettings, settings


class NotificationLevel(Enum):
    """Notification severity levels."""

    DEBUG = auto()
    INFO = auto()
    WARNING = auto()
    ERROR = auto()
    CRITICAL = auto()


@dataclass
class Notification:
    """Notification message."""

    title: str
    message: str
    level: NotificationLevel = NotificationLevel.INFO
    data: Optional[dict[str, Any]] = None
    timestamp: datetime = None

    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.utcnow()

    def format_message(self) -> str:
        """Format notification for sending."""
        emoji_map = {
            NotificationLevel.DEBUG: "🔍",
            NotificationLevel.INFO: "ℹ️",
            NotificationLevel.WARNING: "⚠️",
            NotificationLevel.ERROR: "❌",
            NotificationLevel.CRITICAL: "🚨",
        }
        
        emoji = emoji_map.get(self.level, "📌")
        time_str = self.timestamp.strftime("%H:%M:%S")
        
        formatted = f"{emoji} *{self.title}*\n"
        formatted += f"_{time_str}_\n\n"
        formatted += self.message
        
        if self.data:
            formatted += "\n\n```\n"
            for key, value in self.data.items():
                formatted += f"{key}: {value}\n"
            formatted += "```"
        
        return formatted


class NotificationChannel(ABC):
    """Abstract notification channel."""

    @abstractmethod
    async def send(self, notification: Notification) -> bool:
        """Send a notification."""
        pass

    @abstractmethod
    def is_configured(self) -> bool:
        """Check if channel is properly configured."""
        pass


class TelegramChannel(NotificationChannel):
    """Telegram notification channel."""

    def __init__(self, bot_token: Optional[str], chat_id: Optional[str]):
        self._bot_token = bot_token
        self._chat_id = chat_id

    def is_configured(self) -> bool:
        return bool(self._bot_token and self._chat_id)

    async def send(self, notification: Notification) -> bool:
        if not self.is_configured():
            return False

        try:
            import aiohttp
            
            url = f"https://api.telegram.org/bot{self._bot_token}/sendMessage"
            
            payload = {
                "chat_id": self._chat_id,
                "text": notification.format_message(),
                "parse_mode": "Markdown",
            }
            
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload) as response:
                    if response.status == 200:
                        logger.debug("Telegram notification sent")
                        return True
                    else:
                        logger.warning(
                            f"Telegram notification failed: {response.status}"
                        )
                        return False

        except ImportError:
            logger.warning("aiohttp not installed, cannot send Telegram notifications")
            return False
        except Exception as e:
            logger.error(f"Telegram notification error: {e}")
            return False


class SlackChannel(NotificationChannel):
    """Slack notification channel."""

    def __init__(self, webhook_url: Optional[str]):
        self._webhook_url = webhook_url

    def is_configured(self) -> bool:
        return bool(self._webhook_url)

    async def send(self, notification: Notification) -> bool:
        if not self.is_configured():
            return False

        try:
            import aiohttp
            
            color_map = {
                NotificationLevel.DEBUG: "#808080",
                NotificationLevel.INFO: "#36a64f",
                NotificationLevel.WARNING: "#ffcc00",
                NotificationLevel.ERROR: "#ff0000",
                NotificationLevel.CRITICAL: "#8b0000",
            }
            
            payload = {
                "attachments": [{
                    "color": color_map.get(notification.level, "#808080"),
                    "title": notification.title,
                    "text": notification.message,
                    "ts": int(notification.timestamp.timestamp()),
                    "fields": [
                        {"title": k, "value": str(v), "short": True}
                        for k, v in (notification.data or {}).items()
                    ],
                }]
            }
            
            async with aiohttp.ClientSession() as session:
                async with session.post(self._webhook_url, json=payload) as response:
                    if response.status == 200:
                        logger.debug("Slack notification sent")
                        return True
                    else:
                        logger.warning(f"Slack notification failed: {response.status}")
                        return False

        except ImportError:
            logger.warning("aiohttp not installed, cannot send Slack notifications")
            return False
        except Exception as e:
            logger.error(f"Slack notification error: {e}")
            return False


class ConsoleChannel(NotificationChannel):
    """Console/log notification channel."""

    def is_configured(self) -> bool:
        return True

    async def send(self, notification: Notification) -> bool:
        level_map = {
            NotificationLevel.DEBUG: "debug",
            NotificationLevel.INFO: "info",
            NotificationLevel.WARNING: "warning",
            NotificationLevel.ERROR: "error",
            NotificationLevel.CRITICAL: "critical",
        }
        
        log_func = getattr(logger, level_map.get(notification.level, "info"))
        log_func(f"[{notification.title}] {notification.message}")
        
        return True


class NotificationManager:
    """
    Manages multi-channel notifications.
    
    Supports:
    - Telegram notifications
    - Slack webhooks
    - Console/log output
    - Rate limiting
    - Notification history
    """

    def __init__(self, notification_settings: Optional[NotificationSettings] = None):
        self._settings = notification_settings or settings.notifications
        
        self._channels: list[NotificationChannel] = []
        self._history: list[Notification] = []
        self._rate_limit: dict[str, datetime] = {}
        self._min_interval_seconds = 5
        
        self._setup_channels()

    def _setup_channels(self) -> None:
        """Initialize notification channels."""
        self._channels.append(ConsoleChannel())

        telegram = TelegramChannel(
            self._settings.telegram_bot_token,
            self._settings.telegram_chat_id,
        )
        if telegram.is_configured():
            self._channels.append(telegram)
            logger.info("Telegram notifications enabled")

        slack = SlackChannel(self._settings.slack_webhook_url)
        if slack.is_configured():
            self._channels.append(slack)
            logger.info("Slack notifications enabled")

    async def send(
        self,
        title: str,
        message: str,
        level: NotificationLevel = NotificationLevel.INFO,
        data: Optional[dict[str, Any]] = None,
        rate_limit_key: Optional[str] = None,
    ) -> bool:
        """
        Send a notification to all configured channels.
        
        Args:
            title: Notification title
            message: Notification message
            level: Severity level
            data: Additional data
            rate_limit_key: Key for rate limiting similar notifications
            
        Returns:
            True if at least one channel succeeded
        """
        if rate_limit_key:
            last_sent = self._rate_limit.get(rate_limit_key)
            if last_sent:
                elapsed = (datetime.utcnow() - last_sent).total_seconds()
                if elapsed < self._min_interval_seconds:
                    logger.debug(f"Rate limited: {rate_limit_key}")
                    return False
            self._rate_limit[rate_limit_key] = datetime.utcnow()

        notification = Notification(
            title=title,
            message=message,
            level=level,
            data=data,
        )

        self._history.append(notification)
        if len(self._history) > 1000:
            self._history = self._history[-1000:]

        results = await asyncio.gather(
            *[channel.send(notification) for channel in self._channels],
            return_exceptions=True,
        )

        success = any(r is True for r in results)
        
        return success

    async def send_trade_alert(
        self,
        symbol: str,
        action: str,
        quantity: int,
        price: float,
        pnl: Optional[float] = None,
    ) -> bool:
        """Send trade execution alert."""
        title = f"Trade Executed: {symbol}"
        message = f"{action} {quantity} shares @ ${price:.2f}"
        
        data = {
            "Symbol": symbol,
            "Action": action,
            "Quantity": quantity,
            "Price": f"${price:.2f}",
        }
        
        if pnl is not None:
            data["P&L"] = f"${pnl:+.2f}"
            level = NotificationLevel.INFO if pnl >= 0 else NotificationLevel.WARNING
        else:
            level = NotificationLevel.INFO
        
        return await self.send(title, message, level, data)

    async def send_risk_alert(
        self,
        alert_type: str,
        details: str,
        metrics: Optional[dict] = None,
    ) -> bool:
        """Send risk management alert."""
        return await self.send(
            title=f"Risk Alert: {alert_type}",
            message=details,
            level=NotificationLevel.WARNING,
            data=metrics,
            rate_limit_key=f"risk_{alert_type}",
        )

    async def send_system_alert(
        self,
        alert_type: str,
        details: str,
        level: NotificationLevel = NotificationLevel.ERROR,
    ) -> bool:
        """Send system alert."""
        return await self.send(
            title=f"System: {alert_type}",
            message=details,
            level=level,
        )

    async def send_daily_summary(
        self,
        pnl: float,
        trades: int,
        win_rate: float,
        positions: int,
    ) -> bool:
        """Send end-of-day summary."""
        title = "Daily Trading Summary"
        message = "Here's your trading performance for today."
        
        pnl_emoji = "📈" if pnl >= 0 else "📉"
        
        data = {
            f"{pnl_emoji} P&L": f"${pnl:+,.2f}",
            "Total Trades": trades,
            "Win Rate": f"{win_rate:.1f}%",
            "Open Positions": positions,
        }
        
        level = NotificationLevel.INFO if pnl >= 0 else NotificationLevel.WARNING
        
        return await self.send(title, message, level, data)

    def get_history(
        self,
        level: Optional[NotificationLevel] = None,
        limit: int = 50,
    ) -> list[Notification]:
        """Get notification history."""
        history = self._history
        
        if level:
            history = [n for n in history if n.level == level]
        
        return history[-limit:]


_notification_manager: Optional[NotificationManager] = None


def get_notification_manager() -> NotificationManager:
    """Get or create the global notification manager."""
    global _notification_manager
    if _notification_manager is None:
        _notification_manager = NotificationManager()
    return _notification_manager
