"""Pydantic v2 models for stock/option orders, conditional orders, margin, and pre-trade APIs."""

from __future__ import annotations

from typing import Any

from pydantic import AliasChoices, Field

from huasheng.models.common import (
    BeforeAndAfterSupport,
    EntrustResult,
    HuashengModel,
    extract_dict,
    extract_list,
)


class BatchCancelFailItem(HuashengModel):
    """Failed cancellation item in `/trade/TradeBatchCancelEntrust`."""

    fail_entrust_id: str | None = Field(default=None, alias="failEntrustId")
    remark: str | None = None


class BatchCancelResult(HuashengModel):
    """Response model for `/trade/TradeBatchCancelEntrust`."""

    success_entrust_id: list[str] = Field(default_factory=list, alias="successEntrustId")
    fail_cancel_entrust: list[BatchCancelFailItem] = Field(
        default_factory=list, alias="failCancelEntrust"
    )


class MaxAvailableAsset(HuashengModel):
    """Response model for `/trade/TradeQueryMaxAvailableAsset`."""

    position_status: str | None = Field(default=None, alias="positionStatus")
    position: str | None = None
    long_open_available: str | None = Field(default=None, alias="longOpenAvailable")
    long_close_available: str | None = Field(default=None, alias="longCloseAvailable")
    cash_available_to_open: str | None = Field(default=None, alias="cashAvailableToOpen")
    margin_available_to_open: str | None = Field(default=None, alias="marginAvailableToOpen")
    cash_and_margin_available_to_open: str | None = Field(
        default=None, alias="cashAndMarginAvailableToOpen"
    )
    cash_available_amount: str | None = Field(default=None, alias="cashAvailableAmount")
    margin_available_amount: str | None = Field(default=None, alias="marginAvailableAmount")
    cash_and_margin_available_amount: str | None = Field(
        default=None, alias="cashAndMarginAvailableAmount"
    )
    short_open_available: str | None = Field(default=None, alias="shortOpenAvailable")
    short_close_available: str | None = Field(default=None, alias="shortCloseAvailable")
    short_close_cash_available: str | None = Field(default=None, alias="shortCloseCashAvailable")
    short_open_pool: str | None = Field(default=None, alias="shortOpenPool")
    short_buy_power: str | None = Field(default=None, alias="shortBuyPower")
    contract_size: str | None = Field(default=None, alias="contractSize")
    united_buy_power_status: str | None = Field(default=None, alias="unitedBuyPowerStatus")
    credit_limit: str | None = Field(default=None, alias="creditLimit")
    option_long_margin_amount: str | None = Field(default=None, alias="optionLongMarginAmount")
    option_short_margin_amount: str | None = Field(default=None, alias="optionShortMarginAmount")


class FareVo(HuashengModel):
    """Fee breakdown attached to entrust/deliver records."""

    fare0: str | None = None
    fare1: str | None = None
    fare2: str | None = None
    fare3: str | None = None
    fare4: str | None = None
    fare5: str | None = None
    fare6: str | None = None
    fare7: str | None = None
    fare8: str | None = None
    fare9: str | None = None
    farex: str | None = None
    faret: str | None = None


class EntrustOrder(HuashengModel):
    """Order/execution record returned by real/history entrust and deliver endpoints."""

    stock_code: str = Field(default="", alias="stockCode")
    stock_name: str | None = Field(default=None, alias="stockName")
    business_price: str | None = Field(default=None, alias="businessPrice")
    entrust_bs: str | None = Field(default=None, alias="entrustBs")
    entrust_price: str | None = Field(default=None, alias="entrustPrice")
    business_balance: str | None = Field(default=None, alias="businessBalance")
    entrust_amount: str | None = Field(default=None, alias="entrustAmount")
    business_amount: str | None = Field(default=None, alias="businessAmount")
    date: str | None = None
    business_time: str | None = Field(default=None, alias="businessTime")
    entrust_time: str | None = Field(default=None, alias="entrustTime")
    query_param_str: str | None = Field(default=None, alias="queryParamStr")
    status_desc: str | None = Field(default=None, alias="statusDesc")
    status: str | None = None
    entrust_id: str | None = Field(default=None, alias="entrustId")
    un_business_amount: str | None = Field(default=None, alias="unBusinessAmount")
    can_be_canceled: int | None = Field(default=None, alias="canBeCanceled")
    entrust_type: str | None = Field(default=None, alias="entrustType")
    opponent_seat: str | None = Field(default=None, alias="opponentSeat")
    entrust_type_num: str | None = Field(default=None, alias="entrustTypeNum")
    remark_type: str | None = Field(default=None, alias="remarkType")
    remark: str | None = None
    fare_vo: FareVo | None = Field(default=None, alias="fareVo")
    exchange_type: str | None = Field(default=None, alias="exchangeType")
    can_be_updated: int | None = Field(default=None, alias="canBeUpdated")
    exchange: str | None = None


DeliverItem = EntrustOrder


