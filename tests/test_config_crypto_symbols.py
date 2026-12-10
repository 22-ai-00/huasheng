"""Black-box tests for configuration, crypto, secret redaction, and symbol normalization."""

from __future__ import annotations

import base64
import stat
from decimal import Decimal
from pathlib import Path

import pytest

from huasheng.config import HuashengConfig, resolve_config_path, resolve_state_dir
from huasheng.constants import DEFAULT_TRADE_AES_KEY, DataType, ExchangeType
from huasheng.crypto import (
    decrypt_trade_pin,
    encrypt_trade_pin,
    load_rsa_public_key,
    redact_secrets,
    verify_rsa_sha1_signature,
)
from huasheng.errors import ConfigError, SymbolError, ValidationError
from huasheng.symbols import (
    format_us_option_code,
    market_to_exchange_type,
    normalize_symbol,
    parse_symbol,
    parse_us_option_code,
)
from tests.mock_gateway import generate_test_rsa_keypair, sign_sha1_rsa


def test_aes_known_answer_vector() -> None:
    """Official docs KAT: '123456' + default key -> 'W1U8iZIppSE+mBMtzy9vZQ=='."""
    encrypted = encrypt_trade_pin("123456", DEFAULT_TRADE_AES_KEY)
    assert encrypted == "W1U8iZIppSE+mBMtzy9vZQ=="
    assert decrypt_trade_pin(encrypted, DEFAULT_TRADE_AES_KEY) == "123456"


def test_aes_custom_key_roundtrip_and_errors() -> None:
    custom_key = base64.b64encode(b"0123456789abcdef").decode("ascii")
    cipher = encrypt_trade_pin("987654", custom_key)
    assert cipher != encrypt_trade_pin("987654", DEFAULT_TRADE_AES_KEY)
    assert decrypt_trade_pin(cipher, custom_key) == "987654"

    with pytest.raises(ValidationError):
        encrypt_trade_pin("")
    with pytest.raises(ConfigError):
        encrypt_trade_pin("123456", "not-valid-base64!")
    with pytest.raises(ConfigError):
        encrypt_trade_pin("123456", base64.b64encode(b"short").decode("ascii"))


def test_rsa_public_key_loading_and_signature_verification() -> None:
    priv, pub_pem = generate_test_rsa_keypair()
    payload = b"huasheng-push-frame-body"
    sig = sign_sha1_rsa(priv, payload)

    assert verify_rsa_sha1_signature(payload, sig, pub_pem) is True
    assert verify_rsa_sha1_signature(b"tampered", sig, pub_pem) is False

    # Also test raw Base64 SPKI body (without PEM headers)
    spki_b64 = "".join(
        line for line in pub_pem.splitlines() if not line.startswith("-----")
    )
    loaded = load_rsa_public_key(spki_b64)
    assert verify_rsa_sha1_signature(payload, sig, loaded) is True


def test_redact_secrets_masks_sensitive_keys_only() -> None:
    sample = {
        "host": "127.0.0.1",
        "trade_pin": "123456",
        "password": "secret-password",
        "trade_aes_key": DEFAULT_TRADE_AES_KEY,
        "platform_public_key": "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A",
        "nested": {
            "private_key": "-----BEGIN PRIVATE KEY-----",
            "api_key": "tok-123",
            "empty_pin": "",
            "items": [{"token": "abc", "symbol": "00700.HK"}],
        },
    }
    redacted = redact_secrets(sample)
    assert redacted["host"] == "127.0.0.1"
    assert redacted["trade_pin"] == "***"
    assert redacted["password"] == "***"
    assert redacted["trade_aes_key"] == "***"
    assert redacted["platform_public_key"] == "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A"
    assert redacted["nested"]["private_key"] == "***"
    assert redacted["nested"]["api_key"] == "***"
    assert redacted["nested"]["empty_pin"] == ""
    assert redacted["nested"]["items"][0]["token"] == "***"
    assert redacted["nested"]["items"][0]["symbol"] == "00700.HK"


