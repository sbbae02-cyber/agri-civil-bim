from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from scripts.safe_bid_api import CacheError, Contract, ContractError, RateLimitError, SafeBidClient, _RejectRedirect


LIST_PATH = "/getBidPblancListInfoCnstwk02"
ATTACH_PATH = "/getBidPblancListInfoAtchFileInfo02"
BASE_URL = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"


def synthetic_contract() -> dict:
    """Return the minimum public contract shape needed by the mocked tests."""
    common = [
        {"name": "numOfRows", "description": "page size"},
        {"name": "pageNo", "description": "page number"},
        {"name": "serviceKey", "description": "credential"},
        {"name": "type", "description": "response type"},
    ]

    def operation(path: str, division_description: str, extra_names: list[str]) -> dict:
        fields = common + [{"name": "inqryDiv", "description": division_description}]
        fields += [{"name": name, "description": "synthetic test field"} for name in extra_names]
        return {
            "operation_path": path,
            "endpoint": BASE_URL + path,
            "request_fields": fields,
            "required_request": ["numOfRows", "pageNo", "serviceKey", "inqryDiv"],
        }

    return {
        "fixture_status": "SYNTHETIC_TEST_ONLY",
        "base_url": BASE_URL,
        "operations": [
            operation(LIST_PATH, "1: created, 2: notice, 3: changed", ["inqryBgnDt", "inqryEndDt", "bidNtceNo"]),
            operation(
                "/getBidPblancListInfoCnstwkBsisAmount02",
                "1: created, 2: notice",
                ["inqryBgnDt", "inqryEndDt", "bidNtceNo"],
            ),
            operation(
                ATTACH_PATH,
                "1: published, 2: notice",
                ["inqryBgnDt", "inqryEndDt", "bidNtceNo", "bidNtceOrd", "bsnsDivCd"],
            ),
        ],
    }


class FakeResponse:
    status = 200
    headers = {"Content-Type": "application/json"}

    def __init__(self, body=b'{"response":{"header":{"resultCode":"00","resultMsg":"OK"}}}', *, status=200, headers=None):
        self.body = body
        self.status = status
        self.headers = headers or {"Content-Type": "application/json"}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


class Recorder:
    def __init__(self, response=None):
        self.calls = []
        self.response = response or FakeResponse()

    def __call__(self, request, timeout):
        self.calls.append((request, timeout))
        return self.response


def list_params(**changes):
    result = {"numOfRows": "10", "pageNo": "1", "inqryDiv": "1", "inqryBgnDt": "202611010000", "inqryEndDt": "202611072359", "type": "json"}
    result.update(changes)
    return result


