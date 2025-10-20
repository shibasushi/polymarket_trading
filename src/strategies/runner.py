"""
Strategy Runner.

Manages the execution lifecycle of trading strategies, including data feeds,
signal processing, and coordination with execution systems.
"""

import asyncio
from datetime import datetime
from typing import Optional

from loguru import logger

from config.settings import settings
from src.core.connection import IBConnectionManager, get_connection_manager
from src.core.events import Event, EventBus, EventType, get_event_bus
from src.data.market_data import MarketDataManager, get_market_data_manager
from src.data.historical import HistoricalDataManager, get_historical_data_manager
from src.data.models import Bar, Quote, TimeFrame
from src.strategies.base import BaseStrategy, Signal, StrategyState


class StrategyRunner:
    """
    Coordinates strategy execution and data flow.
    
    Features:
    - Multiple strategy management
    - Data feed coordination
    - Signal routing to execution
    - Strategy lifecycle management
    - Performance monitoring
    """

    def __init__(
        self,
        connection_manager: Optional[IBConnectionManager] = None,
        market_data: Optional[MarketDataManager] = None,
        historical_data: Optional[HistoricalDataManager] = None,
        event_bus: Optional[EventBus] = None,
    ):
        self._connection = connection_manager or get_connection_manager()
        self._market_data = market_data or get_market_data_manager()
        self._historical_data = historical_data or get_historical_data_manager()
        self._event_bus = event_bus or get_event_bus()
        
        self._strategies: dict[str, BaseStrategy] = {}
        self._running = False
        self._main_loop_task: Optional[asyncio.Task] = None
        self._signal_handlers: list[callable] = []

    @property
    def strategies(self) -> dict[str, BaseStrategy]:
        """Get registered strategies."""
        return self._strategies.copy()

    @property
    def is_running(self) -> bool:
        """Check if runner is active."""
        return self._running

    def register_strategy(self, strategy: BaseStrategy) -> None:
        """
        Register a strategy for execution.
        
        Args:
            strategy: Strategy instance to register
        """
        if strategy.strategy_id in self._strategies:
            logger.warning(f"Strategy {strategy.strategy_id} already registered")
            return

        self._strategies[strategy.strategy_id] = strategy
        logger.info(f"Registered strategy: {strategy.name} ({strategy.strategy_id})")

    def unregister_strategy(self, strategy_id: str) -> bool:
        """
        Unregister a strategy.
        
        Args:
            strategy_id: Strategy ID to remove
            
        Returns:
            True if strategy was removed
        """
        if strategy_id not in self._strategies:
            return False

        strategy = self._strategies[strategy_id]
        if strategy.is_running:
            strategy.stop()

        del self._strategies[strategy_id]
        logger.info(f"Unregistered strategy: {strategy_id}")
        return True

    def get_strategy(self, strategy_id: str) -> Optional[BaseStrategy]:
        """Get a strategy by ID."""
        return self._strategies.get(strategy_id)

    def add_signal_handler(self, handler: callable) -> None:
        """
        Add a signal handler callback.
        
        Handlers are called when any strategy generates a signal.
        
        Args:
            handler: Async function taking Signal as argument
        """
        self._signal_handlers.append(handler)

    async def initialize_strategies(self) -> None:
        """Initialize all registered strategies."""
        for strategy in self._strategies.values():
            try:
                strategy.initialize()
                
                for symbol in strategy.symbols:
                    data = await self._historical_data.fetch_bars(
                        symbol=symbol,
                        timeframe=strategy.timeframe,
                        num_bars=500,
                    )
                    strategy.update_data(symbol, data)

                logger.info(f"Initialized strategy: {strategy.name}")

            except Exception as e:
                logger.error(f"Failed to initialize strategy {strategy.name}: {e}")
                strategy._state = StrategyState.ERROR

    async def start(self) -> None:
        """Start the strategy runner and all registered strategies."""
        if self._running:
            logger.warning("Strategy runner already running")
            return

        logger.info("Starting strategy runner")
        self._running = True

        await self.initialize_strategies()

        all_symbols = set()
        for strategy in self._strategies.values():
            all_symbols.update(strategy.symbols)

        for symbol in all_symbols:
            await self._market_data.subscribe(
                symbol=symbol,
                callback=self._on_quote,
            )

        for strategy in self._strategies.values():
            if strategy.state == StrategyState.INITIALIZED:
                strategy.start()

        self._main_loop_task = asyncio.create_task(self._main_loop())

        await self._publish_event(EventType.SYSTEM_STARTUP, {
            "strategies": list(self._strategies.keys()),
            "symbols": list(all_symbols),
        })

        logger.info("Strategy runner started")

    async def stop(self) -> None:
        """Stop the strategy runner and all strategies."""
        logger.info("Stopping strategy runner")
        self._running = False

        for strategy in self._strategies.values():
            if strategy.is_running:
                strategy.stop()

        if self._main_loop_task:
            self._main_loop_task.cancel()
            try:
                await self._main_loop_task
            except asyncio.CancelledError:
                pass

        await self._market_data.unsubscribe_all()

        await self._publish_event(EventType.SYSTEM_SHUTDOWN, {
            "strategies": list(self._strategies.keys()),
        })

        logger.info("Strategy runner stopped")

    async def _main_loop(self) -> None:
        """Main strategy execution loop."""
        heartbeat_interval = 60
        last_heartbeat = datetime.utcnow()

        while self._running:
            try:
                await asyncio.sleep(1)

                for strategy in self._strategies.values():
                    if not strategy.is_running:
                        continue

                    for symbol in strategy.symbols:
                        try:
                            signals = strategy.generate_signals(symbol)
                            for signal in signals:
                                await self._process_signal(signal)
                        except Exception as e:
                            logger.error(
                                f"Error generating signals for {symbol} "
                                f"in {strategy.name}: {e}"
                            )

                if (datetime.utcnow() - last_heartbeat).seconds >= heartbeat_interval:
                    await self._publish_event(EventType.HEARTBEAT, {
                        "running_strategies": sum(
                            1 for s in self._strategies.values() if s.is_running
                        ),
                        "total_strategies": len(self._strategies),
                    })
                    last_heartbeat = datetime.utcnow()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in main loop: {e}")
                await asyncio.sleep(5)

    def _on_quote(self, quote: Quote) -> None:
        """Handle incoming quote updates."""
        for strategy in self._strategies.values():
            if not strategy.is_running:
                continue
            if quote.symbol not in strategy.symbols:
                continue

            try:
                signal = strategy.on_quote(quote)
                if signal:
                    asyncio.create_task(self._process_signal(signal))
            except Exception as e:
                logger.error(f"Error processing quote in {strategy.name}: {e}")

    async def _process_signal(self, signal: Signal) -> None:
        """Process a trading signal."""
        logger.info(
            f"Signal generated: {signal.signal_type.name} for {signal.symbol} "
            f"(confidence: {signal.confidence:.2%})"
        )

        await self._publish_event(EventType.STRATEGY_SIGNAL, {
            "signal": signal.to_dict(),
        })

        for handler in self._signal_handlers:
            try:
                await handler(signal)
            except Exception as e:
                logger.error(f"Signal handler error: {e}")

    async def _publish_event(self, event_type: EventType, data: dict) -> None:
        """Publish event to event bus."""
        event = Event(
            event_type=event_type,
            data=data,
            source="StrategyRunner",
        )
        await self._event_bus.publish(event)

    def pause_strategy(self, strategy_id: str) -> bool:
        """Pause a specific strategy."""
        strategy = self._strategies.get(strategy_id)
        if strategy and strategy.is_running:
            strategy.pause()
            return True
        return False

    def resume_strategy(self, strategy_id: str) -> bool:
        """Resume a paused strategy."""
        strategy = self._strategies.get(strategy_id)
        if strategy and strategy.state == StrategyState.PAUSED:
            strategy.resume()
            return True
        return False

    def get_all_metrics(self) -> dict[str, dict]:
        """Get metrics for all strategies."""
        return {
            sid: strategy.metrics.to_dict()
            for sid, strategy in self._strategies.items()
        }

    def get_all_positions(self) -> dict[str, dict]:
        """Get positions from all strategies."""
        positions = {}
        for strategy in self._strategies.values():
            for symbol, position in strategy.positions.items():
                key = f"{strategy.strategy_id}_{symbol}"
                positions[key] = position.to_dict()
        return positions


_strategy_runner: Optional[StrategyRunner] = None


def get_strategy_runner() -> StrategyRunner:
    """Get or create the global strategy runner."""
    global _strategy_runner
    if _strategy_runner is None:
        _strategy_runner = StrategyRunner()
    return _strategy_runner
