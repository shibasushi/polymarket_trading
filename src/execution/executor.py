"""
Order Executor.

Handles the actual submission and management of orders through Interactive Brokers.
"""

import asyncio
from typing import Optional
from uuid import UUID

from ib_insync import (
    Contract,
    IB,
    LimitOrder,
    MarketOrder,
    Order as IBOrder,
    Stock,
    StopLimitOrder,
    StopOrder,
    Trade as IBTrade,
)
from loguru import logger

from config.settings import settings, TradingMode
from src.core.connection import IBConnectionManager, get_connection_manager
from src.core.events import Event, EventBus, EventType, get_event_bus
from src.core.exceptions import ExecutionError, OrderError
from src.data.models import OrderSide, OrderStatus, OrderType, TradeOrder
from src.execution.order_manager import OrderManager, get_order_manager


class OrderExecutor:
    """
    Executes orders through Interactive Brokers.
    
    Features:
    - Order submission (market, limit, stop, stop-limit)
    - Order modification
    - Order cancellation
    - Bracket order support
    - Fill monitoring
    """

    def __init__(
        self,
        connection_manager: Optional[IBConnectionManager] = None,
        order_manager: Optional[OrderManager] = None,
        event_bus: Optional[EventBus] = None,
    ):
        self._connection = connection_manager or get_connection_manager()
        self._order_manager = order_manager or get_order_manager()
        self._event_bus = event_bus or get_event_bus()
        
        self._ib_trades: dict[int, IBTrade] = {}
        self._setup_callbacks()

    @property
    def ib(self) -> IB:
        """Get the IB instance."""
        return self._connection.ib

    def _setup_callbacks(self) -> None:
        """Setup IB trade callbacks."""
        self.ib.orderStatusEvent += self._on_order_status
        self.ib.execDetailsEvent += self._on_execution
        self.ib.commissionReportEvent += self._on_commission

    def _create_contract(
        self,
        symbol: str,
        exchange: str = "SMART",
        currency: str = "USD",
    ) -> Stock:
        """Create a stock contract."""
        return Stock(symbol, exchange, currency)

    def _create_ib_order(self, order: TradeOrder) -> IBOrder:
        """Convert TradeOrder to IB Order."""
        action = "BUY" if order.side == OrderSide.BUY else "SELL"
        
        if order.order_type == OrderType.MARKET:
            ib_order = MarketOrder(action, order.quantity)
        elif order.order_type == OrderType.LIMIT:
            ib_order = LimitOrder(action, order.quantity, order.limit_price)
        elif order.order_type == OrderType.STOP:
            ib_order = StopOrder(action, order.quantity, order.stop_price)
        elif order.order_type == OrderType.STOP_LIMIT:
            ib_order = StopLimitOrder(
                action,
                order.quantity,
                order.limit_price,
                order.stop_price,
            )
        else:
            ib_order = MarketOrder(action, order.quantity)

        ib_order.tif = order.time_in_force
        
        return ib_order

    async def submit_order(
        self,
        order: TradeOrder,
        exchange: str = "SMART",
        currency: str = "USD",
    ) -> bool:
        """
        Submit an order to IB.
        
        Args:
            order: Order to submit
            exchange: Exchange routing
            currency: Currency
            
        Returns:
            True if order submitted successfully
        """
        if not self._connection.is_connected:
            raise ExecutionError("Not connected to IB")

        if settings.trading_mode == TradingMode.PAPER:
            logger.info(f"[PAPER] Submitting order: {order.symbol} {order.side.value}")

        try:
            contract = self._create_contract(order.symbol, exchange, currency)
            qualified = await self.ib.qualifyContractsAsync(contract)
            if not qualified:
                raise OrderError(f"Failed to qualify contract for {order.symbol}")
            
            contract = qualified[0]

            ib_order = self._create_ib_order(order)

            trade = self.ib.placeOrder(contract, ib_order)

            self._ib_trades[trade.order.orderId] = trade
            self._order_manager.link_ib_order(order.order_id, trade.order.orderId)

            await self._order_manager.update_status(
                order.order_id,
                OrderStatus.SUBMITTED,
            )

            await self._publish_event(EventType.ORDER_SUBMITTED, {
                "order": order.to_dict(),
                "ib_order_id": trade.order.orderId,
            })

            logger.info(
                f"Order submitted: {order.order_id} -> IB order {trade.order.orderId}"
            )
            return True

        except Exception as e:
            logger.error(f"Order submission failed: {e}")
            await self._order_manager.update_status(
                order.order_id,
                OrderStatus.ERROR,
            )
            raise ExecutionError(f"Order submission failed: {e}")

    async def submit_bracket_order(
        self,
        symbol: str,
        side: OrderSide,
        quantity: int,
        entry_price: float,
        take_profit_price: float,
        stop_loss_price: float,
        strategy_id: Optional[str] = None,
    ) -> tuple[TradeOrder, TradeOrder, TradeOrder]:
        """
        Submit a bracket order (entry + take profit + stop loss).
        
        Args:
            symbol: Stock symbol
            side: Entry side
            quantity: Number of shares
            entry_price: Entry limit price
            take_profit_price: Take profit price
            stop_loss_price: Stop loss price
            strategy_id: Originating strategy
            
        Returns:
            Tuple of (entry_order, take_profit_order, stop_loss_order)
        """
        if not self._connection.is_connected:
            raise ExecutionError("Not connected to IB")

        try:
            contract = self._create_contract(symbol)
            qualified = await self.ib.qualifyContractsAsync(contract)
            if not qualified:
                raise OrderError(f"Failed to qualify contract for {symbol}")
            
            contract = qualified[0]

            parent_action = "BUY" if side == OrderSide.BUY else "SELL"
            child_action = "SELL" if side == OrderSide.BUY else "BUY"

            bracket = self.ib.bracketOrder(
                action=parent_action,
                quantity=quantity,
                limitPrice=entry_price,
                takeProfitPrice=take_profit_price,
                stopLossPrice=stop_loss_price,
            )

            parent, take_profit, stop_loss = bracket

            trades = []
            for ib_order in bracket:
                trade = self.ib.placeOrder(contract, ib_order)
                trades.append(trade)

            entry_order = self._order_manager.create_order(
                symbol=symbol,
                side=side,
                quantity=quantity,
                order_type=OrderType.LIMIT,
                limit_price=entry_price,
                strategy_id=strategy_id,
                notes="Bracket entry",
            )
            self._order_manager.link_ib_order(entry_order.order_id, trades[0].order.orderId)

            tp_side = OrderSide.SELL if side == OrderSide.BUY else OrderSide.BUY
            tp_order = self._order_manager.create_order(
                symbol=symbol,
                side=tp_side,
                quantity=quantity,
                order_type=OrderType.LIMIT,
                limit_price=take_profit_price,
                strategy_id=strategy_id,
                notes="Bracket take profit",
            )
            tp_order.parent_order_id = entry_order.order_id
            self._order_manager.link_ib_order(tp_order.order_id, trades[1].order.orderId)

            sl_order = self._order_manager.create_order(
                symbol=symbol,
                side=tp_side,
                quantity=quantity,
                order_type=OrderType.STOP,
                stop_price=stop_loss_price,
                strategy_id=strategy_id,
                notes="Bracket stop loss",
            )
            sl_order.parent_order_id = entry_order.order_id
            self._order_manager.link_ib_order(sl_order.order_id, trades[2].order.orderId)

            logger.info(f"Bracket order submitted for {symbol}")
            return entry_order, tp_order, sl_order

        except Exception as e:
            logger.error(f"Bracket order submission failed: {e}")
            raise ExecutionError(f"Bracket order failed: {e}")

    async def cancel_order(self, order_id: UUID) -> bool:
        """
        Cancel an order.
        
        Args:
            order_id: Order to cancel
            
        Returns:
            True if cancellation sent
        """
        order = self._order_manager.get_order(order_id)
        if not order:
            raise OrderError(f"Order not found: {order_id}")

        if not order.ib_order_id:
            raise OrderError(f"Order not submitted to IB: {order_id}")

        ib_trade = self._ib_trades.get(order.ib_order_id)
        if not ib_trade:
            raise OrderError(f"IB trade not found: {order.ib_order_id}")

        try:
            self.ib.cancelOrder(ib_trade.order)
            logger.info(f"Cancellation sent for order {order_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to cancel order: {e}")
            raise ExecutionError(f"Cancel failed: {e}")

    async def modify_order(
        self,
        order_id: UUID,
        new_quantity: Optional[int] = None,
        new_limit_price: Optional[float] = None,
    ) -> bool:
        """
        Modify an existing order.
        
        Args:
            order_id: Order to modify
            new_quantity: New quantity
            new_limit_price: New limit price
            
        Returns:
            True if modification sent
        """
        order = self._order_manager.get_order(order_id)
        if not order:
            raise OrderError(f"Order not found: {order_id}")

        if not order.ib_order_id:
            raise OrderError(f"Order not submitted to IB: {order_id}")

        ib_trade = self._ib_trades.get(order.ib_order_id)
        if not ib_trade:
            raise OrderError(f"IB trade not found: {order.ib_order_id}")

        try:
            ib_order = ib_trade.order
            if new_quantity:
                ib_order.totalQuantity = new_quantity
            if new_limit_price:
                ib_order.lmtPrice = new_limit_price

            self.ib.placeOrder(ib_trade.contract, ib_order)

            await self._publish_event(EventType.ORDER_MODIFIED, {
                "order_id": str(order_id),
                "new_quantity": new_quantity,
                "new_limit_price": new_limit_price,
            })

            logger.info(f"Order modified: {order_id}")
            return True

        except Exception as e:
            logger.error(f"Failed to modify order: {e}")
            raise ExecutionError(f"Modify failed: {e}")

    def _on_order_status(
        self,
        trade: IBTrade,
    ) -> None:
        """Handle IB order status updates."""
        order = self._order_manager.get_order_by_ib_id(trade.order.orderId)
        if not order:
            return

        status_map = {
            "Submitted": OrderStatus.SUBMITTED,
            "PreSubmitted": OrderStatus.SUBMITTED,
            "Filled": OrderStatus.FILLED,
            "Cancelled": OrderStatus.CANCELLED,
            "ApiCancelled": OrderStatus.CANCELLED,
            "PendingSubmit": OrderStatus.PENDING,
            "PendingCancel": OrderStatus.PENDING,
            "Inactive": OrderStatus.ERROR,
        }

        ib_status = trade.orderStatus.status
        new_status = status_map.get(ib_status, OrderStatus.PENDING)

        asyncio.create_task(self._order_manager.update_status(
            order.order_id,
            new_status,
            filled_quantity=int(trade.orderStatus.filled),
            avg_fill_price=trade.orderStatus.avgFillPrice or None,
        ))

    def _on_execution(
        self,
        trade: IBTrade,
        fill,
    ) -> None:
        """Handle execution details."""
        order = self._order_manager.get_order_by_ib_id(trade.order.orderId)
        if not order:
            return

        logger.info(
            f"Execution: {fill.contract.symbol} {fill.execution.side} "
            f"{fill.execution.shares} @ {fill.execution.price}"
        )

    def _on_commission(self, trade: IBTrade, fill, report) -> None:
        """Handle commission report."""
        order = self._order_manager.get_order_by_ib_id(trade.order.orderId)
        if not order:
            return

        asyncio.create_task(self._order_manager.update_status(
            order.order_id,
            order.status,
            commission=report.commission,
        ))

    async def _publish_event(self, event_type: EventType, data: dict) -> None:
        """Publish event to event bus."""
        event = Event(
            event_type=event_type,
            data=data,
            source="OrderExecutor",
        )
        await self._event_bus.publish(event)

    def get_open_trades(self) -> list[IBTrade]:
        """Get all open IB trades."""
        return self.ib.openTrades()

    def get_positions(self) -> list:
        """Get current IB positions."""
        return self.ib.positions()


_order_executor: Optional[OrderExecutor] = None


def get_order_executor() -> OrderExecutor:
    """Get or create the global order executor."""
    global _order_executor
    if _order_executor is None:
        _order_executor = OrderExecutor()
    return _order_executor
