"""
Interactive Brokers Connection Manager.

Handles connection lifecycle, automatic reconnection, and connection state management.
Uses ib_insync library for async IB API communication.
"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto
from typing import Optional

from ib_insync import IB, Contract, util
from loguru import logger

from config.settings import AppSettings, TradingMode, settings
from src.core.events import Event, EventBus, EventType, get_event_bus
from src.core.exceptions import ConnectionError


class ConnectionState(Enum):
    """Connection state enumeration."""

    DISCONNECTED = auto()
    CONNECTING = auto()
    CONNECTED = auto()
    RECONNECTING = auto()
    ERROR = auto()


@dataclass
class ConnectionInfo:
    """Connection information and statistics."""

    state: ConnectionState
    host: str
    port: int
    client_id: int
    connected_at: Optional[datetime] = None
    last_error: Optional[str] = None
    reconnect_attempts: int = 0
    account: Optional[str] = None
    server_version: Optional[int] = None


class IBConnectionManager:
    """
    Manages Interactive Brokers connection lifecycle.
    
    Features:
    - Automatic reconnection with exponential backoff
    - Connection state tracking
    - Event-driven state notifications
    - Paper/Live mode support
    - Thread-safe operations
    """

    def __init__(
        self,
        settings: Optional[AppSettings] = None,
        event_bus: Optional[EventBus] = None,
    ):
        self._settings = settings or globals()["settings"]
        self._event_bus = event_bus or get_event_bus()
        self._ib = IB()
        self._state = ConnectionState.DISCONNECTED
        self._connection_info: Optional[ConnectionInfo] = None
        self._reconnect_task: Optional[asyncio.Task] = None
        self._max_reconnect_attempts = 10
        self._reconnect_delay = 5
        self._shutdown_requested = False

        self._setup_callbacks()

    def _setup_callbacks(self) -> None:
        """Setup IB event callbacks."""
        self._ib.connectedEvent += self._on_connected
        self._ib.disconnectedEvent += self._on_disconnected
        self._ib.errorEvent += self._on_error
        self._ib.updateEvent += self._on_update

    @property
    def ib(self) -> IB:
        """Get the underlying IB instance."""
        return self._ib

    @property
    def state(self) -> ConnectionState:
        """Get current connection state."""
        return self._state

    @property
    def is_connected(self) -> bool:
        """Check if connected to IB."""
        return self._ib.isConnected() and self._state == ConnectionState.CONNECTED

    @property
    def connection_info(self) -> Optional[ConnectionInfo]:
        """Get connection information."""
        return self._connection_info

    def _get_port(self) -> int:
        """Get the appropriate port based on trading mode."""
        if self._settings.trading_mode == TradingMode.LIVE:
            return self._settings.ib.live_port
        return self._settings.ib.paper_port

    async def connect(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        client_id: Optional[int] = None,
    ) -> bool:
        """
        Establish connection to Interactive Brokers.
        
        Args:
            host: Override host from settings
            port: Override port from settings
            client_id: Override client ID from settings
            
        Returns:
            True if connection successful
        """
        if self.is_connected:
            logger.warning("Already connected to IB")
            return True

        host = host or self._settings.ib.host
        port = port or self._get_port()
        client_id = client_id or self._settings.ib.client_id

        self._state = ConnectionState.CONNECTING
        self._connection_info = ConnectionInfo(
            state=self._state,
            host=host,
            port=port,
            client_id=client_id,
        )

        logger.info(
            f"Connecting to IB Gateway at {host}:{port} "
            f"(mode: {self._settings.trading_mode.value}, client_id: {client_id})"
        )

        try:
            await self._ib.connectAsync(
                host=host,
                port=port,
                clientId=client_id,
                timeout=self._settings.ib.timeout,
                readonly=self._settings.ib.readonly,
            )

            if self._ib.isConnected():
                self._state = ConnectionState.CONNECTED
                self._connection_info.state = self._state
                self._connection_info.connected_at = datetime.utcnow()
                self._connection_info.server_version = self._ib.client.serverVersion()
                self._connection_info.reconnect_attempts = 0

                accounts = self._ib.managedAccounts()
                if accounts:
                    self._connection_info.account = accounts[0]
                    logger.info(f"Connected to account: {accounts[0]}")

                await self._publish_event(EventType.CONNECTION_ESTABLISHED, {
                    "host": host,
                    "port": port,
                    "client_id": client_id,
                    "account": self._connection_info.account,
                    "mode": self._settings.trading_mode.value,
                })

                logger.info("Successfully connected to Interactive Brokers")
                return True

        except Exception as e:
            self._state = ConnectionState.ERROR
            self._connection_info.state = self._state
            self._connection_info.last_error = str(e)
            error_msg = f"Failed to connect to IB: {e}"
            logger.error(error_msg)

            await self._publish_event(EventType.CONNECTION_ERROR, {
                "error": str(e),
                "host": host,
                "port": port,
            })

            raise ConnectionError(
                message=error_msg,
                details={"host": host, "port": port, "error": str(e)},
            )

        return False

    async def disconnect(self) -> None:
        """Disconnect from Interactive Brokers."""
        self._shutdown_requested = True

        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
            try:
                await self._reconnect_task
            except asyncio.CancelledError:
                pass

        if self._ib.isConnected():
            self._ib.disconnect()
            logger.info("Disconnected from Interactive Brokers")

        self._state = ConnectionState.DISCONNECTED
        if self._connection_info:
            self._connection_info.state = self._state

    async def reconnect(self) -> bool:
        """Attempt to reconnect to IB."""
        if self._shutdown_requested:
            return False

        self._state = ConnectionState.RECONNECTING
        if self._connection_info:
            self._connection_info.state = self._state
            self._connection_info.reconnect_attempts += 1

        await self._publish_event(EventType.RECONNECTING, {
            "attempt": self._connection_info.reconnect_attempts if self._connection_info else 1,
        })

        delay = self._reconnect_delay
        for attempt in range(1, self._max_reconnect_attempts + 1):
            if self._shutdown_requested:
                return False

            logger.info(f"Reconnection attempt {attempt}/{self._max_reconnect_attempts}")

            try:
                if self._connection_info:
                    await self.connect(
                        host=self._connection_info.host,
                        port=self._connection_info.port,
                        client_id=self._connection_info.client_id,
                    )
                    if self.is_connected:
                        return True
            except ConnectionError:
                pass

            delay = min(delay * 2, 60)
            logger.info(f"Waiting {delay} seconds before next reconnection attempt")
            await asyncio.sleep(delay)

        logger.error("Max reconnection attempts reached")
        return False

    def _on_connected(self) -> None:
        """Callback for successful connection."""
        logger.debug("IB connected callback triggered")

    def _on_disconnected(self) -> None:
        """Callback for disconnection - triggers auto-reconnect."""
        logger.warning("Disconnected from Interactive Brokers")
        self._state = ConnectionState.DISCONNECTED
        if self._connection_info:
            self._connection_info.state = self._state

        asyncio.create_task(self._handle_disconnection())

    async def _handle_disconnection(self) -> None:
        """Handle disconnection event."""
        await self._publish_event(EventType.CONNECTION_LOST, {})

        if not self._shutdown_requested:
            logger.info("Scheduling automatic reconnection")
            self._reconnect_task = asyncio.create_task(self.reconnect())

    def _on_error(
        self,
        reqId: int,
        errorCode: int,
        errorString: str,
        contract: Optional[Contract] = None,
    ) -> None:
        """Callback for IB errors."""
        if errorCode in (2104, 2106, 2158):
            logger.debug(f"IB info [{errorCode}]: {errorString}")
            return

        if errorCode >= 2000:
            logger.warning(f"IB warning [{errorCode}]: {errorString}")
        else:
            logger.error(f"IB error [{errorCode}]: {errorString}")

        asyncio.create_task(self._publish_event(EventType.CONNECTION_ERROR, {
            "reqId": reqId,
            "errorCode": errorCode,
            "errorString": errorString,
            "contract": str(contract) if contract else None,
        }))

    def _on_update(self) -> None:
        """Callback for IB updates."""
        pass

    async def _publish_event(self, event_type: EventType, data: dict) -> None:
        """Publish event to event bus."""
        event = Event(
            event_type=event_type,
            data=data,
            source="IBConnectionManager",
        )
        await self._event_bus.publish(event)

    async def request_market_data_type(self, data_type: int = 1) -> None:
        """
        Set market data type.
        
        Args:
            data_type: 1=Live, 2=Frozen, 3=Delayed, 4=Delayed-Frozen
        """
        self._ib.reqMarketDataType(data_type)
        logger.info(f"Market data type set to: {data_type}")

    def get_managed_accounts(self) -> list[str]:
        """Get list of managed accounts."""
        return self._ib.managedAccounts()

    async def get_account_summary(self) -> dict:
        """Get account summary."""
        if not self.is_connected:
            raise ConnectionError("Not connected to IB")

        account_values = self._ib.accountSummary()
        summary = {}
        for av in account_values:
            if av.account not in summary:
                summary[av.account] = {}
            summary[av.account][av.tag] = {
                "value": av.value,
                "currency": av.currency,
            }
        return summary

    @asynccontextmanager
    async def connection_context(self):
        """Context manager for connection lifecycle."""
        try:
            await self.connect()
            yield self
        finally:
            await self.disconnect()


_connection_manager: Optional[IBConnectionManager] = None


def get_connection_manager(
    settings: Optional[AppSettings] = None,
) -> IBConnectionManager:
    """Get or create the global connection manager."""
    global _connection_manager
    if _connection_manager is None:
        _connection_manager = IBConnectionManager(settings)
    return _connection_manager


async def ensure_connected() -> IBConnectionManager:
    """Ensure connection is established and return connection manager."""
    manager = get_connection_manager()
    if not manager.is_connected:
        await manager.connect()
    return manager
