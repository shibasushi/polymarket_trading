"""
Portfolio Management System.

Tracks portfolio state, positions, account values, and performance metrics.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from loguru import logger

from src.core.connection import IBConnectionManager, get_connection_manager
from src.core.events import Event, EventBus, EventType, get_event_bus
from src.data.models import AccountInfo, Position, PositionSide, Trade
from src.data.market_data import MarketDataManager, get_market_data_manager


@dataclass
class PortfolioSnapshot:
    """Point-in-time portfolio snapshot."""

    timestamp: datetime
    net_liquidation: float
    cash: float
    positions_value: float
    unrealized_pnl: float
    realized_pnl: float
    position_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "net_liquidation": round(self.net_liquidation, 2),
            "cash": round(self.cash, 2),
            "positions_value": round(self.positions_value, 2),
            "unrealized_pnl": round(self.unrealized_pnl, 2),
            "realized_pnl": round(self.realized_pnl, 2),
            "position_count": self.position_count,
        }


class PortfolioManager:
    """
    Manages portfolio state and tracking.
    
    Features:
    - Real-time position tracking
    - Account value monitoring
    - P&L calculation
    - Portfolio snapshots
    - Position synchronization with IB
    """

    def __init__(
        self,
        connection_manager: Optional[IBConnectionManager] = None,
        market_data: Optional[MarketDataManager] = None,
        event_bus: Optional[EventBus] = None,
    ):
        self._connection = connection_manager or get_connection_manager()
        self._market_data = market_data or get_market_data_manager()
        self._event_bus = event_bus or get_event_bus()
        
        self._account_info = AccountInfo()
        self._positions: dict[str, Position] = {}
        self._snapshots: list[PortfolioSnapshot] = []
        self._daily_start_value: Optional[float] = None
        self._trades: list[Trade] = []

    @property
    def account(self) -> AccountInfo:
        """Get current account info."""
        return self._account_info

    @property
    def positions(self) -> dict[str, Position]:
        """Get current positions."""
        return self._positions.copy()

    @property
    def net_liquidation(self) -> float:
        """Get net liquidation value."""
        return self._account_info.net_liquidation

    @property
    def buying_power(self) -> float:
        """Get buying power."""
        return self._account_info.buying_power

    @property
    def cash(self) -> float:
        """Get available cash."""
        return self._account_info.total_cash

    @property
    def total_unrealized_pnl(self) -> float:
        """Get total unrealized P&L."""
        return sum(pos.unrealized_pnl for pos in self._positions.values())

    @property
    def total_realized_pnl(self) -> float:
        """Get total realized P&L."""
        return sum(pos.realized_pnl for pos in self._positions.values())

    @property
    def daily_pnl(self) -> float:
        """Get daily P&L."""
        if self._daily_start_value:
            return self.net_liquidation - self._daily_start_value
        return 0.0

    @property
    def position_count(self) -> int:
        """Get number of open positions."""
        return len(self._positions)

    async def sync_with_ib(self) -> None:
        """Synchronize portfolio state with IB."""
        if not self._connection.is_connected:
            logger.warning("Cannot sync: not connected to IB")
            return

        try:
            await self._sync_account()
            await self._sync_positions()

            if self._daily_start_value is None:
                self._daily_start_value = self.net_liquidation

            logger.info(
                f"Portfolio synced: NLV=${self.net_liquidation:,.2f}, "
                f"Positions={self.position_count}"
            )

        except Exception as e:
            logger.error(f"Portfolio sync failed: {e}")

    async def _sync_account(self) -> None:
        """Sync account information from IB."""
        ib = self._connection.ib
        
        account_values = ib.accountSummary()
        if not account_values:
            await asyncio.sleep(1)
            ib.reqAccountSummary()
            await asyncio.sleep(2)
            account_values = ib.accountSummary()

        account_data: dict[str, str] = {}
        for av in account_values:
            account_data[av.tag] = av.value

        self._account_info.account_id = ib.managedAccounts()[0] if ib.managedAccounts() else ""
        self._account_info.net_liquidation = float(account_data.get("NetLiquidation", 0))
        self._account_info.total_cash = float(account_data.get("TotalCashValue", 0))
        self._account_info.buying_power = float(account_data.get("BuyingPower", 0))
        self._account_info.gross_position_value = float(
            account_data.get("GrossPositionValue", 0)
        )
        self._account_info.unrealized_pnl = float(account_data.get("UnrealizedPnL", 0))
        self._account_info.realized_pnl = float(account_data.get("RealizedPnL", 0))
        self._account_info.maintenance_margin = float(
            account_data.get("MaintMarginReq", 0)
        )
        self._account_info.available_funds = float(account_data.get("AvailableFunds", 0))
        self._account_info.excess_liquidity = float(account_data.get("ExcessLiquidity", 0))
        self._account_info.updated_at = datetime.utcnow()

    async def _sync_positions(self) -> None:
        """Sync positions from IB."""
        ib = self._connection.ib
        
        ib_positions = ib.positions()

        current_symbols = set(self._positions.keys())
        ib_symbols = set()

        for ib_pos in ib_positions:
            symbol = ib_pos.contract.symbol
            ib_symbols.add(symbol)
            
            avg_cost = ib_pos.avgCost
            quantity = int(ib_pos.position)

            quote = self._market_data.get_quote(symbol)
            current_price = quote.last if quote and quote.last else avg_cost

            side = PositionSide.FLAT
            if quantity > 0:
                side = PositionSide.LONG
            elif quantity < 0:
                side = PositionSide.SHORT

            if symbol in self._positions:
                pos = self._positions[symbol]
                pos.quantity = quantity
                pos.avg_cost = avg_cost
                pos.current_price = current_price
                pos.side = side
                pos.updated_at = datetime.utcnow()
            else:
                self._positions[symbol] = Position(
                    symbol=symbol,
                    quantity=quantity,
                    avg_cost=avg_cost,
                    current_price=current_price,
                    side=side,
                )

        closed_symbols = current_symbols - ib_symbols
        for symbol in closed_symbols:
            if symbol in self._positions:
                position = self._positions[symbol]
                await self._publish_event(EventType.POSITION_CLOSED, {
                    "symbol": symbol,
                    "pnl": position.realized_pnl,
                })
                del self._positions[symbol]

    def update_position_price(self, symbol: str, price: float) -> None:
        """Update current price for a position."""
        if symbol in self._positions:
            self._positions[symbol].current_price = price
            self._positions[symbol].updated_at = datetime.utcnow()

    def get_position(self, symbol: str) -> Optional[Position]:
        """Get position for a symbol."""
        return self._positions.get(symbol)

    def has_position(self, symbol: str) -> bool:
        """Check if there's an open position."""
        return symbol in self._positions and self._positions[symbol].quantity != 0

    def get_position_value(self, symbol: str) -> float:
        """Get current market value of a position."""
        pos = self._positions.get(symbol)
        return pos.market_value if pos else 0.0

    def get_position_pnl(self, symbol: str) -> float:
        """Get unrealized P&L for a position."""
        pos = self._positions.get(symbol)
        return pos.unrealized_pnl if pos else 0.0

    def take_snapshot(self) -> PortfolioSnapshot:
        """Take a snapshot of current portfolio state."""
        snapshot = PortfolioSnapshot(
            timestamp=datetime.utcnow(),
            net_liquidation=self.net_liquidation,
            cash=self.cash,
            positions_value=sum(pos.market_value for pos in self._positions.values()),
            unrealized_pnl=self.total_unrealized_pnl,
            realized_pnl=self.total_realized_pnl,
            position_count=self.position_count,
        )
        
        self._snapshots.append(snapshot)
        
        if len(self._snapshots) > 1440:
            self._snapshots = self._snapshots[-1440:]
        
        return snapshot

    def get_snapshots(
        self,
        since: Optional[datetime] = None,
        limit: int = 100,
    ) -> list[PortfolioSnapshot]:
        """Get portfolio snapshots."""
        snapshots = self._snapshots
        
        if since:
            snapshots = [s for s in snapshots if s.timestamp >= since]
        
        return snapshots[-limit:]

    def get_portfolio_summary(self) -> dict[str, Any]:
        """Get portfolio summary."""
        return {
            "account_id": self._account_info.account_id,
            "net_liquidation": round(self.net_liquidation, 2),
            "cash": round(self.cash, 2),
            "buying_power": round(self.buying_power, 2),
            "positions_value": round(
                sum(pos.market_value for pos in self._positions.values()), 2
            ),
            "position_count": self.position_count,
            "unrealized_pnl": round(self.total_unrealized_pnl, 2),
            "realized_pnl": round(self.total_realized_pnl, 2),
            "daily_pnl": round(self.daily_pnl, 2),
            "positions": [pos.to_dict() for pos in self._positions.values()],
            "updated_at": self._account_info.updated_at.isoformat(),
        }

    def get_positions_by_pnl(self, ascending: bool = False) -> list[Position]:
        """Get positions sorted by unrealized P&L."""
        positions = list(self._positions.values())
        return sorted(positions, key=lambda p: p.unrealized_pnl, reverse=not ascending)

    def get_largest_positions(self, limit: int = 5) -> list[Position]:
        """Get largest positions by market value."""
        positions = list(self._positions.values())
        return sorted(positions, key=lambda p: abs(p.market_value), reverse=True)[:limit]

    def reset_daily_tracking(self) -> None:
        """Reset daily tracking (call at start of trading day)."""
        self._daily_start_value = self.net_liquidation
        logger.info(f"Daily tracking reset. Start value: ${self._daily_start_value:,.2f}")

    async def start_monitoring(self, interval_seconds: int = 60) -> None:
        """Start periodic portfolio monitoring."""
        while True:
            try:
                await self.sync_with_ib()
                self.take_snapshot()
                
                await self._publish_event(EventType.PORTFOLIO_UPDATED, {
                    "summary": self.get_portfolio_summary(),
                })
                
            except Exception as e:
                logger.error(f"Portfolio monitoring error: {e}")
            
            await asyncio.sleep(interval_seconds)

    async def _publish_event(self, event_type: EventType, data: dict) -> None:
        """Publish event to event bus."""
        event = Event(
            event_type=event_type,
            data=data,
            source="PortfolioManager",
        )
        await self._event_bus.publish(event)


_portfolio_manager: Optional[PortfolioManager] = None


def get_portfolio_manager() -> PortfolioManager:
    """Get or create the global portfolio manager."""
    global _portfolio_manager
    if _portfolio_manager is None:
        _portfolio_manager = PortfolioManager()
    return _portfolio_manager
