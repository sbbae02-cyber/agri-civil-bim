"""Safe, contract-bound client for the verified G2B bid OpenAPI.

This scratch implementation never discovers endpoints and never persists an API
key, a query URL, or query parameter values.  The caller supplies an opener so
tests can run without an authenticated network call.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Mapping


class ContractError(ValueError):
    pass


class RateLimitError(RuntimeError):
    pass


class CacheError(RuntimeError):
    pass


_PERCENT_ESCAPE = re.compile(r"%(?:[0-9A-Fa-f]{2})")
_TIMESTAMP_FORMAT = "%Y%m%d%H%M"


class _RejectRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward a credential-bearing request to a redirect target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_RejectRedirect())


def _default_open(request: urllib.request.Request, *, timeout: int):
    return _NO_REDIRECT_OPENER.open(request, timeout=timeout)


def _encode_key_once(service_key: str) -> str:
    """Return one canonical percent-encoding of a raw or encoded service key."""
    if not service_key or service_key.strip() != service_key:
        raise ValueError("service key must be non-empty and have no outer whitespace")
    if "%" in service_key:
        stripped = _PERCENT_ESCAPE.sub("", service_key)
        if "%" in stripped:
            raise ValueError("service key contains an invalid percent escape")
        decoded = urllib.parse.unquote(service_key, errors="strict")
    else:
        decoded = service_key
    if any(ch in decoded for ch in "\r\n&#?"):
        raise ValueError("service key contains a forbidden delimiter")
    return urllib.parse.quote(decoded, safe="")


def _parse_time(value: str, name: str) -> datetime:
    try:
        return datetime.strptime(value, _TIMESTAMP_FORMAT)
    except ValueError as exc:
        raise ValueError(f"{name} must use YYYYMMDDHHMM") from exc


@dataclass(frozen=True)
class Operation:
    path: str
    request_names: frozenset[str]
    required_names: frozenset[str]
    allowed_inquiry_divisions: frozenset[str]


class Contract:
    """Minimal executable view of the already verified contract JSON."""

    def __init__(self, contract_path: Path):
        raw = json.loads(contract_path.read_text(encoding="utf-8"))
        base = raw.get("base_url")
        if base != "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02":
            raise ContractError("unexpected API base URL")
        self.base_url = base
        self.operations: dict[str, Operation] = {}
        for item in raw.get("operations", []):
            path = item.get("operation_path", "")
            endpoint = item.get("endpoint")
            if not path.startswith("/") or endpoint != base + path:
                raise ContractError("operation endpoint does not match verified base and path")
            fields = item.get("request_fields", [])
            names = frozenset(field.get("name") for field in fields)
            required = frozenset(item.get("required_request", []))
            if None in names or not required <= names or "serviceKey" not in required:
                raise ContractError("invalid request field contract")
            division_fields = [field for field in fields if field.get("name") == "inqryDiv"]
            if len(division_fields) != 1:
                raise ContractError("contract must define exactly one inqryDiv field")
            description = division_fields[0].get("description", "")
            allowed_divisions = frozenset(re.findall(r"(?<!\d)([123])\s*[:.]", description))
            if not allowed_divisions:
                raise ContractError("contract does not state allowed inquiry divisions")
            self.operations[path] = Operation(path, names, required, allowed_divisions)
        if not self.operations:
            raise ContractError("contract has no operations")

    def operation(self, path: str) -> Operation:
        try:
            return self.operations[path]
        except KeyError as exc:
            raise ContractError("operation path is not in the verified allowlist") from exc


class SafeBidClient:
    def __init__(
        self,
        contract: Contract,
        cache_dir: Path,
        *,
        opener: Callable[..., object] | None = None,
        clock: Callable[[], float] = time.monotonic,
        min_interval_seconds: float = 1.0,
    ):
        if min_interval_seconds < 0:
            raise ValueError("min_interval_seconds must be non-negative")
        self.contract = contract
        self.cache_dir = cache_dir
        self.responses_dir = cache_dir / "responses"
        self.receipts_dir = cache_dir / "receipts"
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.responses_dir.mkdir(exist_ok=True)
        self.receipts_dir.mkdir(exist_ok=True)
        self.opener = opener or _default_open
        self.clock = clock
        self.min_interval_seconds = min_interval_seconds
        self._last_attempt: float | None = None

    def _validate_params(self, operation: Operation, params: Mapping[str, str]) -> None:
        if any(not isinstance(k, str) or not isinstance(v, str) for k, v in params.items()):
            raise TypeError("parameter names and values must be strings")
        if "serviceKey" in params:
            raise ValueError("serviceKey must be supplied separately")
        unknown = set(params) - operation.request_names
        if unknown:
            raise ContractError(f"unknown request fields: {sorted(unknown)}")
        missing = (operation.required_names - {"serviceKey"}) - set(params)
        if missing:
            raise ContractError(f"missing required request fields: {sorted(missing)}")
        if params.get("type") != "json":
            raise ValueError("this cache client requires the documented type=json mode")
        div = params.get("inqryDiv")
        if div not in operation.allowed_inquiry_divisions:
            raise ValueError(
                f"inqryDiv is not allowed for this operation; allowed={sorted(operation.allowed_inquiry_divisions)}"
            )
        if div in {"1", "3"}:
            if not {"inqryBgnDt", "inqryEndDt"} <= set(params):
                raise ValueError("date-range inquiry requires both start and end timestamps")
            start = _parse_time(params["inqryBgnDt"], "inqryBgnDt")
            end = _parse_time(params["inqryEndDt"], "inqryEndDt")
            if end < start:
                raise ValueError("inquiry end must not precede inquiry start")
            if end - start > timedelta(days=7):
                raise ValueError("inquiry window exceeds the verified seven-day maximum")
        if div == "2" and not params.get("bidNtceNo"):
            raise ValueError("bid-number inquiry requires bidNtceNo")
        if operation.path.endswith("AtchFileInfo02") and div == "2" and not params.get("bidNtceOrd"):
            raise ValueError("attachment inquiry by bid number requires bidNtceOrd")
        if operation.path.endswith("AtchFileInfo02") and params.get("bsnsDivCd") != "3":
            raise ValueError("this construction attachment client requires bsnsDivCd=3")

    @staticmethod
    def _json_contains_secret(value, variants: set[str]) -> bool:
        if isinstance(value, str):
            return any(secret and secret in value for secret in variants)
        if isinstance(value, dict):
            return any(
                SafeBidClient._json_contains_secret(key, variants)
                or SafeBidClient._json_contains_secret(item, variants)
                for key, item in value.items()
            )
        if isinstance(value, list):
            return any(SafeBidClient._json_contains_secret(item, variants) for item in value)
        return False

    @staticmethod
    def _request_fingerprint(path: str, params: Mapping[str, str]) -> str:
        # Values are hashed for cache identity but never persisted.
        canonical = json.dumps(
            {"path": path, "params": sorted(params.items())},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def _cached(self, fingerprint: str) -> dict | None:
        receipt_path = self.receipts_dir / f"{fingerprint}.json"
        if not receipt_path.exists():
            return None
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        digest = receipt.get("response_sha256", "")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise CacheError("cache receipt has an invalid response digest")
        blob = self.responses_dir / f"{digest}.json"
        if not blob.exists() or hashlib.sha256(blob.read_bytes()).hexdigest() != digest:
            raise CacheError("cached response is missing or has failed its SHA-256 check")
        return {**receipt, "cache_hit": True, "response_file": str(blob)}

    def fetch(
        self,
        operation_path: str,
        params: Mapping[str, str],
        *,
        service_key: str,
        timeout: int = 30,
    ) -> dict:
        operation = self.contract.operation(operation_path)
        self._validate_params(operation, params)
        fingerprint = self._request_fingerprint(operation.path, params)
        cached = self._cached(fingerprint)
        if cached is not None:
            return cached

        now = self.clock()
        if self._last_attempt is not None and now - self._last_attempt < self.min_interval_seconds:
            raise RateLimitError("local request interval has not elapsed")
        self._last_attempt = now

        ordinary_query = urllib.parse.urlencode(sorted(params.items()))
        encoded_key = _encode_key_once(service_key)
        request_url = self.contract.base_url + operation.path + "?" + ordinary_query + "&serviceKey=" + encoded_key
        request = urllib.request.Request(
            request_url,
            headers={"Accept": "application/json", "User-Agent": "krc-local-toolkit/verified-contract"},
        )
        try:
            with self.opener(request, timeout=timeout) as response:
                status = int(getattr(response, "status", 200))
                if status == 429:
                    raise RateLimitError("remote service returned HTTP 429; request stopped without retry")
                body = response.read()
                content_type = response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                raise RateLimitError("remote service returned HTTP 429; request stopped without retry") from None
            raise RuntimeError(f"remote service returned HTTP {exc.code}; request was not retried") from None
        except RateLimitError:
            raise
        except Exception as exc:
            # Do not propagate exception text because some transports include the full URL.
            raise RuntimeError(f"request failed as {type(exc).__name__}; query URL was suppressed") from None

        if status < 200 or status >= 300:
            raise RuntimeError(f"remote service returned HTTP {status}; request was not retried")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            raise RuntimeError("response Content-Type was not application/json and was not cached")
        try:
            parsed_body = json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("response was not valid UTF-8 JSON and was not cached") from exc

        decoded_key = urllib.parse.unquote(service_key, errors="strict")
        key_variants = {service_key, encoded_key, decoded_key}
        if self._json_contains_secret(parsed_body, key_variants):
            raise RuntimeError("response contained credential material and was not cached")
        if not isinstance(parsed_body, dict) or not isinstance(parsed_body.get("response"), dict):
            raise RuntimeError("response did not match the documented API envelope and was not cached")
        header = parsed_body["response"].get("header")
        if not isinstance(header, dict) or not isinstance(header.get("resultCode"), str) or not isinstance(header.get("resultMsg"), str):
            raise RuntimeError("response header did not contain documented result fields and was not cached")

        digest = hashlib.sha256(body).hexdigest()
        blob = self.responses_dir / f"{digest}.json"
        if blob.exists():
            if hashlib.sha256(blob.read_bytes()).hexdigest() != digest:
                raise CacheError("existing response filename does not match its content")
        else:
            try:
                with blob.open("xb") as stream:
                    stream.write(body)
            except FileExistsError:
                if hashlib.sha256(blob.read_bytes()).hexdigest() != digest:
                    raise CacheError("concurrent response file failed its SHA-256 check") from None

        receipt = {
            "fetched_utc": datetime.now(timezone.utc).isoformat(),
            "operation_path": operation.path,
            "parameter_names": sorted(params),
            "request_fingerprint": fingerprint,
            "http_status": status,
            "response_bytes": len(body),
            "response_sha256": digest,
            "verified_contract": True,
            "api_result_code": header["resultCode"],
            "api_result_status": "unverified_raw_response",
            "api_success_verified": False,
        }
        receipt_path = self.receipts_dir / f"{fingerprint}.json"
        try:
            with receipt_path.open("x", encoding="utf-8", newline="\n") as stream:
                json.dump(receipt, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
        except FileExistsError:
            raise CacheError("request receipt appeared during fetch; existing file was not overwritten") from None
        return {**receipt, "cache_hit": False, "response_file": str(blob)}
