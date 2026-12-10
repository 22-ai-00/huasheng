"""Shared Pydantic v2 base models and defensive wire normalization helpers."""

from __future__ import annotations

import types
from typing import Any, Union, get_args, get_origin

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticUndefined


def _candidate_keys(field_name: str, field_info: Any) -> list[str]:
    keys = [field_name]
    if isinstance(field_info.alias, str) and field_info.alias not in keys:
        keys.append(field_info.alias)
    val_alias = field_info.validation_alias
    if isinstance(val_alias, str) and val_alias not in keys:
        keys.append(val_alias)
    elif isinstance(val_alias, AliasChoices):
        for choice in val_alias.choices:
            if isinstance(choice, str) and choice not in keys:
                keys.append(choice)
    return keys


def _split_union(annotation: Any) -> tuple[bool, list[Any]]:
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        args = get_args(annotation)
        allows_none = type(None) in args
        non_none = [arg for arg in args if arg is not type(None)]
        return allows_none, non_none
    return False, ([annotation] if annotation is not None else [])


class HuashengModel(BaseModel):
    """Base Pydantic v2 model allowing extra official fields and alias/field-name population."""

    model_config = ConfigDict(
        extra="allow",
        populate_by_name=True,
        str_strip_whitespace=False,
    )

    @model_validator(mode="before")
    @classmethod
    def _coerce_wire_empty_values(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        updated: dict[str, Any] | None = None
        for field_name, field_info in cls.model_fields.items():
            ann = field_info.annotation
            allows_none, non_none = _split_union(ann)
            is_list_field = any(a is list or get_origin(a) is list for a in non_none)

            for key in _candidate_keys(field_name, field_info):
                if key not in data:
                    continue
                val = data[key]

                if is_list_field:
                    if val is None or val == "":
                        if updated is None:
                            updated = dict(data)
                        updated[key] = []
                    continue

                if len(non_none) != 1:
                    continue
                target = non_none[0]

                if allows_none:
                    if (
                        target in (int, float, bool)
                        and isinstance(val, str)
                        and val.strip() == ""
                    ):
                        if updated is None:
                            updated = dict(data)
                        updated[key] = None
                    elif (
                        target is str
                        and isinstance(val, (int, float))
                        and not isinstance(val, bool)
                    ):
                        if updated is None:
                            updated = dict(data)
                        updated[key] = str(val)
                else:
                    if target in (bool, int, float):
                        if (
                            val is None
                            or (isinstance(val, str) and val.strip() == "")
                        ) and field_info.default is not PydanticUndefined:
                            if updated is None:
                                updated = dict(data)
                            updated[key] = field_info.default
                    elif target is str:
                        if val is None and field_info.default is not PydanticUndefined:
                            if updated is None:
                                updated = dict(data)
                            updated[key] = field_info.default
                        elif isinstance(val, (int, float)) and not isinstance(val, bool):
                            if updated is None:
                                updated = dict(data)
                            updated[key] = str(val)

        return data if updated is None else updated


def extract_scalar(payload: Any) -> Any:
    """Unwrap nested `{"data": value}` once if present, otherwise return payload directly."""
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def extract_dict(payload: Any, *, key: str | None = None) -> dict[str, Any]:
    """Defensively extract a dict from Gateway response `data`, unwrapping nested `data`/`key`."""
    if payload is None:
        return {}
    current = payload
    if isinstance(current, dict) and key is not None and key in current:
        val = current[key]
        return dict(val) if isinstance(val, dict) else {}
    if isinstance(current, dict) and "data" in current and isinstance(current["data"], dict):
        current = current["data"]
        if key is not None and key in current:
            val = current[key]
            return dict(val) if isinstance(val, dict) else {}
    if isinstance(current, dict):
        return dict(current)
    return {}


def extract_container(payload: Any, key: str, default: Any = None) -> Any:
    """Extract a domain-named container key from flat or nested `data` dict."""
    if not isinstance(payload, dict):
        return default
    if key in payload:
        return payload[key]
    inner = payload.get("data")
    if isinstance(inner, dict) and key in inner:
        return inner[key]
    return default


def _is_pagination_wrapper(obj: dict[str, Any]) -> bool:
    wrapper_keys = {"data", "curPageNo", "curPageSize", "totalPages", "totalPageNo", "lastPage"}
    return "data" in obj and bool(set(obj.keys()) <= wrapper_keys)


def extract_list(payload: Any, *, key: str | None = None) -> list[dict[str, Any]]:
    """Defensively normalize list, nested `data`, domain container, or single-dict ambiguity.

    Rules (SPEC Section 2.4.I):
    - `None` or empty `{}` -> `[]`
    - `list[dict]` -> `[dict(item) for item in list if isinstance(item, dict)]`
    - `dict` with domain `key` (or nested `data[key]`) -> recursively normalize that value
    - `dict` with `"data"` sub-key -> recursively normalize `payload["data"]`
    - Single non-empty `dict` -> `[dict(payload)]`
    """
    if payload is None:
        return []

    if isinstance(payload, list):
        return [dict(item) for item in payload if isinstance(item, dict)]

    if not isinstance(payload, dict):
        return []

    if not payload:
        return []

    if key is not None:
        if key in payload:
            return extract_list(payload[key], key=None)
        inner = payload.get("data")
        if isinstance(inner, dict):
            if key in inner:
                return extract_list(inner[key], key=None)
            return []
        if isinstance(inner, list):
            return [dict(item) for item in inner if isinstance(item, dict)]
        return []

    if "data" in payload and (
        isinstance(payload["data"], (list, dict))
        or payload["data"] is None
        or _is_pagination_wrapper(payload)
    ):
        return extract_list(payload["data"], key=None)

    return [dict(payload)]


def extract_str_list(payload: Any, *, key: str | None = None) -> list[str]:
    """Extract a list of strings from a flat list, nested `data`, or domain container."""
    if payload is None:
        return []
    if isinstance(payload, list):
        return [str(item) for item in payload if item is not None]
    if isinstance(payload, str):
        return [payload] if payload else []
    if isinstance(payload, dict):
        if key is not None:
            if key in payload:
                return extract_str_list(payload[key], key=None)
            inner = payload.get("data")
            if isinstance(inner, dict) and key in inner:
                return extract_str_list(inner[key], key=None)
            if isinstance(inner, list):
                return extract_str_list(inner, key=None)
            return []
        if "data" in payload:
            return extract_str_list(payload["data"], key=None)
    return []


class SecurityParam(HuashengModel):
    """Security identifier `{dataType, code}` used by `/hq/*` endpoints."""

    data_type: int = Field(alias="dataType")
    code: str

    def to_wire(self) -> dict[str, Any]:
        return {"dataType": int(self.data_type), "code": self.code}


class SuccessResult(HuashengModel):
    """Generic boolean execution response (e.g. TradeLogin, TradeLogout, Subscribe)."""

    success: bool = True

    @classmethod
    def from_gateway(cls, payload: Any) -> SuccessResult:
        if isinstance(payload, bool):
            return cls(success=payload)
        data = extract_dict(payload)
        if not data:
            return cls(success=True)
        raw_val = data.get("success", True)
        if raw_val is None:
            clean = dict(data)
            clean["success"] = True
            return cls.model_validate(clean)
        if isinstance(raw_val, list):
            clean = dict(data)
            clean["success"] = bool(raw_val[0]) if raw_val else True
            return cls.model_validate(clean)
        return cls.model_validate(data)


class EntrustResult(HuashengModel):
    """Normalized order/algo/futures mutation response carrying an order/entrust ID."""

    entrust_id: str | None = Field(default=None, alias="entrustId")
    order_id: str | None = Field(default=None, alias="orderId")
    data: str | None = None

    @classmethod
    def from_gateway(cls, payload: Any, *, id_field: str = "entrust_id") -> EntrustResult:
        raw = extract_scalar(payload)
        if isinstance(raw, dict):
            # Fallback if Gateway returned a dict with entrustId/orderId/data
            val: Any = None
            for candidate_key in ("entrustId", "orderId", "data"):
                cand = raw.get(candidate_key)
                if cand is not None and cand != "":
                    val = cand
                    break
            str_val = str(val) if val is not None else None
            kwargs = dict(raw)
            kwargs["data"] = str_val
            if id_field == "entrust_id":
                kwargs.setdefault("entrustId", str_val)
            elif id_field == "order_id":
                kwargs.setdefault("orderId", str_val)
            return cls.model_validate(kwargs)
        str_val = str(raw) if raw not in (None, "") else None
        return cls(**{id_field: str_val, "data": str_val})


class BeforeAndAfterSupport(HuashengModel):
    """Response for `/trade/TradeQueryBeforeAndAfterSupport` (`1` -> True, `0` -> False)."""

    supported: bool
    raw_value: str = ""

    @classmethod
    def from_gateway(cls, payload: Any) -> BeforeAndAfterSupport:
        raw = extract_scalar(payload)
        if isinstance(raw, dict):
            raw = raw.get("support", raw.get("data", ""))
        text = "" if raw is None else str(raw).strip()
        supported = text.lower() in ("1", "true", "yes")
        return cls(supported=supported, raw_value=text)


__all__ = [
    "BeforeAndAfterSupport",
    "EntrustResult",
    "HuashengModel",
    "SecurityParam",
    "SuccessResult",
    "extract_container",
    "extract_dict",
    "extract_list",
    "extract_scalar",
    "extract_str_list",
]
