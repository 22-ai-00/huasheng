"""Pydantic v2 models for `/trade/Algo*` algorithmic trading endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from huasheng.models.common import EntrustResult, HuashengModel


class AlgoStrategyParam(HuashengModel):
    """Nested `strategyParam` object for algo orders."""

    orig_start_time: str | None = Field(default=None, alias="origStartTime")
    orig_end_time: str | None = Field(default=None, alias="origEndTime")
    max_volume: str | None = Field(default=None, alias="maxVolume")
    min_amount: str | None = Field(default=None, alias="minAmount")
    sensitivity: str | None = None
    show_qty: str | None = Field(default=None, alias="showQty")
    qty_percent: str | None = Field(default=None, alias="qtyPercent")
    interval: int | None = None


class AlgoOrder(HuashengModel):
    """Master algo order item returned by `/trade/AlgoQueryOrderList`."""

    order_id: str | None = Field(default=None, alias="orderId")
    stock_code: str = Field(default="", alias="stockCode")
    exchange_type: str | None = Field(default=None, alias="exchangeType")
    trade_date: str | None = Field(default=None, alias="tradeDate")
    entrust_type: str | None = Field(default=None, alias="entrustType")
    entrust_price: str | None = Field(default=None, alias="entrustPrice")
    entrust_amount: str | None = Field(default=None, alias="entrustAmount")
    cum_qty: str | None = Field(default=None, alias="cumQty")
    leaves_qty: str | None = Field(default=None, alias="leavesQty")
    status: str | None = None
    entrust_bs: str | None = Field(default=None, alias="entrustBs")
    target_strategy: str | None = Field(default=None, alias="targetStrategy")
    strategy_status: str | None = Field(default=None, alias="strategyStatus")
    strategy_param: AlgoStrategyParam | None = Field(default=None, alias="strategyParam")
    round_lot: str | None = Field(default=None, alias="roundLot")
    sending_time: str | None = Field(default=None, alias="sendingTime")
    transaction_time: str | None = Field(default=None, alias="transactionTime")
    avg_px: str | None = Field(default=None, alias="avgPx")


class AlgoOrderResult(HuashengModel):
    """Result returned by AlgoAddOrder / AlgoCancelOrder / AlgoCancelEntrust / Change / Action."""

    order_id: str | None = Field(default=None, alias="orderId")
    entrust_id: str | None = Field(default=None, alias="entrustId")
    data: str | None = None

    @classmethod
    def from_gateway(cls, payload: Any, *, id_field: str = "order_id") -> AlgoOrderResult:
        res = EntrustResult.from_gateway(payload, id_field=id_field)
        return cls(
            orderId=res.order_id,
            entrustId=res.entrust_id,
            data=res.data,
        )


__all__ = [
    "AlgoOrder",
    "AlgoOrderResult",
    "AlgoStrategyParam",
]
