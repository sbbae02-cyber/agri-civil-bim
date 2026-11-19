"""Fetch one user-supplied official data.go.kr OpenAPI URL into a local raw JSON file."""
from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

try:
    from .common import file_sha256
except ImportError:
    from common import file_sha256

ALLOWED_HOSTS = {"api.data.go.kr", "apis.data.go.kr"}
SENSITIVE_QUERY_NAMES = {"servicekey", "service_key", "apikey", "api_key", "key"}


def fetch_json(endpoint: str, output: Path, metadata: Path, *, key_env: str = "DATA_GO_KR_SERVICE_KEY", params: dict[str, str] | None = None, timeout: int = 30) -> dict:
    if output.resolve() == metadata.resolve():
        raise ValueError("output and metadata paths must differ")
    existing_outputs = [str(path) for path in (output, metadata) if path.exists()]
    if existing_outputs:
        raise FileExistsError(f"output already exists; choose new paths: {existing_outputs}")
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
        raise ValueError(f"endpoint must be HTTPS on one of {sorted(ALLOWED_HOSTS)}")
    existing = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    if any(name.lower() in SENSITIVE_QUERY_NAMES for name, _ in existing):
        raise ValueError("endpoint must not contain an API key; supply it only through the environment")
    if any(name.lower() in SENSITIVE_QUERY_NAMES for name in (params or {})):
        raise ValueError("API key parameters are accepted only from the environment")
    service_key = os.environ.get(key_env)
    if not service_key:
        raise RuntimeError(f"environment variable {key_env} is missing; network request was not attempted")
    query = existing + list((params or {}).items()) + [("serviceKey", service_key)]
    request_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(query), parsed.fragment))
    request = urllib.request.Request(request_url, headers={"Accept": "application/json", "User-Agent": "krc-local-toolkit/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
        content_type = response.headers.get("Content-Type", "")
        status = getattr(response, "status", None)
    try:
        json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("response was not valid UTF-8 JSON; raw response was not saved") from exc
    output.write_bytes(body)
    record = {
        "fetched_utc": datetime.now(timezone.utc).isoformat(),
        "endpoint_host": parsed.hostname,
        "endpoint_path": parsed.path,
        "parameter_names": sorted([name for name, _ in existing] + list((params or {}).keys())),
        "http_status": status,
        "content_type": content_type,
        "raw_file": output.name,
        "raw_sha256": file_sha256(output),
        "api_spec_verified": False,
        "note": "Endpoint and parameter names were supplied by the user; this tool does not assemble or certify the API specification.",
    }
    metadata.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, help="complete official endpoint; API specification is not inferred")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--metadata", required=True, type=Path)
    parser.add_argument("--key-env", default="DATA_GO_KR_SERVICE_KEY")
    parser.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--timeout", type=int, default=30)
    args = parser.parse_args()
    params: dict[str, str] = {}
    for item in args.param:
        if "=" not in item:
            raise ValueError("--param must be NAME=VALUE")
        name, value = item.split("=", 1)
        if name.lower() in SENSITIVE_QUERY_NAMES:
            raise ValueError("API key parameters are accepted only from --key-env")
        if name in params:
            raise ValueError(f"duplicate parameter: {name}")
        params[name] = value
    fetch_json(args.endpoint, args.output, args.metadata, key_env=args.key_env, params=params, timeout=args.timeout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
