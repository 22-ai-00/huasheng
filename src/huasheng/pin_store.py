"""Encrypted Trade PIN storage (AES-256-GCM local file + optional OS keyring)."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from huasheng.config import resolve_state_dir
from huasheng.errors import ValidationError

if TYPE_CHECKING:
    from huasheng.config import HuashengConfig

PIN_KEY_FILE = "pin.key"
PIN_ENC_FILE = "pin.enc"
KEYRING_SERVICE = "huasheng-trade-pin"
KEYRING_ACCOUNT = "default"
_AAD = b"huasheng-trade-pin-v1"
_NONCE_BYTES = 12
_KEY_BYTES = 32


def _write_mode_600(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
    finally:
        os.chmod(path, 0o600)


def _keyring_available() -> bool:
    if sys.platform == "darwin":
        return bool(shutil.which("security"))
    if sys.platform.startswith("linux"):
        return bool(shutil.which("secret-tool")) and bool(
            os.environ.get("DBUS_SESSION_BUS_ADDRESS", "").strip()
        )
    return False


def _keyring_save(pin: str) -> bool:
    try:
        if sys.platform == "darwin" and shutil.which("security"):
            res = subprocess.run(
                [
                    "security",
                    "add-generic-password",
                    "-U",
                    "-s",
                    KEYRING_SERVICE,
                    "-a",
                    KEYRING_ACCOUNT,
                    "-w",
                    pin,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
            return res.returncode == 0
        if sys.platform.startswith("linux") and _keyring_available():
            res = subprocess.run(
                [
                    "secret-tool",
                    "store",
                    "--label=Huasheng Trade PIN",
                    "service",
                    KEYRING_SERVICE,
                    "account",
                    KEYRING_ACCOUNT,
                ],
                input=pin,
                text=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
            return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
    return False


def _keyring_load() -> str | None:
    try:
        if sys.platform == "darwin" and shutil.which("security"):
            res = subprocess.run(
                [
                    "security",
                    "find-generic-password",
                    "-s",
                    KEYRING_SERVICE,
                    "-a",
                    KEYRING_ACCOUNT,
                    "-w",
                ],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        elif sys.platform.startswith("linux") and _keyring_available():
            res = subprocess.run(
                [
                    "secret-tool",
                    "lookup",
                    "service",
                    KEYRING_SERVICE,
                    "account",
                    KEYRING_ACCOUNT,
                ],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return None


def _keyring_clear() -> bool:
    try:
        if sys.platform == "darwin" and shutil.which("security"):
            res = subprocess.run(
                [
                    "security",
                    "delete-generic-password",
                    "-s",
                    KEYRING_SERVICE,
                    "-a",
                    KEYRING_ACCOUNT,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
            return res.returncode == 0
        if sys.platform.startswith("linux") and _keyring_available():
            res = subprocess.run(
                [
                    "secret-tool",
                    "clear",
                    "service",
                    KEYRING_SERVICE,
                    "account",
                    KEYRING_ACCOUNT,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
            return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
    return False


def _env_backend_override() -> str | None:
    raw = os.environ.get("HUASHENG_PIN_STORE_BACKEND", "").strip().lower()
    if raw in ("encrypted_file", "keyring", "disabled"):
        return raw
    return None


def resolve_pin_backend(requested: str = "auto") -> str:
    """Resolve effective PIN storage backend ('encrypted_file' or 'keyring')."""
    req = requested.strip().lower()
    if req not in ("auto", "encrypted_file", "keyring"):
        raise ValidationError(
            f"Invalid --backend '{requested}' (expected auto, encrypted_file, or keyring)",
            code="INVALID_PIN_BACKEND",
        )
    env_override = _env_backend_override()
    if env_override == "disabled":
        raise ValidationError(
            "PIN store is disabled via HUASHENG_PIN_STORE_BACKEND=disabled",
            code="PIN_STORE_DISABLED",
        )
    if req == "auto":
        if env_override in ("encrypted_file", "keyring"):
            return env_override
        return "keyring" if _keyring_available() else "encrypted_file"
    return req


def _load_or_create_key(state_dir: Path) -> bytes:
    key_path = state_dir / PIN_KEY_FILE
    if key_path.is_file():
        raw = key_path.read_bytes()
        if len(raw) == _KEY_BYTES:
            return raw
    key = os.urandom(_KEY_BYTES)
    _write_mode_600(key_path, key)
    return key


def _save_encrypted_file(pin: str, state_dir: Path) -> Path:
    key = _load_or_create_key(state_dir)
    nonce = os.urandom(_NONCE_BYTES)
    plaintext = json.dumps({"pin": pin}, ensure_ascii=False).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, plaintext, _AAD)
    envelope = {
        "v": 1,
        "alg": "AES-256-GCM",
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }
    enc_path = state_dir / PIN_ENC_FILE
    _write_mode_600(enc_path, (json.dumps(envelope) + "\n").encode("utf-8"))
    return enc_path


def _load_encrypted_file(state_dir: Path) -> str | None:
    key_path = state_dir / PIN_KEY_FILE
    enc_path = state_dir / PIN_ENC_FILE
    if not key_path.is_file() or not enc_path.is_file():
        return None
    try:
        key = key_path.read_bytes()
        if len(key) != _KEY_BYTES:
            return None
        envelope = json.loads(enc_path.read_text(encoding="utf-8"))
        if not isinstance(envelope, dict) or envelope.get("v") != 1:
            return None
        nonce = base64.b64decode(str(envelope["nonce"]))
        ct = base64.b64decode(str(envelope["ct"]))
        plaintext = AESGCM(key).decrypt(nonce, ct, _AAD)
        data = json.loads(plaintext.decode("utf-8"))
        pin = str(data.get("pin", "")).strip()
        return pin or None
    except (OSError, ValueError, KeyError, InvalidTag):
        return None


def save_trade_pin(
    pin: str,
    *,
    state_dir: Path | None = None,
    backend: str = "auto",
) -> dict[str, Any]:
    """Encrypt and store Trade PIN locally (OS keyring or AES-256-GCM 0600 file)."""
    cleaned = pin.strip()
    if not cleaned:
        raise ValidationError("Trade PIN cannot be empty", code="EMPTY_PIN")

    resolved_backend = resolve_pin_backend(backend)
    resolved_dir = resolve_state_dir(state_dir)

    if resolved_backend == "keyring":
        if _keyring_save(cleaned):
            return {
                "saved": True,
                "backend": "keyring",
                "path": None,
            }
        if backend.strip().lower() == "keyring":
            raise ValidationError(
                "OS keyring backend is unavailable or failed to store Trade PIN",
                code="KEYRING_UNAVAILABLE",
                hint="Use `--backend encrypted_file` for local AES-256-GCM storage.",
            )
        resolved_backend = "encrypted_file"

    enc_path = _save_encrypted_file(cleaned, resolved_dir)
    return {
        "saved": True,
        "backend": "encrypted_file",
        "path": str(enc_path),
    }


def load_trade_pin(*, state_dir: Path | None = None) -> tuple[str | None, str | None]:
    """Load stored Trade PIN, returning (pin, source) or (None, None)."""
    env_override = _env_backend_override()
    if env_override == "disabled":
        return None, None

    resolved_dir = resolve_state_dir(state_dir)
    if env_override != "keyring":
        pin = _load_encrypted_file(resolved_dir)
        if pin:
            return pin, "encrypted_file"

    if env_override != "encrypted_file" and _keyring_available():
        pin = _keyring_load()
        if pin:
            return pin, "keyring"

    return None, None


def has_saved_trade_pin(*, state_dir: Path | None = None) -> tuple[bool, str | None]:
    """Return (True, backend) if a stored Trade PIN exists without returning the secret."""
    pin, source = load_trade_pin(state_dir=state_dir)
    return (True, source) if pin else (False, None)


def clear_trade_pin(*, state_dir: Path | None = None) -> dict[str, Any]:
    """Delete stored encrypted Trade PIN files and OS keyring entry if present."""
    resolved_dir = resolve_state_dir(state_dir)
    cleared_backends: list[str] = []

    enc_path = resolved_dir / PIN_ENC_FILE
    key_path = resolved_dir / PIN_KEY_FILE
    file_existed = enc_path.exists() or key_path.exists()
    enc_path.unlink(missing_ok=True)
    key_path.unlink(missing_ok=True)
    if file_existed:
        cleared_backends.append("encrypted_file")

    env_override = _env_backend_override()
    if (
        env_override not in ("encrypted_file", "disabled")
        and _keyring_available()
        and _keyring_clear()
    ):
        cleared_backends.append("keyring")

    return {
        "cleared": bool(cleared_backends),
        "backends_cleared": cleared_backends,
    }


def resolve_runtime_trade_pin(config: HuashengConfig) -> tuple[str | None, str | None]:
    """Resolve runtime Trade PIN with precedence: config/env > saved encrypted PIN."""
    if config.trade_pin:
        return config.trade_pin, "env"
    return load_trade_pin(state_dir=config.state_dir)


__all__ = [
    "KEYRING_ACCOUNT",
    "KEYRING_SERVICE",
    "PIN_ENC_FILE",
    "PIN_KEY_FILE",
    "clear_trade_pin",
    "has_saved_trade_pin",
    "load_trade_pin",
    "resolve_pin_backend",
    "resolve_runtime_trade_pin",
    "save_trade_pin",
]
