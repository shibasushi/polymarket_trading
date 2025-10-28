"""
Order Management System.

Tracks order lifecycle, provides order state management, and maintains order history.
"""

import asyncio
from collections import defaultdict
from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from loguru import logger

from src.core.events import Event, EventBus, EventType, get_event_bus
from src.data.models import (
    OrderSide,
    OrderStatus,
    OrderType,
    Trade,
    TradeOrder,
)


class OrderManager:
    """
    Manages order tracking and state.
    
    Features:
    - Order lifecycle management
    - Order status tracking
    - Fill tracking
    - Order history
    - Bracket order support
    """

    def __init__(self, event_bus: Optional[EventBus] = None):
        self._event_bus = event_bus or get_event_bus()
        
        self._orders: dict[UUID, TradeOrder] = {}
        self._ib_to_internal: dict[int, UUID] = {}
        self._pending_orders: dict[UUID, TradeOrder] = {}
        self._filled_orders: dict[UUID, TradeOrder] = {}
        self._cancelled_orders: dict[UUID, TradeOrder] = {}
        self._trades: list[Trade] = []
        
        self._order_callbacks: dict[UUID, list[Callable]] = defaultdict(list)
        self._fill_callbacks: list[Callable] = []

    def create_order(
        self,
        symbol: str,
        side: OrderSide,
        quantity: int,
        order_type: OrderType = OrderType.MARKET,
        limit_price: Optional[float] = None,
        stop_price: Optional[float] = None,
        time_in_force: str = "DAY",
        strategy_id: Optional[str] = None,
        notes: str = "",
    ) -> TradeOrder:
        """
        Create a new order.
        
        Args:
            symbol: Stock symbol
            side: Buy or sell
            quantity: Number of shares
            order_type: Order type
            limit_price: Limit price for limit orders
            stop_price: Stop price for stop orders
            time_in_force: Time in force (DAY, GTC, IOC, etc.)
            strategy_id: Originating strategy ID
            notes: Order notes
            
        Returns:
            Created TradeOrder object
        """
        order = TradeOrder(
            symbol=symbol,
            side=side,
            quantity=quantity,
            order_type=order_type,
            limit_price=limit_price,
            stop_price=stop_price,
            time_in_force=time_in_force,
            strategy_id=strategy_id,
            notes=notes,
            status=OrderStatus.PENDING,
        )
        
        self._orders[order.order_id] = order
        self._pending_orders[order.order_id] = order
        
        logger.info(
            f"Order created: {order.order_id} - {symbol} {side.value} "
            f"{quantity} @ {order_type.value}"
        )
        
        return order

    def get_order(self, order_id: UUID) -> Optional[TradeOrder]:
        """Get order by ID."""
        return self._orders.get(order_id)

    def get_order_by_ib_id(self, ib_order_id: int) -> Optional[TradeOrder]:
        """Get order by IB order ID."""
        internal_id = self._ib_to_internal.get(ib_order_id)
        if internal_id:
            return self._orders.get(internal_id)
        return None

    def link_ib_order(self, order_id: UUID, ib_order_id: int) -> None:
        """Link internal order ID to IB order ID."""
        self._ib_to_internal[ib_order_id] = order_id
        order = self._orders.get(order_id)
        if order:
            order.ib_order_id = ib_order_id
            logger.debug(f"Linked order {order_id} to IB order {ib_order_id}")

    async def update_status(
        self,
        order_id: UUID,
        status: OrderStatus,
        filled_quantity: Optional[int] = None,
        avg_fill_price: Optional[float] = None,
        commission: Optional[float] = None,
    ) -> None:
        """
        Update order status.
        
        Args:
            order_id: Order ID
            status: New status
            filled_quantity: Updated fill quantity
            avg_fill_price: Average fill price
            commission: Commission paid
        """
        order = self._orders.get(order_id)
        if not order:
            logger.warning(f"Order not found: {order_id}")
            return

        old_status = order.status
        order.status = status
        order.updated_at = datetime.utcnow()

        if filled_quantity is not None:
            order.filled_quantity = filled_quantity
        if avg_fill_price is not None:
            order.avg_fill_price = avg_fill_price
        if commission is not None:
            order.commission = commission

        if order_id in self._pending_orders:
            del self._pending_orders[order_id]

        if status == OrderStatus.FILLED:
            self._filled_orders[order_id] = order
            await self._publish_event(EventType.ORDER_FILLED, {
                "order": order.to_dict(),
            })
            self._record_trade(order)
        elif status == OrderStatus.PARTIALLY_FILLED:
            await self._publish_event(EventType.ORDER_PARTIALLY_FILLED, {
                "order": order.to_dict(),
            })
        elif status == OrderStatus.CANCELLED:
            self._cancelled_orders[order_id] = order
            await self._publish_event(EventType.ORDER_CANCELLED, {
                "order": order.to_dict(),
            })
        elif status == OrderStatus.REJECTED:
            await self._publish_event(EventType.ORDER_REJECTED, {
                "order": order.to_dict(),
            })
        elif status == OrderStatus.ACCEPTED:
            await self._publish_event(EventType.ORDER_ACCEPTED, {
                "order": order.to_dict(),
            })

        for callback in self._order_callbacks[order_id]:
            try:
                callback(order)
            except Exception as e:
                logger.error(f"Order callback error: {e}")

        logger.info(
            f"Order {order_id} status: {old_status.name} -> {status.name}"
        )

    def _record_trade(self, order: TradeOrder) -> None:
        """Record a completed trade from a filled order."""
        trade = Trade(
            symbol=order.symbol,
            side=order.side,
            quantity=order.filled_quantity,
            price=order.avg_fill_price or 0,
            commission=order.commission,
            executed_at=datetime.utcnow(),
            order_id=order.order_id,
            strategy_id=order.strategy_id,
        )
        self._trades.append(trade)
        
        for callback in self._fill_callbacks:
            try:
                callback(trade)
            except Exception as e:
                logger.error(f"Fill callback error: {e}")

        logger.info(
            f"Trade recorded: {trade.symbol} {trade.side.value} "
            f"{trade.quantity} @ {trade.price}"
        )

    async def cancel_order(self, order_id: UUID) -> bool:
        """
        Request order cancellation.
        
        Args:
            order_id: Order to cancel
            
        Returns:
            True if cancellation requested
        """
        order = self._orders.get(order_id)
        if not order:
            logger.warning(f"Cannot cancel: order not found {order_id}")
            return False

        if not order.is_active:
            logger.warning(f"Cannot cancel: order not active {order_id}")
            return False

        logger.info(f"Cancellation requested for order {order_id}")
        return True

    def add_order_callback(
        self,
        order_id: UUID,
        callback: Callable[[TradeOrder], None],
    ) -> None:
        """Add callback for order status updates."""
        self._order_callbacks[order_id].append(callback)

    def add_fill_callback(self, callback: Callable[[Trade], None]) -> None:
        """Add callback for trade fills."""
        self._fill_callbacks.append(callback)

    def get_pending_orders(
        self,
        symbol: Optional[str] = None,
        strategy_id: Optional[str] = None,
    ) -> list[TradeOrder]:
        """Get all pending orders, optionally filtered."""
        orders = list(self._pending_orders.values())
        
        if symbol:
            orders = [o for o in orders if o.symbol == symbol]
        if strategy_id:
            orders = [o for o in orders if o.strategy_id == strategy_id]
        
        return orders

    def get_filled_orders(
        self,
        symbol: Optional[str] = None,
        strategy_id: Optional[str] = None,
        since: Optional[datetime] = None,
    ) -> list[TradeOrder]:
        """Get filled orders, optionally filtered."""
        orders = list(self._filled_orders.values())
        
        if symbol:
            orders = [o for o in orders if o.symbol == symbol]
        if strategy_id:
            orders = [o for o in orders if o.strategy_id == strategy_id]
        if since:
            orders = [o for o in orders if o.updated_at >= since]
        
        return orders

    def get_trades(
        self,
        symbol: Optional[str] = None,
        strategy_id: Optional[str] = None,
        since: Optional[datetime] = None,
    ) -> list[Trade]:
        """Get trades, optionally filtered."""
        trades = self._trades.copy()
        
        if symbol:
            trades = [t for t in trades if t.symbol == symbol]
        if strategy_id:
            trades = [t for t in trades if t.strategy_id == strategy_id]
        if since:
            trades = [t for t in trades if t.executed_at >= since]
        
        return trades

    def get_daily_pnl(self) -> float:
        """Calculate today's realized P&L."""
        today = datetime.utcnow().date()
        today_trades = [
            t for t in self._trades
            if t.executed_at.date() == today
        ]
        
        pnl = 0.0
        for trade in today_trades:
            if trade.side == OrderSide.SELL:
                pnl += trade.value - trade.commission
            else:
                pnl -= trade.value + trade.commission
        
        return pnl

    def get_statistics(self) -> dict:
        """Get order statistics."""
        total_orders = len(self._orders)
        pending = len(self._pending_orders)
        filled = len(self._filled_orders)
        cancelled = len(self._cancelled_orders)
        
        return {
            "total_orders": total_orders,
            "pending_orders": pending,
            "filled_orders": filled,
            "cancelled_orders": cancelled,
            "total_trades": len(self._trades),
            "daily_pnl": self.get_daily_pnl(),
        }

    async def _publish_event(self, event_type: EventType, data: dict) -> None:
        """Publish event to event bus."""
        event = Event(
            event_type=event_type,
            data=data,
            source="OrderManager",
        )
        await self._event_bus.publish(event)


_order_manager: Optional[OrderManager] = None


def get_order_manager() -> OrderManager:
    """Get or create the global order manager."""
    global _order_manager
    if _order_manager is None:
        _order_manager = OrderManager()
    return _order_manager