class SafeBidApiTests(unittest.TestCase):
    def setUp(self):
        self.contract_root = tempfile.TemporaryDirectory()
        self.addCleanup(self.contract_root.cleanup)
        contract_path = Path(self.contract_root.name) / "synthetic-contract.json"
        contract_path.write_text(json.dumps(synthetic_contract()), encoding="utf-8")
        self.contract = Contract(contract_path)

    def client(self, root, opener=None, clock=lambda: 100.0, interval=1.0):
        return SafeBidClient(self.contract, Path(root) / "cache", opener=opener or Recorder(), clock=clock, min_interval_seconds=interval)

    def test_over_seven_days_is_blocked_before_http(self):
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(); client = self.client(td, http)
            with self.assertRaisesRegex(ValueError, "seven-day"):
                client.fetch(LIST_PATH, list_params(inqryEndDt="202611080001"), service_key="secret")
            self.assertEqual(http.calls, [])

    def test_endpoint_and_field_allowlists(self):
        with tempfile.TemporaryDirectory() as td:
            client = self.client(td)
            with self.assertRaisesRegex(ContractError, "allowlist"):
                client.fetch("/other", list_params(), service_key="secret")
            with self.assertRaisesRegex(ContractError, "unknown request"):
                client.fetch(LIST_PATH, list_params(unknown="x"), service_key="secret")

    def test_default_transport_rejects_redirects(self):
        handler = _RejectRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 302, "Found", {}, "https://other.example/"))
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(FakeResponse(status=302))
            client = self.client(td, http)
            with self.assertRaisesRegex(RuntimeError, "HTTP 302"):
                client.fetch(LIST_PATH, list_params(), service_key="secret")
            self.assertEqual(len(http.calls), 1)
            self.assertEqual(list((Path(td) / "cache" / "responses").iterdir()), [])

    def test_encoded_service_key_is_not_double_encoded_or_persisted(self):
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(); client = self.client(td, http)
            key = "abc%2Bdef%2Fghi%3D"
            result = client.fetch(LIST_PATH, list_params(), service_key=key)
            url = http.calls[0][0].full_url
            self.assertIn("serviceKey=abc%2Bdef%2Fghi%3D", url)
            self.assertNotIn("%252B", url)
            persisted = "".join(p.read_text(encoding="utf-8") for p in (Path(td) / "cache").rglob("*.json"))
            self.assertNotIn("abc", persisted)
            self.assertNotIn("serviceKey", persisted)
            self.assertNotIn("https://", persisted)
            self.assertFalse(result["cache_hit"])

    def test_same_request_is_cache_hit_without_second_http(self):
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(); client = self.client(td, http, clock=lambda: 100.0)
            first = client.fetch(LIST_PATH, list_params(), service_key="secret")
            second = client.fetch(LIST_PATH, list_params(), service_key="different-secret")
            self.assertEqual(len(http.calls), 1)
            self.assertFalse(first["cache_hit"]); self.assertTrue(second["cache_hit"])
            self.assertEqual(first["response_sha256"], second["response_sha256"])

    def test_local_rate_limit_blocks_distinct_immediate_request(self):
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(); client = self.client(td, http, clock=lambda: 100.0, interval=1.0)
            client.fetch(LIST_PATH, list_params(), service_key="secret")
            with self.assertRaisesRegex(RateLimitError, "interval"):
                client.fetch(LIST_PATH, list_params(pageNo="2"), service_key="secret")
            self.assertEqual(len(http.calls), 1)

    def test_429_stops_without_retry_and_suppresses_key(self):
        class Reject429:
            calls = 0
            def __call__(self, request, timeout):
                self.calls += 1
                raise urllib.error.HTTPError(request.full_url, 429, "limited secret-leak", {}, io.BytesIO())
        with tempfile.TemporaryDirectory() as td:
            http = Reject429(); client = self.client(td, http)
            with self.assertRaises(RateLimitError) as caught:
                client.fetch(LIST_PATH, list_params(), service_key="top-secret")
            self.assertEqual(http.calls, 1)
            self.assertNotIn("top-secret", str(caught.exception))
            self.assertEqual(list((Path(td) / "cache" / "responses").iterdir()), [])

    def test_attachment_conditional_fields_and_business_code(self):
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(); client = self.client(td, http)
            params = {"numOfRows":"10","pageNo":"1","inqryDiv":"2","bidNtceNo":"R00","bidNtceOrd":"001","bsnsDivCd":"3","type":"json"}
            client.fetch(ATTACH_PATH, params, service_key="secret")
            self.assertEqual(len(http.calls), 1)

    def test_operation_specific_divisions_and_construction_attachment_code(self):
        with tempfile.TemporaryDirectory() as td:
            client = self.client(td)
            amount_path = "/getBidPblancListInfoCnstwkBsisAmount02"
            with self.assertRaisesRegex(ValueError, "not allowed"):
                client.fetch(amount_path, list_params(inqryDiv="3"), service_key="secret")
            wrong = {"numOfRows":"10","pageNo":"1","inqryDiv":"2","bidNtceNo":"R00","bidNtceOrd":"001","bsnsDivCd":"5","type":"json"}
            with self.assertRaisesRegex(ValueError, "bsnsDivCd=3"):
                client.fetch(ATTACH_PATH, wrong, service_key="secret")

    def test_non_json_mode_and_reflected_key_are_not_cached(self):
        with tempfile.TemporaryDirectory() as td:
            client = self.client(td)
            with self.assertRaisesRegex(ValueError, "type=json"):
                client.fetch(LIST_PATH, list_params(type="xml"), service_key="secret")
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(FakeResponse(b'{"response":{"header":{"resultCode":"00","resultMsg":"\\u0074op-secret"}}}'))
            client = self.client(td, http)
            with self.assertRaisesRegex(RuntimeError, "credential material"):
                client.fetch(LIST_PATH, list_params(), service_key="top-secret")
            self.assertEqual(list((Path(td) / "cache" / "responses").iterdir()), [])

    def test_headers_are_not_persisted_and_result_is_never_marked_verified(self):
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(FakeResponse(headers={"Content-Type":"application/json; reflected=top-secret"}))
            client = self.client(td, http)
            result = client.fetch(LIST_PATH, list_params(), service_key="top-secret")
            self.assertFalse(result["api_success_verified"])
            self.assertEqual(result["api_result_status"], "unverified_raw_response")
            persisted = "".join(p.read_text(encoding="utf-8") for p in (Path(td) / "cache").rglob("*.json"))
            self.assertNotIn("reflected", persisted)
            self.assertNotIn("top-secret", persisted)
            self.assertNotIn("content_type", persisted)

    def test_arbitrary_json_is_not_cached_as_api_response(self):
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(FakeResponse(b'{"ok":true}'))
            client = self.client(td, http)
            with self.assertRaisesRegex(RuntimeError, "documented API envelope"):
                client.fetch(LIST_PATH, list_params(), service_key="secret")
            self.assertEqual(list((Path(td) / "cache" / "responses").iterdir()), [])

    def test_corrupt_cached_blob_is_rejected_without_http(self):
        with tempfile.TemporaryDirectory() as td:
            http = Recorder(); client = self.client(td, http)
            result = client.fetch(LIST_PATH, list_params(), service_key="secret")
            Path(result["response_file"]).write_bytes(b"corrupt")
            with self.assertRaisesRegex(CacheError, "SHA-256"):
                client.fetch(LIST_PATH, list_params(), service_key="secret")
            self.assertEqual(len(http.calls), 1)


if __name__ == "__main__":
    unittest.main()
