"""Black-box tests for GatewayTransport resilience, typed errors, and ADR-0003 invariant."""

from __future__ import annotations

import pytest

from huasheng.config import HuashengConfig
from huasheng.constants import MUTATION_ROUTES, Routes
from huasheng.errors import (
    AmbiguousOrderError,
    AuthError,
    GatewayError,
    UpstreamError,
    ValidationError,
)
from huasheng.transport import GatewayTransport, is_mutation_route
from tests.mock_gateway import MockGateway


def test_mutation_routes_closed_set_count_and_aliases() -> None:
    assert len(MUTATION_ROUTES) == 12
    for route in sorted(MUTATION_ROUTES):
        assert is_mutation_route(route) is True
        assert is_mutation_route(f"{route}Request") is True
        assert is_mutation_route(f"{route}RequestMsgType") is True
    assert is_mutation_route(Routes.HQ_BASIC_QOT) is False
    assert is_mutation_route(Routes.TRADE_QUERY_REAL_ENTRUST_LIST) is False


@pytest.mark.parametrize("transient_code", ["1011", "1015", "1018"])
def test_readonly_route_retries_on_transient_error_codes(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    transient_code: str,
) -> None:
    mock_gateway.enqueue_response(
        Routes.HQ_BASIC_QOT,
        ok=False,
        err=f"{transient_code} transient gateway error",
    )
    mock_gateway.enqueue_response(
        Routes.HQ_BASIC_QOT,
        ok=True,
        data={"basicQot": [{"lastPrice": 400.0}]},
    )

    with GatewayTransport(gateway_config, retry_backoff=0.005) as transport:
        data = transport.post(
            Routes.HQ_BASIC_QOT,
            {"securities": [{"dataType": 10000, "code": "00700.HK"}]},
        )

    assert data["basicQot"][0]["lastPrice"] == 400.0
    reqs = mock_gateway.requests_for(Routes.HQ_BASIC_QOT)
    assert len(reqs) == 2
    assert reqs[0].timeout_sec == 2
    assert reqs[0].params == {"securities": [{"dataType": 10000, "code": "00700.HK"}]}


