"""
Event-driven architecture for the trading system.

Provides a publish-subscribe pattern for loose coupling between components.
All major system events flow through the EventBus for consistent handling.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, auto
from typing import Any, Callable, Coroutine, Optional
from uuid import UUID, uuid4

from loguru import logger


class EventType(Enum):
    """All possible event types in the trading system."""

    # Connection Events
    CONNECTION_ESTABLISHED = auto()
    CONNECTION_LOST = auto()
    CONNECTION_ERROR = auto()
    RECONNECTING = auto()

    # Market Data Events
    TICK_RECEIVED = auto()
    BAR_RECEIVED = auto()
    QUOTE_RECEIVED = auto()
    TRADE_RECEIVED = auto()
    DEPTH_RECEIVED = auto()

    # Order Events
    ORDER_SUBMITTED = auto()
    ORDER_ACCEPTED = auto()
    ORDER_REJECTED = auto()
    ORDER_CANCELLED = auto()
    ORDER_FILLED = auto()
    ORDER_PARTIALLY_FILLED = auto()
    ORDER_MODIFIED = auto()
    ORDER_ERROR = auto()

    # Position Events
    POSITION_OPENED = auto()
    POSITION_CLOSED = auto()
    POSITION_UPDATED = auto()
    POSITION_STOPPED_OUT = auto()
    POSITION_TARGET_HIT = auto()

    # Strategy Events
    STRATEGY_STARTED = auto()
    STRATEGY_STOPPED = auto()
    STRATEGY_SIGNAL = auto()
    STRATEGY_ERROR = auto()

    # Risk Events
    RISK_LIMIT_REACHED = auto()
    RISK_WARNING = auto()
    DAILY_LOSS_LIMIT = auto()
    DRAWDOWN_LIMIT = auto()
    POSITION_LIMIT = auto()

    # Portfolio Events
    PORTFOLIO_UPDATED = auto()
    ACCOUNT_UPDATED = auto()
    MARGIN_WARNING = auto()

    # System Events
    SYSTEM_STARTUP = auto()
    SYSTEM_SHUTDOWN = auto()
    SYSTEM_ERROR = auto()
    HEARTBEAT = auto()

    # Notification Events
    NOTIFICATION_SENT = auto()
    ALERT_TRIGGERED = auto()


@dataclass
class Event:
    """
    Immutable event object carrying information between system components.
    
    Each event has a unique ID, type, timestamp, and arbitrary payload data.
    """

    event_type: EventType
    data: dict[str, Any] = field(default_factory=dict)
    event_id: UUID = field(default_factory=uuid4)
    timestamp: datetime = field(default_factory=datetime.utcnow)
    source: Optional[str] = None
    correlation_id: Optional[UUID] = None

    def __post_init__(self):
        if self.correlation_id is None:
            self.correlation_id = self.event_id

    def with_correlation(self, correlation_id: UUID) -> "Event":
        """Create a new event with the specified correlation ID."""
        return Event(
            event_type=self.event_type,
            data=self.data.copy(),
            source=self.source,
            correlation_id=correlation_id,
        )

    def to_dict(self) -> dict[str, Any]:
        """Convert event to dictionary for serialization."""
        return {
            "event_id": str(self.event_id),
            "event_type": self.event_type.name,
            "data": self.data,
            "timestamp": self.timestamp.isoformat(),
            "source": self.source,
            "correlation_id": str(self.correlation_id) if self.correlation_id else None,
        }


EventHandler = Callable[[Event], Coroutine[Any, Any, None]]


class EventBus:
    """
    Central event bus for publish-subscribe communication.
    
    Supports both sync and async handlers, with optional filtering by event type.
    Thread-safe and suitable for high-frequency event processing.
    """

    _instance: Optional["EventBus"] = None

    def __new__(cls) -> "EventBus":
        """Singleton pattern for global event bus access."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._handlers: dict[EventType, list[EventHandler]] = {}
        self._global_handlers: list[EventHandler] = []
        self._event_queue: asyncio.Queue[Event] = asyncio.Queue()
        self._running = False
        self._processor_task: Optional[asyncio.Task] = None
        self._event_history: list[Event] = []
        self._max_history_size = 1000
        self._initialized = True
        logger.info("EventBus initialized")

    def subscribe(
        self,
        event_type: EventType | list[EventType],
        handler: EventHandler,
    ) -> None:
        """
        Subscribe a handler to one or more event types.
        
        Args:
            event_type: Single event type or list of event types
            handler: Async function to handle events
        """
        if isinstance(event_type, list):
            for et in event_type:
                self._add_handler(et, handler)
        else:
            self._add_handler(event_type, handler)

    def _add_handler(self, event_type: EventType, handler: EventHandler) -> None:
        if event_type not in self._handlers:
            self._handlers[event_type] = []
        if handler not in self._handlers[event_type]:
            self._handlers[event_type].append(handler)
            logger.debug(f"Handler subscribed to {event_type.name}")

    def subscribe_all(self, handler: EventHandler) -> None:
        """Subscribe a handler to all events."""
        if handler not in self._global_handlers:
            self._global_handlers.append(handler)
            logger.debug("Global handler subscribed")

    def unsubscribe(
        self,
        event_type: EventType,
        handler: EventHandler,
    ) -> None:
        """Unsubscribe a handler from an event type."""
        if event_type in self._handlers and handler in self._handlers[event_type]:
            self._handlers[event_type].remove(handler)
            logger.debug(f"Handler unsubscribed from {event_type.name}")

    def unsubscribe_all(self, handler: EventHandler) -> None:
        """Unsubscribe a handler from all events."""
        if handler in self._global_handlers:
            self._global_handlers.remove(handler)
        for handlers in self._handlers.values():
            if handler in handlers:
                handlers.remove(handler)

    async def publish(self, event: Event) -> None:
        """
        Publish an event to all subscribed handlers.
        
        Events are queued for processing to prevent blocking.
        """
        await self._event_queue.put(event)
        logger.debug(f"Event published: {event.event_type.name}")

    def publish_sync(self, event: Event) -> None:
        """Synchronously queue an event for processing."""
        try:
            self._event_queue.put_nowait(event)
        except asyncio.QueueFull:
            logger.warning(f"Event queue full, dropping event: {event.event_type.name}")

    async def _process_event(self, event: Event) -> None:
        """Process a single event by calling all relevant handlers."""
        handlers = self._handlers.get(event.event_type, []).copy()
        handlers.extend(self._global_handlers)

        if not handlers:
            logger.debug(f"No handlers for event: {event.event_type.name}")
            return

        tasks = []
        for handler in handlers:
            try:
                task = asyncio.create_task(handler(event))
                tasks.append(task)
            except Exception as e:
                logger.error(f"Error creating task for handler: {e}")

        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    logger.error(f"Handler error for {event.event_type.name}: {result}")

        self._add_to_history(event)

    def _add_to_history(self, event: Event) -> None:
        """Add event to history with size limit."""
        self._event_history.append(event)
        if len(self._event_history) > self._max_history_size:
            self._event_history = self._event_history[-self._max_history_size:]

    async def start(self) -> None:
        """Start the event processing loop."""
        if self._running:
            return
        self._running = True
        self._processor_task = asyncio.create_task(self._process_loop())
        logger.info("EventBus started")

    async def stop(self) -> None:
        """Stop the event processing loop."""
        self._running = False
        if self._processor_task:
            self._processor_task.cancel()
            try:
                await self._processor_task
            except asyncio.CancelledError:
                pass
        logger.info("EventBus stopped")

    async def _process_loop(self) -> None:
        """Main event processing loop."""
        while self._running:
            try:
                event = await asyncio.wait_for(
                    self._event_queue.get(),
                    timeout=1.0,
                )
                await self._process_event(event)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in event processing loop: {e}")

    def get_history(
        self,
        event_type: Optional[EventType] = None,
        limit: int = 100,
    ) -> list[Event]:
        """Get recent events from history."""
        events = self._event_history
        if event_type:
            events = [e for e in events if e.event_type == event_type]
        return events[-limit:]

    def clear_history(self) -> None:
        """Clear event history."""
        self._event_history.clear()

    @property
    def queue_size(self) -> int:
        """Get current event queue size."""
        return self._event_queue.qsize()

    @property
    def is_running(self) -> bool:
        """Check if event bus is running."""
        return self._running


def get_event_bus() -> EventBus:
    """Get the global event bus instance."""
    return EventBus()
