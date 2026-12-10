"""Pydantic v2 models for account funds, positions, and cash flow endpoints."""

from __future__ import annotations

from pydantic import Field

from huasheng.models.common import HuashengModel


class MarginFundInfo(HuashengModel):
    """Response model for `/trade/TradeQueryMarginFundInfo`."""

    holds_balance: str | None = Field(default=None, alias="holdsBalance")
    asset_balance: str | None = Field(default=None, alias="assetBalance")
    enable_balance: str | None = Field(default=None, alias="enableBalance")
    market_value: str | None = Field(default=None, alias="marketValue")
    cash_on_hold: str | None = Field(default=None, alias="cashOnHold")
    credit_value: str | None = Field(default=None, alias="creditValue")
    credit_line: str | None = Field(default=None, alias="creditLine")
    fetch_balance: str | None = Field(default=None, alias="fetchBalance")
    frozen_balance: str | None = Field(default=None, alias="frozenBalance")
    account_status: str | None = Field(default=None, alias="accountStatus")
    spent_ratio: str | None = Field(default=None, alias="spentRatio")
    current_credit_limit: str | None = Field(default=None, alias="currentCreditLimit")
    max_credit_limit: str | None = Field(default=None, alias="maxCreditLimit")
    unit_credit_limit: str | None = Field(default=None, alias="unitCreditLimit")
    unit_max_credit_limit: str | None = Field(default=None, alias="unitMaxCreditLimit")
    buy_power: str | None = Field(default=None, alias="buyPower")
    buy_power_credit: str | None = Field(default=None, alias="buyPowerCredit")
    buy_power_hk: str | None = Field(default=None, alias="buyPowerHk")
    buy_power_us: str | None = Field(default=None, alias="buyPowerUs")
    buy_power_cn: str | None = Field(default=None, alias="buyPowerCn")
    united_buy_power_hk: str | None = Field(default=None, alias="unitedBuyPowerHk")
    united_buy_power_us: str | None = Field(default=None, alias="unitedBuyPowerUs")
    united_buy_power_cn: str | None = Field(default=None, alias="unitedBuyPowerCn")
    third_buy_power_hk: str | None = Field(default=None, alias="thirdBuyPowerHk")
    third_buy_power_us: str | None = Field(default=None, alias="thirdBuyPowerUs")
    third_buy_power_cn: str | None = Field(default=None, alias="thirdBuyPowerCn")
    buy_power_short_market: str | None = Field(default=None, alias="buyPowerShortMarket")
    buy_power_money: str | None = Field(default=None, alias="buyPowerMoney")


class HoldPosition(HuashengModel):
    """Single held position item returned by `/trade/TradeQueryHoldsList`."""

    stock_name: str | None = Field(default=None, alias="stockName")
    enable_amount: str | None = Field(default=None, alias="enableAmount")
    current_amount: str | None = Field(default=None, alias="currentAmount")
    stock_code: str = Field(default="", alias="stockCode")
    cost_price: str | None = Field(default=None, alias="costPrice")
    last_price: str | None = Field(default=None, alias="lastPrice")
    income_balance: str | None = Field(default=None, alias="incomeBalance")
    market_value: str | None = Field(default=None, alias="marketValue")
    market_value_rate: str | None = Field(default=None, alias="marketValueRate")
    income_ratio: str | None = Field(default=None, alias="incomeRatio")
    day_cost_price: str | None = Field(default=None, alias="dayCostPrice")
    day_income_amount: str | None = Field(default=None, alias="dayInComeAmount")
    day_outcome_amount: str | None = Field(default=None, alias="dayOutComeAmount")
    keep_cost_price: str | None = Field(default=None, alias="keepCostPrice")
    exchange_type: str | None = Field(default=None, alias="exchangeType")


class FundJourItem(HuashengModel):
    """Cash flow journal entry returned by real/history fund jour endpoints."""

    business_balance: str | None = Field(default=None, alias="businessBalance")
    type: str | None = None
    type_desc: str | None = Field(default=None, alias="typeDesc")
    fund_jour_parent_type: str | None = Field(default=None, alias="fundJourParentType")
    time: str | None = None
    query_param_str: str | None = Field(default=None, alias="queryParamStr")


__all__ = [
    "FundJourItem",
    "HoldPosition",
    "MarginFundInfo",
]