def test_readonly_route_retries_on_timeout_then_succeeds(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    cfg = gateway_config.model_copy(update={"timeout": 0.15, "read_retries": 2})
    mock_gateway.enqueue_response(Routes.HS_QUERY_RATE_LIST, delay_sec=0.35, data={"ok": 1})
    mock_gateway.enqueue_response(Routes.HS_QUERY_RATE_LIST, data={"usdRate": "7.80"})

    with GatewayTransport(cfg, retry_backoff=0.005) as transport:
        data = transport.post(Routes.HS_QUERY_RATE_LIST, {"rateType": "0"})

    assert data["usdRate"] == "7.80"
    assert len(mock_gateway.requests_for(Routes.HS_QUERY_RATE_LIST)) == 2


def test_readonly_route_exhausted_retries_raises_gateway_error(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    cfg = gateway_config.model_copy(update={"timeout": 0.12, "read_retries": 1})
    mock_gateway.enqueue_response(Routes.HS_QUERY_RATE_LIST, delay_sec=0.30)
    mock_gateway.enqueue_response(Routes.HS_QUERY_RATE_LIST, delay_sec=0.30)

    with (
        GatewayTransport(cfg, retry_backoff=0.005) as transport,
        pytest.raises(GatewayError),
    ):
        transport.post(Routes.HS_QUERY_RATE_LIST, {"rateType": "0"})

    assert len(mock_gateway.requests_for(Routes.HS_QUERY_RATE_LIST)) == 2


@pytest.mark.parametrize("route", sorted(MUTATION_ROUTES))
def test_adr0003_mutation_routes_strictly_single_attempt_on_timeout(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    route: str,
) -> None:
    """ADR-0003: ALL 12 mutation routes issue <=1 attempt on timeout & raise AmbiguousOrderError."""
    cfg = gateway_config.model_copy(update={"timeout": 0.12, "read_retries": 5})
    mock_gateway.enqueue_response(route, delay_sec=0.30, data={"entrustId": "SHOULD-NOT-RETRY"})
    mock_gateway.enqueue_response(route, ok=True, data={"entrustId": "SECOND-ATTEMPT-BUG"})

    with GatewayTransport(cfg, retry_backoff=0.005) as transport:
        with pytest.raises(AmbiguousOrderError) as exc_info:
            transport.post(route, {"stockCode": "00700.HK", "password": "secret"})
        err = exc_info.value
        assert err.route == route
        assert err.hint is not None and "before resubmitting" in err.hint
        assert err.details["params"]["password"] == "***"

    assert len(mock_gateway.requests_for(route)) == 1


@pytest.mark.parametrize("route", sorted(MUTATION_ROUTES))
def test_adr0003_mutation_routes_strictly_single_attempt_on_connection_drop(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
    route: str,
) -> None:
    """ADR-0003: ALL 12 mutation routes issue <=1 attempt on drop & raise AmbiguousOrderError."""
    cfg = gateway_config.model_copy(update={"timeout": 1.0, "read_retries": 5})
    mock_gateway.enqueue_response(route, drop_connection=True)
    mock_gateway.enqueue_response(route, ok=True, data={"entrustId": "SECOND-ATTEMPT-BUG"})

    with (
        GatewayTransport(cfg, retry_backoff=0.005) as transport,
        pytest.raises(AmbiguousOrderError) as exc_info,
    ):
        transport.post(route, {"stockCode": "00700.HK"})

    assert exc_info.value.route == route
    assert len(mock_gateway.requests_for(route)) == 1


def test_mutation_route_does_not_retry_transient_1015_or_500(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    cfg = gateway_config.model_copy(update={"read_retries": 3})
    mock_gateway.enqueue_response(Routes.TRADE_ENTRUST, ok=False, err="1015 interface timeout")
    mock_gateway.enqueue_response(Routes.TRADE_ENTRUST, ok=True, data={"entrustId": "E-2"})

    with (
        GatewayTransport(cfg, retry_backoff=0.005) as transport,
        pytest.raises(UpstreamError) as exc_info,
    ):
        transport.post(Routes.TRADE_ENTRUST, {"stockCode": "00700.HK"})

    assert exc_info.value.code == "1015"
    assert len(mock_gateway.requests_for(Routes.TRADE_ENTRUST)) == 1


def test_typed_error_mapping(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    with GatewayTransport(gateway_config, retry_backoff=0.005) as transport:
        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_HOLDS_LIST,
            ok=False,
            err="1012 user not logged in",
        )
        with pytest.raises(AuthError) as auth_exc:
            transport.post(Routes.TRADE_QUERY_HOLDS_LIST, {})
        assert auth_exc.value.exit_code == 3
        assert auth_exc.value.code == "1012"

        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_HOLDS_LIST,
            ok=False,
            err="1016 invalid parameter stockCode",
        )
        with pytest.raises(ValidationError) as val_exc:
            transport.post(Routes.TRADE_QUERY_HOLDS_LIST, {})
        assert val_exc.value.exit_code == 2
        assert val_exc.value.code == "1016"

        mock_gateway.enqueue_response(
            Routes.TRADE_QUERY_HOLDS_LIST,
            ok=False,
            err="1007 duplicate submission",
        )
        with pytest.raises(UpstreamError) as up_exc:
            transport.post(Routes.TRADE_QUERY_HOLDS_LIST, {})
        assert up_exc.value.exit_code == 1
        assert up_exc.value.code == "1007"


def test_connect_error_raises_gateway_error_not_ambiguous(
    isolated_huasheng_dirs: dict[str, object],
) -> None:
    # Port 1 should refuse connection immediately on loopback
    cfg = HuashengConfig(host="127.0.0.1", http_port=1, timeout=0.5, read_retries=2)
    with GatewayTransport(cfg, retry_backoff=0.005) as transport:
        with pytest.raises(GatewayError) as exc_info:
            transport.post(Routes.TRADE_ENTRUST, {"stockCode": "00700.HK"})
        assert not isinstance(exc_info.value, AmbiguousOrderError)


async def test_async_apost_read_retry_and_mutation_safety(
    mock_gateway: MockGateway,
    gateway_config: HuashengConfig,
) -> None:
    cfg = gateway_config.model_copy(update={"timeout": 0.15, "read_retries": 2})
    mock_gateway.enqueue_response(Routes.HS_QUERY_RATE_LIST, ok=False, err="1018 reconnecting")
    mock_gateway.enqueue_response(Routes.HS_QUERY_RATE_LIST, ok=True, data={"usdRate": "7.81"})

    transport = GatewayTransport(cfg, retry_backoff=0.005)
    try:
        res = await transport.apost(Routes.HS_QUERY_RATE_LIST, {"rateType": "0"})
        assert res["usdRate"] == "7.81"
        assert len(mock_gateway.requests_for(Routes.HS_QUERY_RATE_LIST)) == 2

        # Mutation via apost must also enforce ADR-0003 single attempt
        mock_gateway.enqueue_response(Routes.TRADE_CANCEL_ENTRUST, delay_sec=0.35)
        with pytest.raises(AmbiguousOrderError):
            await transport.apost(Routes.TRADE_CANCEL_ENTRUST, {"entrustId": "E-1"})
        assert len(mock_gateway.requests_for(Routes.TRADE_CANCEL_ENTRUST)) == 1
    finally:
        await transport.aclose()
