"""Pydantic v2 models for `/trade/Futures*` futures trading endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from huasheng.models.common import (
    EntrustResult,
    HuashengModel,
    extract_dict,
    extract_list,
)


class FuturesFundInfo(HuashengModel):
    """Futures account fund info (`fundInfo` container)."""

    asset_balance: str | None = Field(default=None, alias="assetBalance")
    enable_balance: str | None = Field(default=None, alias="enableBalance")
    margin_call: str | None = Field(default=None, alias="marginCall")
    income_balance: str | None = Field(default=None, alias="incomeBalance")
    cash_bal: str | None = Field(default=None, alias="cashBal")
    i_margin: str | None = Field(default=None, alias="iMargin")
    m_margin: str | None = Field(default=None, alias="mMargin")
    margin_level: str | None = Field(default=None, alias="marginLevel")
    max_margin: str | None = Field(default=None, alias="maxMargin")
    credit_limit: str | None = Field(default=None, alias="creditLimit")
    ctrl_level: str | None = Field(default=None, alias="ctrlLevel")
    margin_class: str | None = Field(default=None, alias="marginClass")
    ae_id: str | None = Field(default=None, alias="aeId")
    cash_bal_hkd: str | None = Field(default=None, alias="cashBalHKD")
    cash_bal_usd: str | None = Field(default=None, alias="cashBalUSD")
    cyc_rate_usd_to_hsd: str | None = Field(default=None, alias="cycRateUSDtoHSD")
    margin_status: str | None = Field(default=None, alias="marginStatus")
    status_percent: str | None = Field(default=None, alias="statusPercent")
    close_profit: str | None = Field(default=None, alias="closeProfit")
    cash_bal_cnh: str | None = Field(default=None, alias="cashBalCNH")


class FuturesHoldPosition(HuashengModel):
    """Single futures position item in `/trade/FuturesQueryHoldsList`."""

    stock_name: str | None = Field(default=None, alias="stockName")
    stock_code: str = Field(default="", alias="stockCode")
    last_day_qty: str | None = Field(default=None, alias="lastDayQty")
    last_day_price: str | None = Field(default=None, alias="lastDayPrice")
    dep_qty: str | None = Field(default=None, alias="depQty")
    day_long_qty: str | None = Field(default=None, alias="dayLongQty")
    day_long_price: str | None = Field(default=None, alias="dayLongPrice")
    day_short_qty: str | None = Field(default=None, alias="dayShortQty")
    day_short_price: str | None = Field(default=None, alias="dayShortPrice")
    day_net_qty: str | None = Field(default=None, alias="dayNetQty")
    day_net_price: str | None = Field(default=None, alias="dayNetPrice")
    current_qty: str | None = Field(default=None, alias="currentQty")
    cost_price: str | None = Field(default=None, alias="costPrice")
    last_price: str | None = Field(default=None, alias="lastPrice")
    pre_close_price: str | None = Field(default=None, alias="preClosePrice")
    profit_loss: str | None = Field(default=None, alias="profitLoss")
    ccy_rate: str | None = Field(default=None, alias="ccyRate")
    contract_value: str | None = Field(default=None, alias="contractValue")
    profit_loss_base_ccy: str | None = Field(default=None, alias="profitLossBaseCcy")
    ccy: str | None = None
    data_type: str | None = Field(default=None, alias="dataType")
    close_profit: str | None = Field(default=None, alias="closeProfit")
    close_profit_hkd: str | None = Field(default=None, alias="closeProfitHKD")


class FuturesHoldsResponse(HuashengModel):
    """Combined fund info + positions list returned by `/trade/FuturesQueryHoldsList`."""

    fund_info: FuturesFundInfo | None = Field(default=None, alias="fundInfo")
    holds_list: list[FuturesHoldPosition] = Field(default_factory=list, alias="holdsList")

    @classmethod
    def from_gateway(cls, payload: Any) -> FuturesHoldsResponse:
        fund_raw = extract_dict(payload, key="fundInfo")
        fund_info = FuturesFundInfo.model_validate(fund_raw) if fund_raw else None
        holds = [
            FuturesHoldPosition.model_validate(item)
            for item in extract_list(payload, key="holdsList")
        ]
        return cls(fundInfo=fund_info, holdsList=holds)


class FuturesMaxBuySellAmount(HuashengModel):
    """Response model for `/trade/FuturesQueryMaxBuySellAmount`."""

    position_status: int | None = Field(default=None, alias="positionStatus")
    max_buy_amount: int | None = Field(default=None, alias="maxBuyAmount")
    max_sell_amount: int | None = Field(default=None, alias="maxSellAmount")
    initial_margin: str | None = Field(default=None, alias="initialMargin")
    ccy: str | None = None


class FuturesProductInfo(HuashengModel):
    """Single contract product spec returned by `/trade/FuturesQueryProductInfo`."""

    prod_code: str | None = Field(default=None, alias="prodCode")
    inst_code: str | None = Field(default=None, alias="instCode")
    lot_size: int | None = Field(default=None, alias="lotSize")
    dec_in_price: int | None = Field(default=None, alias="decInPrice")
    contract_size: str | None = Field(default=None, alias="contractSize")
    price_decimal_point: str | None = Field(default=None, alias="priceDecimalPoint")
    expiry_date: str | None = Field(default=None, alias="expiryDate")
    is_support_t1: int | None = Field(default=None, alias="isSupportT1")


class FuturesEntrustOrder(HuashengModel):
    """Futures order/execution record returned by real/history entrust and deliver endpoints."""

    stock_code: str = Field(default="", alias="stockCode")
    stock_name: str | None = Field(default=None, alias="stockName")
    business_price: str | None = Field(default=None, alias="businessPrice")
    entrust_bs: str | None = Field(default=None, alias="entrustBs")
    entrust_price: str | None = Field(default=None, alias="entrustPrice")
    entrust_amount: str | None = Field(default=None, alias="entrustAmount")
    business_amount: str | None = Field(default=None, alias="businessAmount")
    date: str | None = None
    business_time: str | None = Field(default=None, alias="businessTime")
    entrust_time: str | None = Field(default=None, alias="entrustTime")
    query_param_str: str | None = Field(default=None, alias="queryParamStr")
    status_desc: str | None = Field(default=None, alias="statusDesc")
    status: str | None = None
    entrust_id: str | None = Field(default=None, alias="entrustId")
    can_be_canceled: int | None = Field(default=None, alias="canBeCanceled")
    entrust_type: str | None = Field(default=None, alias="entrustType")
    entrust_type_num: str | None = Field(default=None, alias="entrustTypeNum")
    is_valid: int | None = Field(default=None, alias="isValid")
    can_be_updated: int | None = Field(default=None, alias="canBeUpdated")
    valid_type: str | None = Field(default=None, alias="validType")
    valid_type_desc: str | None = Field(default=None, alias="validTypeDesc")
    order_options: int | None = Field(default=None, alias="orderOptions")
    valid_time: str | None = Field(default=None, alias="validTime")


FuturesDeliverItem = FuturesEntrustOrder


class FuturesHistoryPage(HuashengModel):
    """Paginated response wrapper for futures history entrust/deliver endpoints."""

    data: list[FuturesEntrustOrder] = Field(default_factory=list)
    cur_page_no: int | None = Field(default=None, alias="curPageNo")
    cur_page_size: int | None = Field(default=None, alias="curPageSize")
    total_page_no: int | None = Field(default=None, alias="totalPageNo")
    last_page: int | None = Field(default=None, alias="lastPage")

    @classmethod
    def from_gateway(cls, payload: Any) -> FuturesHistoryPage:
        items = [FuturesEntrustOrder.model_validate(item) for item in extract_list(payload)]
        meta = extract_dict(payload)
        cur_page_no = meta.get("curPageNo")
        cur_page_size = meta.get("curPageSize")
        total_page_no = meta.get("totalPageNo")
        last_page = meta.get("lastPage")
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
            totalPageNo=(
                int(total_page_no)
                if total_page_no is not None and str(total_page_no).strip() != ""
                else None
            ),
            lastPage=(
                int(last_page)
                if last_page is not None and str(last_page).strip() != ""
                else None
            ),
        )


class FuturesOrderResult(HuashengModel):
    """Result for FuturesEntrust / FuturesCancelEntrust / FuturesModifyEntrust."""

    entrust_id: str | None = Field(default=None, alias="entrustId")
    data: str | None = None

    @classmethod
    def from_gateway(cls, payload: Any) -> FuturesOrderResult:
        res = EntrustResult.from_gateway(payload, id_field="entrust_id")
        return cls(entrustId=res.entrust_id, data=res.data)


__all__ = [
    "FuturesDeliverItem",
    "FuturesEntrustOrder",
    "FuturesFundInfo",
    "FuturesHistoryPage",
    "FuturesHoldPosition",
    "FuturesHoldsResponse",
    "FuturesMaxBuySellAmount",
    "FuturesOrderResult",
    "FuturesProductInfo",
]