def test_config_permissions_and_isolation(isolated_huasheng_dirs: dict[str, Path]) -> None:
    cfg_path = resolve_config_path()
    state_dir = resolve_state_dir()
    assert cfg_path == isolated_huasheng_dirs["config_file"]
    assert state_dir == isolated_huasheng_dirs["state_dir"]

    cfg = HuashengConfig(
        host="127.0.0.1",
        http_port=12345,
        tcp_port=12346,
        trade_pin="654321",
        config_file=cfg_path,
        state_dir=state_dir,
    )
    saved = cfg.save()
    assert saved == cfg_path
    assert stat.S_IMODE(saved.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600

    # Secrets (trade_pin) are NOT written to config.toml by default
    toml_text = saved.read_text(encoding="utf-8")
    assert "654321" not in toml_text
    assert "trade_pin" not in toml_text

    # Redacted view masks secrets
    redacted = cfg.to_redacted_dict()
    assert redacted["trade_pin"] == "***"
    assert redacted["trade_aes_key"] == "***"


def test_config_precedence_overrides_env_toml_defaults(
    isolated_huasheng_dirs: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_file = isolated_huasheng_dirs["config_file"]
    HuashengConfig(
        host="10.0.0.1",
        http_port=21111,
        tcp_port=21112,
        env="test",
        timeout=15.0,
        config_file=cfg_file,
    ).save()

    # File values override defaults
    from_file = HuashengConfig.load()
    assert from_file.host == "10.0.0.1"
    assert from_file.http_port == 21111
    assert from_file.env == "test"
    assert from_file.timeout == 15.0

    # Env vars override config.toml
    monkeypatch.setenv("HUASHENG_HOST", "10.0.0.2")
    monkeypatch.setenv("HUASHENG_HTTP_PORT", "31111")
    monkeypatch.setenv("HUASHENG_VERIFY_PUSH_SIG", "true")
    monkeypatch.setenv("HUASHENG_AUTO_SUBSCRIBE", "false")
    from_env = HuashengConfig.load()
    assert from_env.host == "10.0.0.2"
    assert from_env.http_port == 31111
    assert from_env.tcp_port == 21112
    assert from_env.verify_push_signature is True
    assert from_env.auto_subscribe is False

    # Explicit overrides take highest precedence
    from_override = HuashengConfig.load(overrides={"host": "127.0.0.9", "http_port": 41111})
    assert from_override.host == "127.0.0.9"
    assert from_override.http_port == 41111


@pytest.mark.parametrize(
    ("raw", "expected_canonical", "expected_wire", "expected_market", "expected_ex", "expected_dt"),
    [
        ("700.HK", "00700.HK", "00700.HK", "HK", ExchangeType.K.value, int(DataType.HK_STOCK)),
        ("00700.hk", "00700.HK", "00700.HK", "HK", ExchangeType.K.value, int(DataType.HK_STOCK)),
        ("1810.HK", "01810.HK", "01810.HK", "HK", ExchangeType.K.value, int(DataType.HK_STOCK)),
        ("tsla.us", "TSLA.US", "TSLA", "US", ExchangeType.P.value, int(DataType.US_STOCK)),
        ("BRK.B.US", "BRK.B.US", "BRK.B", "US", ExchangeType.P.value, int(DataType.US_STOCK)),
        (
            "600519.SH",
            "600519.SH",
            "600519.SH",
            "SH",
            ExchangeType.T.value,
            int(DataType.ASHARE_STOCK),
        ),
        (
            "000001.SZ",
            "000001.SZ",
            "000001.SZ",
            "SZ",
            ExchangeType.V.value,
            int(DataType.ASHARE_STOCK),
        ),
        (
            "300750.sz",
            "300750.SZ",
            "300750.SZ",
            "SZ",
            ExchangeType.V.value,
            int(DataType.ASHARE_STOCK),
        ),
        (
            "AAPL220916C3000000",
            "AAPL220916C3000000.US",
            "AAPL220916C3000000",
            "US",
            ExchangeType.P.value,
            int(DataType.US_OPTION),
        ),
        (
            "AAPL220916C3000000.US",
            "AAPL220916C3000000.US",
            "AAPL220916C3000000",
            "US",
            ExchangeType.P.value,
            int(DataType.US_OPTION),
        ),
        (
            "HSImain.HK",
            "HSImain.HK",
            "HSImain.HK",
            "HK",
            ExchangeType.K.value,
            int(DataType.HK_INDEX_FUTURES),
        ),
        (
            "HSI2506.HK",
            "HSI2506.HK",
            "HSI2506.HK",
            "HK",
            ExchangeType.K.value,
            int(DataType.HK_INDEX_FUTURES),
        ),
        ("MNQ2506", "MNQ2506", "MNQ2506", "FUTURES", None, int(DataType.FUTURES_MNQ)),
        ("MNQmain", "MNQmain", "MNQmain", "FUTURES", None, int(DataType.FUTURES_MNQ)),
        ("CL2503", "CL2503", "CL2503", "FUTURES", None, int(DataType.FUTURES_CL)),
        ("CUSH2", "CUSH2", "CUSH2", "FUTURES", None, int(DataType.HK_RMB_CURRENCY_FUTURES)),
    ],
)
def test_symbol_normalization_matrix(
    raw: str,
    expected_canonical: str,
    expected_wire: str,
    expected_market: str,
    expected_ex: str | None,
    expected_dt: int,
) -> None:
    resolved = parse_symbol(raw)
    assert resolved.canonical == expected_canonical
    assert resolved.wire_code == expected_wire
    assert resolved.market == expected_market
    assert resolved.exchange_type == expected_ex
    assert resolved.data_type == expected_dt
    assert normalize_symbol(raw) == expected_canonical
    assert resolved.to_security_param() == {"dataType": expected_dt, "code": expected_wire}


@pytest.mark.parametrize(
    ("bare", "expected_suggestion"),
    [
        ("700", "00700.HK"),
        ("600519", "600519.SH"),
        ("000001", "000001.SZ"),
        ("300750", "300750.SZ"),
        ("AAPL", "AAPL.US"),
    ],
)
def test_ambiguous_bare_symbol_raises_with_suggestions(
    bare: str,
    expected_suggestion: str,
) -> None:
    with pytest.raises(SymbolError) as exc_info:
        parse_symbol(bare)
    err = exc_info.value
    assert err.exit_code == 2
    assert expected_suggestion in err.suggestions


def test_bare_us_opt_in_and_option_helpers() -> None:
    resolved = parse_symbol("aapl", allow_bare_us=True)
    assert resolved.canonical == "AAPL.US"
    assert resolved.wire_code == "AAPL"

    built = format_us_option_code("AAPL.US", "2022/09/16", "call", 300)
    assert built == "AAPL220916C3000000"

    parsed = parse_us_option_code(f"{built}.US")
    assert parsed["underlying"] == "AAPL"
    assert parsed["expire_date"] == "20220916"
    assert parsed["option_type"] == "C"
    assert parsed["strike_price"] == Decimal("300")

    assert market_to_exchange_type("hk") == "K"
    assert market_to_exchange_type("us") == "P"
    assert market_to_exchange_type("sh") == "t"
    assert market_to_exchange_type("sz") == "v"
