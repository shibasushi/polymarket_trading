"""
Main Entry Point for the IB Trading Bot.

Provides the main application loop, initialization, and shutdown handling.
"""

import asyncio
import signal
import sys
from datetime import datetime
from pathlib import Path

import nest_asyncio
from loguru import logger

sys.path.insert(0, str(Path(__file__).parent.parent))

from config.settings import settings, TradingMode
from src.core.connection import get_connection_manager, IBConnectionManager
from src.core.events import EventBus, EventType, get_event_bus
from src.data.market_data import get_market_data_manager
from src.data.historical import get_historical_data_manager
from src.execution.order_manager import get_order_manager
from src.execution.executor import get_order_executor
from src.portfolio.manager import get_portfolio_manager
from src.risk.manager import get_risk_manager
from src.strategies.runner import get_strategy_runner
from src.strategies.examples import MovingAverageCrossover, MeanReversionStrategy
from src.utils.logging import setup_logging
from src.utils.notifications import get_notification_manager, NotificationLevel

nest_asyncio.apply()


class TradingBot:
    """
    Main Trading Bot Application.
    
    Orchestrates all components and manages the application lifecycle.
    """

    def __init__(self):
        self._running = False
        self._shutdown_event = asyncio.Event()
        
        self._connection: IBConnectionManager = None
        self._event_bus: EventBus = None
        self._strategy_runner = None
        self._portfolio_manager = None
        self._risk_manager = None
        self._notification_manager = None

    async def initialize(self) -> None:
        """Initialize all bot components."""
        logger.info("=" * 60)
        logger.info("IB Trading Bot Starting")
        logger.info(f"Mode: {settings.trading_mode.value.upper()}")
        logger.info(f"Time: {datetime.utcnow().isoformat()}")
        logger.info("=" * 60)

        setup_logging()

        self._event_bus = get_event_bus()
        await self._event_bus.start()

        self._connection = get_connection_manager()

        self._portfolio_manager = get_portfolio_manager()
        self._risk_manager = get_risk_manager()
        self._notification_manager = get_notification_manager()

        await self._connection.connect()

        await self._portfolio_manager.sync_with_ib()

        self._risk_manager.update_portfolio_value(
            self._portfolio_manager.net_liquidation
        )
        self._risk_manager.update_positions(self._portfolio_manager.positions)

        await self._setup_strategies()

        logger.info("Bot initialization complete")

        await self._notification_manager.send(
            title="Trading Bot Started",
            message=f"Bot started in {settings.trading_mode.value} mode",
            level=NotificationLevel.INFO,
            data={
                "Mode": settings.trading_mode.value,
                "Account": self._portfolio_manager.account.account_id,
                "Net Liquidation": f"${self._portfolio_manager.net_liquidation:,.2f}",
            },
        )

    async def _setup_strategies(self) -> None:
        """Configure and register trading strategies."""
        self._strategy_runner = get_strategy_runner()

        symbols = ["AAPL", "MSFT", "GOOGL"]

        ma_strategy = MovingAverageCrossover(
            symbols=symbols,
            fast_period=10,
            slow_period=30,
            ma_type="ema",
        )

        mean_reversion = MeanReversionStrategy(
            symbols=["SPY", "QQQ"],
            bb_period=20,
            bb_std=2.0,
            rsi_period=14,
        )

        self._strategy_runner.register_strategy(ma_strategy)

        self._strategy_runner.add_signal_handler(self._handle_signal)

        logger.info(f"Registered {len(self._strategy_runner.strategies)} strategies")

    async def _handle_signal(self, signal) -> None:
        """Handle trading signals from strategies."""
        logger.info(f"Signal received: {signal.signal_type.name} for {signal.symbol}")

        order_manager = get_order_manager()
        executor = get_order_executor()

        if signal.is_entry():
            if not self._risk_manager.is_trading_halted:
                quantity = self._risk_manager.calculate_position_size(
                    price=signal.price or 100,
                    portfolio_value=self._portfolio_manager.net_liquidation,
                )

                order = order_manager.create_order(
                    symbol=signal.symbol,
                    side=signal.side,
                    quantity=quantity,
                    strategy_id=signal.strategy_id,
                )

                if self._risk_manager.validate_order(
                    order, self._portfolio_manager.net_liquidation
                ):
                    logger.info(f"Order validated, would submit: {order.symbol}")
                else:
                    logger.warning(f"Order rejected by risk manager: {order.symbol}")

        elif signal.is_exit():
            position = self._portfolio_manager.get_position(signal.symbol)
            if position:
                logger.info(
                    f"Would close position: {signal.symbol} "
                    f"qty={position.quantity}"
                )

    async def run(self) -> None:
        """Main bot execution loop."""
        self._running = True

        try:
            await self._strategy_runner.start()

            portfolio_task = asyncio.create_task(
                self._portfolio_manager.start_monitoring(interval_seconds=60)
            )

            logger.info("Trading bot running. Press Ctrl+C to stop.")

            while self._running and not self._shutdown_event.is_set():
                await asyncio.sleep(1)

                self._risk_manager.update_daily_pnl(
                    self._portfolio_manager.daily_pnl
                )

        except asyncio.CancelledError:
            logger.info("Bot execution cancelled")
        except Exception as e:
            logger.error(f"Bot execution error: {e}")
            raise
        finally:
            await self.shutdown()

    async def shutdown(self) -> None:
        """Graceful shutdown of all components."""
        logger.info("Initiating shutdown...")
        self._running = False

        if self._strategy_runner:
            await self._strategy_runner.stop()

        if self._connection:
            await self._connection.disconnect()

        if self._event_bus:
            await self._event_bus.stop()

        if self._notification_manager:
            await self._notification_manager.send(
                title="Trading Bot Stopped",
                message="Bot has been shut down",
                level=NotificationLevel.INFO,
                data={
                    "Daily P&L": f"${self._portfolio_manager.daily_pnl:,.2f}",
                    "Positions": self._portfolio_manager.position_count,
                },
            )

        logger.info("Shutdown complete")

    def stop(self) -> None:
        """Signal the bot to stop."""
        self._shutdown_event.set()


def signal_handler(signum, frame, bot: TradingBot):
    """Handle shutdown signals."""
    logger.info(f"Received signal {signum}")
    bot.stop()


async def main():
    """Main entry point."""
    bot = TradingBot()

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(
                sig,
                lambda s=sig: signal_handler(s, None, bot),
            )
        except NotImplementedError:
            signal.signal(sig, lambda s, f: signal_handler(s, f, bot))

    try:
        await bot.initialize()
        await bot.run()
    except KeyboardInterrupt:
        logger.info("Keyboard interrupt received")
    except Exception as e:
        logger.exception(f"Fatal error: {e}")
        sys.exit(1)


def run():
    """Synchronous entry point."""
    asyncio.run(main())


if __name__ == "__main__":
    run()
