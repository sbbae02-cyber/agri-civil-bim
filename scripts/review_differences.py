"""Create deterministic Korean review drafts only for valid ``다름`` results.

The tool consumes JSON produced by ``compare_values.py``.  It does not call an
LLM, invent a criterion, convert units, or recalculate either input value.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

try:
    from .common import decimal_value
except ImportError:
    from common import decimal_value

STATUSES = {"같음", "다름", "확인 불가"}
SOURCE_FIELDS = ("title", "url", "version", "clause", "verified")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number is not accepted: {value}")


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("input must be valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("input JSON must be an object")
    return value


def _comparisons(document: dict[str, Any]) -> list[dict[str, Any]]:
    if "comparisons" not in document:
        return [document]
    values = document["comparisons"]
    if not isinstance(values, list) or not values:
        raise ValueError("comparisons must be a non-empty array")
    if not all(isinstance(value, dict) for value in values):
        raise ValueError("each comparison must be an object")
    return values


def _validate_value(value: Any, field: str, status: str) -> Any:
    if value is None and status == "확인 불가":
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-blank decimal string")
    return decimal_value(value, field, nonnegative=False)


def _source_issue(source: Any) -> str | None:
    if not isinstance(source, dict):
        return "기준 출처 객체가 없습니다."
    missing = [field for field in SOURCE_FIELDS if source.get(field) in (None, "")]
    if missing:
        return "기준 출처 필드가 누락되었습니다: " + ", ".join(missing)
    if source.get("verified") is not True:
        return "기준 출처의 verified가 TRUE가 아닙니다."
    if not all(isinstance(source[field], str) and source[field].strip() for field in SOURCE_FIELDS[:-1]):
        return "기준 출처 문자열 필드가 올바르지 않습니다."
    return None


def _rule_identifier(item: dict[str, Any], fallback: str | None, multiple: bool) -> str | None:
    value = item.get("rule_identifier")
    if isinstance(value, str) and value.strip():
        return value
    if not multiple and isinstance(fallback, str) and fallback.strip():
        return fallback
    return None


def build_review(document: dict[str, Any], rule_identifier: str | None = None) -> dict[str, Any]:
    comparisons = _comparisons(document)
    status_counts = {status: 0 for status in ("같음", "다름", "확인 불가")}
    review_counts = {"초안 생성": 0, "대상 제외": 0, "확인 불가": 0}
    results: list[dict[str, Any]] = []
    multiple = len(comparisons) > 1

    for index, item in enumerate(comparisons):
        status = item.get("status")
        if status not in STATUSES:
            raise ValueError(f"comparisons[{index}].status must be 같음, 다름, or 확인 불가")
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"comparisons[{index}].reason must be a non-blank string")
        design_number = _validate_value(item.get("design_value"), f"comparisons[{index}].design_value", status)
        criterion_number = _validate_value(item.get("criterion_value"), f"comparisons[{index}].criterion_value", status)
        if status != "확인 불가" and ((design_number == criterion_number) != (status == "같음")):
            raise ValueError(f"comparisons[{index}].status conflicts with the exact decimal values")
        unit = item.get("unit")
        if status != "확인 불가" and (not isinstance(unit, str) or not unit.strip()):
            raise ValueError(f"comparisons[{index}].unit must be a non-blank string")

        status_counts[status] += 1
        rule_id = _rule_identifier(item, rule_identifier, multiple)
        source = item.get("source")
        evidence = {
            "rule_identifier": rule_id,
            "status": status,
            "reason": reason,
            "design_value": item.get("design_value"),
            "criterion_value": item.get("criterion_value"),
            "unit": unit,
            "source": source,
        }
        result: dict[str, Any] = {"evidence": evidence, "draft": None}
        if status == "확인 불가":
            result.update({"review_status": "대상 제외", "review_reason": f"{status} 항목은 검토의견 초안 대상이 아닙니다."})
        elif rule_id is None:
            result.update({"review_status": "확인 불가", "review_reason": "규칙 식별자가 없습니다."})
        elif (issue := _source_issue(source)) is not None:
            result.update({"review_status": "확인 불가", "review_reason": issue})
        elif status == "같음":
            result.update({"review_status": "대상 제외", "review_reason": "같음 항목은 검토의견 초안 대상이 아닙니다."})
        else:
            result["review_status"] = "초안 생성"
            result["review_reason"] = "다름 상태와 추적 근거가 확인되었습니다."
            result["draft"] = (
                f"규칙 {rule_id}: 설계값 {item['design_value']} {unit}과 기준값 "
                f"{item['criterion_value']} {unit}이 다릅니다. 기준 출처 "
                f"{source['title']} (버전 {source['version']}, 조항 {source['clause']}, "
                f"{source['url']}) 및 원본 입력·적용조건을 확인해 주십시오."
            )
        review_counts[result["review_status"]] += 1
        results.append(result)

    return {
        "tool": "review_differences",
        "deterministic_template": True,
        "network_used": False,
        "status_counts": status_counts,
        "review_counts": review_counts,
        "results": results,
        "limitations": [
            "검토의견은 확정 판정이 아닌 초안입니다.",
            "입력 비교 결과의 값·단위·출처·규칙 식별자를 재검증하거나 보완하지 않습니다.",
            "verified는 입력 메타데이터이며 출처 진위나 최신성을 자체 인증하지 않습니다.",
        ],
    }


def run(input_path: Path, output_path: Path, rule_identifier: str | None = None) -> Path:
    input_path = Path(input_path)
    output_path = Path(output_path)
    if input_path.resolve() == output_path.resolve():
        raise ValueError("input and output paths must differ")
    if output_path.exists():
        raise FileExistsError(f"refusing to overwrite existing output: {output_path}")
    document = _load(input_path)
    result = build_review(document, rule_identifier)
    result["input_sha256"] = _sha256(input_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--rule-identifier", help="fallback for a single comparison result")
    args = parser.parse_args()
    print(run(args.input, args.output, args.rule_identifier))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
