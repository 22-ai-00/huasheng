"""Cryptographic helpers (AES-128-ECB PIN encryption, RSA-SHA1 verification, secret redaction)."""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from huasheng.constants import DEFAULT_TRADE_AES_KEY
from huasheng.errors import ConfigError, ValidationError

_AES_BLOCK_BITS = 128

_EXACT_SECRET_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pin",
        "trade_pin",
        "private_key",
        "aes_key",
        "trade_aes_key",
        "secret",
        "secret_key",
        "hmac_key",
        "confirm_hmac_key",
        "authorization",
        "api_key",
        "token",
        "access_token",
        "refresh_token",
    }
)

_NON_SECRET_KEYS = frozenset(
    {
        "confirm_token",
        "public_key",
        "platform_public_key",
        "remember_password",
    }
)

_SECRET_SUFFIXES = (
    "_pin",
    "_password",
    "_passwd",
    "_secret",
    "_secret_key",
    "_private_key",
    "_aes_key",
    "_hmac_key",
    "_api_key",
    "_token",
)


def _decode_aes_key(aes_key_b64: str) -> bytes:
    try:
        key = base64.b64decode(aes_key_b64.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ConfigError("Invalid Base64 AES key", details={"reason": str(exc)}) from exc
    if len(key) not in (16, 24, 32):
        raise ConfigError(
            f"AES key must decode to 16, 24, or 32 bytes, got {len(key)} bytes",
        )
    return key


def encrypt_trade_pin(pin: str, aes_key_b64: str = DEFAULT_TRADE_AES_KEY) -> str:
    """Encrypt trade PIN with AES-128-ECB + PKCS7 padding, returning Base64 string.

    Matches Huasheng OpenAPI `TradeLogin`:
    `encrypt_trade_pin("123456") == "W1U8iZIppSE+mBMtzy9vZQ=="`
    """
    if not pin:
        raise ValidationError("Trade PIN must not be empty", code="EMPTY_PIN")
    key = _decode_aes_key(aes_key_b64)
    padder = sym_padding.PKCS7(_AES_BLOCK_BITS).padder()
    padded = padder.update(pin.encode("utf-8")) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    encryptor = cipher.encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(encrypted).decode("utf-8")


def decrypt_trade_pin(encrypted_b64: str, aes_key_b64: str = DEFAULT_TRADE_AES_KEY) -> str:
    """Decrypt Base64 AES-ECB + PKCS7 encrypted trade PIN."""
    key = _decode_aes_key(aes_key_b64)
    cleaned = encrypted_b64.strip()
    if not cleaned:
        raise ValidationError(
            "Encrypted PIN must not be empty",
            code="INVALID_CIPHERTEXT",
            subtype="invalid_encrypted_pin",
        )
    try:
        ciphertext = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationError(
            "Invalid Base64 ciphertext",
            code="INVALID_CIPHERTEXT",
            subtype="invalid_encrypted_pin",
        ) from exc
    if len(ciphertext) == 0 or len(ciphertext) % 16 != 0:
        raise ValidationError(
            "Ciphertext length must be a non-empty multiple of 16 bytes",
            code="INVALID_CIPHERTEXT",
            subtype="invalid_encrypted_pin",
        )
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    decryptor = cipher.decryptor()
    try:
        padded = decryptor.update(ciphertext) + decryptor.finalize()
    except ValueError as exc:
        raise ValidationError(
            f"AES decryption failed: {exc}",
            code="INVALID_CIPHERTEXT",
            subtype="invalid_encrypted_pin",
        ) from exc
    unpadder = sym_padding.PKCS7(_AES_BLOCK_BITS).unpadder()
    try:
        plain = unpadder.update(padded) + unpadder.finalize()
    except ValueError as exc:
        raise ValidationError(
            "Invalid PKCS7 padding in ciphertext",
            code="INVALID_PADDING",
            subtype="invalid_encrypted_pin",
        ) from exc
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError(
            "Decrypted PIN is not valid UTF-8",
            code="INVALID_PLAINTEXT",
            subtype="invalid_encrypted_pin",
        ) from exc


def generate_rsa_1024_pkcs8_keypair() -> tuple[bytes, bytes, str]:
    """Generate an unencrypted RSA-1024 PKCS#8 keypair and SPKI public key.

    Returns ``(private_pkcs8_pem, public_spki_pem, public_spki_base64)``.
    """
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_key = private_key.public_key()
    public_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    public_der = public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    public_base64 = base64.b64encode(public_der).decode("ascii")
    return private_pem, public_pem, public_base64


def load_rsa_public_key(key_data: str | bytes) -> rsa.RSAPublicKey:
    """Load an RSA public key from PEM or raw SPKI Base64 / DER bytes."""
    if isinstance(key_data, str):
        text = key_data.strip()
        if not text:
            raise ConfigError("RSA public key is empty")
        if "-----BEGIN" in text:
            raw_bytes = text.encode("utf-8")
            try:
                loaded = serialization.load_pem_public_key(raw_bytes)
            except ValueError as exc:
                raise ConfigError(f"Invalid PEM RSA public key: {exc}") from exc
        else:
            compact = "".join(text.split())
            try:
                der = base64.b64decode(compact, validate=True)
                loaded = serialization.load_der_public_key(der)
            except (binascii.Error, ValueError) as exc:
                raise ConfigError(f"Invalid Base64 SPKI RSA public key: {exc}") from exc
    else:
        if b"-----BEGIN" in key_data:
            try:
                loaded = serialization.load_pem_public_key(key_data)
            except ValueError as exc:
                raise ConfigError(f"Invalid PEM RSA public key: {exc}") from exc
        else:
            try:
                loaded = serialization.load_der_public_key(key_data)
            except ValueError as exc:
                raise ConfigError(f"Invalid DER RSA public key: {exc}") from exc

    if not isinstance(loaded, rsa.RSAPublicKey):
        raise ConfigError("Loaded public key is not an RSA public key")
    return loaded


def verify_rsa_sha1_signature(
    payload: bytes,
    signature: bytes,
    public_key: str | bytes | rsa.RSAPublicKey,
) -> bool:
    """Verify SHA1WithRSA (PKCS#1 v1.5) signature over raw payload bytes."""
    rsa_key = (
        public_key
        if isinstance(public_key, rsa.RSAPublicKey)
        else load_rsa_public_key(public_key)
    )
    try:
        rsa_key.verify(
            signature,
            payload,
            asym_padding.PKCS1v15(),
            hashes.SHA1(),
        )
        return True
    except InvalidSignature:
        return False


def _normalize_key_name(key: str) -> str:
    step1 = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key.strip())
    step2 = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", step1)
    return re.sub(r"[-\s]+", "_", step2).lower()


def _is_secret_key(key: str) -> bool:
    normalized = _normalize_key_name(key)
    if normalized in _NON_SECRET_KEYS or "public_key" in normalized:
        return False
    if normalized in _EXACT_SECRET_KEYS:
        return True
    return normalized.endswith(_SECRET_SUFFIXES)


def redact_secrets(value: Any) -> Any:
    """Recursively mask sensitive fields (password, trade_pin, private_key, etc.) with '***'."""
    if isinstance(value, dict):
        redacted: dict[Any, Any] = {}
        for k, v in value.items():
            if isinstance(k, str) and _is_secret_key(k):
                redacted[k] = "***" if v not in (None, "") else v
            else:
                redacted[k] = redact_secrets(v)
        return redacted
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_secrets(item) for item in value)
    return value


__all__ = [
    "decrypt_trade_pin",
    "encrypt_trade_pin",
    "generate_rsa_1024_pkcs8_keypair",
    "load_rsa_public_key",
    "redact_secrets",
    "verify_rsa_sha1_signature",
]