class CondOrder(HuashengModel):
    """Conditional order record returned by real/history conditional order endpoints."""

    cond_order_id: str | None = Field(default=None, alias="condOrderId")
    data_type: str | None = Field(default=None, alias="dataType")
    stock_code: str = Field(default="", alias="stockCode")
    stock_name: str | None = Field(default=None, alias="stockName")
    stock_name_tc: str | None = Field(default=None, alias="stockNameTc")
    stock_name_en: str | None = Field(default=None, alias="stockNameEn")
    exchange_type: str | None = Field(default=None, alias="exchangeType")
    entrust_type: str | None = Field(default=None, alias="entrustType")
    session_type: str | None = Field(default=None, alias="sessionType")
    status: str | None = None
    can_be_cancel: str | None = Field(default=None, alias="canBeCancel")
    can_be_modify: str | None = Field(default=None, alias="canBeModify")
    entrust_bs: str | None = Field(default=None, alias="entrustBs")
    entrust_amount: str | None = Field(default=None, alias="entrustAmount")
    create_time: str | None = Field(default=None, alias="createTime")
    start_time: str | None = Field(default=None, alias="startTime")
    end_time: str | None = Field(default=None, alias="endTime")
    error_code: str | None = Field(default=None, alias="errorCode")
    error_msg: str | None = Field(default=None, alias="errorMsg")
    cond_value: str | None = Field(default=None, alias="condValue")
    cond_price: str | None = Field(default=None, alias="condPrice")
    cond_track_type: str | None = Field(default=None, alias="condTrackType")


class CondOrderPage(HuashengModel):
    """Paginated response wrapper for real/history conditional order endpoints."""

    data: list[CondOrder] = Field(default_factory=list)
    cur_page_no: int | None = Field(default=None, alias="curPageNo")
    cur_page_size: int | None = Field(default=None, alias="curPageSize")
    total_pages: int | None = Field(default=None, alias="totalPages")

    @classmethod
    def from_gateway(cls, payload: Any) -> CondOrderPage:
        items = [CondOrder.model_validate(item) for item in extract_list(payload)]
        meta = extract_dict(payload)
        cur_page_no = meta.get("curPageNo")
        cur_page_size = meta.get("curPageSize")
        total_pages = meta.get("totalPages")
        return cls(
            data=items,
            curPageNo=(
                int(cur_page_no)
                if cur_page_no is not None and str(cur_page_no).strip() != ""
                else None
            ),
            curPageSize=(
                int(cur_page_size)
                if cur_page_size is not None and str(cur_page_size).strip() != ""
                else None
            ),
            totalPages=(
                int(total_pages)
                if total_pages is not None and str(total_pages).strip() != ""
                else None
            ),
        )


class MarginRateItem(HuashengModel):
    """Per-currency margin interest rate entry in `/trade/TradeQueryMarginFullInfo`."""

    currency_code: str | None = Field(default=None, alias="currencyCode")
    currency_desc: str | None = Field(default=None, alias="currencyDesc")
    interest_rate_within_mortgage: str | None = Field(
        default=None, alias="interestRateWithinMortgage"
    )


class MarginFullInfo(HuashengModel):
    """Response model for `/trade/TradeQueryMarginFullInfo`."""

    margin_allow: str | None = Field(default=None, alias="marginAllow")
    margin_init_ratio: str | None = Field(default=None, alias="marginInitRatio")
    margin_keep_ratio: str | None = Field(default=None, alias="marginKeepRatio")
    short_allow: str | None = Field(default=None, alias="shortAllow")
    short_init_margin_ratio: str | None = Field(default=None, alias="shortInitMarginRatio")
    short_interest_rate: str | None = Field(default=None, alias="shortInterestRate")
    short_keep_margin_ratio: str | None = Field(default=None, alias="shortKeepMarginRatio")
    short_last_available_qty: str | None = Field(default=None, alias="shortLastAvailableQty")
    rate: list[MarginRateItem] = Field(default_factory=list)


class BuyAmountInfo(HuashengModel):
    """Response model for SDK v2.3.0 `/trade/TradeQueryBuyAmount`."""

    enable_amount: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "enableAmount", "buyAmount", "maxBuyAmount", "enableBuyAmount"
        ),
    )
    cash_enable_amount: str | None = Field(default=None, alias="cashEnableAmount")
    margin_enable_amount: str | None = Field(default=None, alias="marginEnableAmount")


class SellAmountInfo(HuashengModel):
    """Response model for SDK v2.3.0 `/trade/TradeQuerySellAmount`."""

    enable_amount: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "enableAmount", "sellAmount", "maxSellAmount", "enableSellAmount"
        ),
    )


class StockShortInfo(HuashengModel):
    """Response model for SDK v2.3.0 `/trade/TradeQueryStockShortInfo`."""

    stock_code: str | None = Field(default=None, alias="stockCode")
    short_allow: str | None = Field(
        default=None,
        validation_alias=AliasChoices("shortAllow", "allowShort", "isShortAllow"),
    )
    short_pool_amount: str | None = Field(
        default=None,
        validation_alias=AliasChoices("shortLastAvailableQty", "shortPoolAmount", "shortOpenPool"),
    )
    short_interest_rate: str | None = Field(default=None, alias="shortInterestRate")


__all__ = [
    "BatchCancelFailItem",
    "BatchCancelResult",
    "BeforeAndAfterSupport",
    "BuyAmountInfo",
    "CondOrder",
    "CondOrderPage",
    "DeliverItem",
    "EntrustOrder",
    "EntrustResult",
    "FareVo",
    "MarginFullInfo",
    "MarginRateItem",
    "MaxAvailableAsset",
    "SellAmountInfo",
    "StockShortInfo",
]
