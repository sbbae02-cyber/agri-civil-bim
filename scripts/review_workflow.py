"""Safely connect an explicit comparison request to a deterministic review.

Search results may be supplied only as optional metadata.  This workflow never
copies or infers a criterion value or unit from search metadata.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

try:
    from . import review_differences, safe_compare
except ImportError:
    import review_differences
    import safe_compare


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number is not accepted: {value}")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _bytes_sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _json_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _read_request_snapshot(path: Path) -> tuple[bytes, dict[str, Any]]:
    try:
        raw = path.read_bytes()
        document = json.loads(
            raw.decode("utf-8"), parse_constant=_reject_constant
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("comparison request must be valid UTF-8 JSON") from exc
    if not isinstance(document, dict):
        raise ValueError("comparison request must be an object")
    for name in ("design", "criterion"):
        value = document.get(name)
        if not isinstance(value, dict):
            raise ValueError(f"{name} must be an object")
        missing = [field for field in ("value", "unit") if field not in value]
        if missing:
            raise ValueError(f"{name} must explicitly contain: {', '.join(missing)}")
    if "search_metadata" in document and not isinstance(document["search_metadata"], dict):
        raise ValueError("search_metadata must be an object when supplied")
    return raw, document


def _cleanup_owned_staging(staging: Path) -> None:
    """Remove only the fixed files created inside this invocation's temp path."""
    for path in (
        staging / "workflow.json",
        staging / "review.json",
        staging / "comparison" / "comparison.json",
        staging / "request.snapshot.json",
    ):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    for path in (staging / "comparison", staging):
        try:
            path.rmdir()
        except OSError:
            pass


def _validate_rule_identifier(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("rule identifier must be a non-blank string")
    return value.strip()


def run(request_path: Path, output_dir: Path, rule_identifier: str) -> Path:
    request_path = Path(request_path)
    output_dir = Path(output_dir)
    if request_path.resolve() == output_dir.resolve():
        raise ValueError("request path and output directory must differ")
    if output_dir.exists():
        raise FileExistsError(f"output directory already exists: {output_dir}")

    rule_id = _validate_rule_identifier(rule_identifier)
    request_bytes, request = _read_request_snapshot(request_path)

    # Validate the complete compare/review contract before creating artifacts.
    # Only the explicit criterion object participates in comparison.
    preview = safe_compare.compare(request["design"], request["criterion"]).to_dict()
    review_differences.build_review(preview, rule_id)
    request_sha256 = _bytes_sha256(request_bytes)
    search_metadata_sha256 = (
        _json_hash(request["search_metadata"])
        if "search_metadata" in request
        else None
    )

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(prefix=".review-workflow-", dir=str(output_dir.parent))
    )
    try:
        snapshot_path = staging / "request.snapshot.json"
        with snapshot_path.open("xb") as stream:
            stream.write(request_bytes)
        comparison_dir = staging / "comparison"
        comparison_path = safe_compare.run(snapshot_path, comparison_dir)
        comparison_sha256 = _sha256(comparison_path)

        review_path = staging / "review.json"
        review_differences.run(comparison_path, review_path, rule_id)
        review_document = json.loads(review_path.read_text(encoding="utf-8"))
        if review_document.get("input_sha256") != comparison_sha256:
            raise RuntimeError("review evidence is not linked to the comparison artifact")
        review_sha256 = _sha256(review_path)

        workflow = {
            "tool": "review_workflow",
            "network_used": False,
            "rule_identifier": rule_id,
            "input": {
                "path": request_path.name,
                "sha256": request_sha256,
            },
            "search_metadata": {
                "present": search_metadata_sha256 is not None,
                "sha256": search_metadata_sha256,
                "use": "metadata only; criterion value and unit are never inferred",
            },
            "artifacts": {
                "comparison": {
                    "path": "comparison/comparison.json",
                    "sha256": comparison_sha256,
                    "input_sha256": request_sha256,
                },
                "review": {
                    "path": "review.json",
                    "sha256": review_sha256,
                    "input_sha256": comparison_sha256,
                },
            },
            "limitations": [
                "verified is input metadata and does not certify source authenticity or currency.",
                "The workflow does not infer criterion values or units from search metadata.",
                "Review text is a deterministic draft, not a final engineering decision.",
            ],
        }
        workflow_path = staging / "workflow.json"
        with workflow_path.open("x", encoding="utf-8") as stream:
            json.dump(workflow, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")

        snapshot_path.unlink()
        staging.rename(output_dir)
    except BaseException:
        _cleanup_owned_staging(staging)
        raise
    return output_dir / "workflow.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path, help="explicit design/criterion JSON request")
    parser.add_argument("--rule-identifier", required=True)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    print(run(args.request, args.output_dir, args.rule_identifier))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
