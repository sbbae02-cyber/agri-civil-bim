"""Extract local PDF text/tables and clause candidates; output is never certified rules."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

try:
    from .common import file_sha256
except ImportError:
    from common import file_sha256

CLAUSE = re.compile(r"(?m)^\s*((?:\d+\.){1,4}\d*|\d+\.\d+(?:\.\d+)*)\s+(.{2,120})$")


def _escape(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ").strip()


def extract_pdf(path: Path) -> tuple[str, dict]:
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError as exc:
            raise RuntimeError("PyMuPDF is required: install package 'pymupdf' in the local environment") from exc
    try:
        import pdfplumber
    except ImportError:
        pdfplumber = None

    pages: list[str] = []
    candidates: list[dict] = []
    with fitz.open(path) as document:
        for number, page in enumerate(document, 1):
            text = page.get_text("text")
            pages.append(f"<!-- PDF page {number}; extraction only -->\n\n{text.strip()}\n")
            for match in CLAUSE.finditer(text):
                candidates.append({"page": number, "clause_candidate": match.group(1), "title_candidate": match.group(2).strip(), "certified": False})

    table_sections: list[str] = []
    if pdfplumber is not None:
        with pdfplumber.open(path) as document:
            for page_number, page in enumerate(document.pages, 1):
                for table_number, table in enumerate(page.extract_tables() or [], 1):
                    if not table:
                        continue
                    width = max(len(row) for row in table)
                    rows = [[_escape(cell or "") for cell in row] + [""] * (width - len(row)) for row in table]
                    header = rows[0]
                    table_sections.append(f"\n<!-- candidate table: page {page_number}, table {table_number}; verify against original -->\n")
                    table_sections.append("| " + " | ".join(header) + " |\n")
                    table_sections.append("| " + " | ".join(["---"] * width) + " |\n")
                    for row in rows[1:]:
                        table_sections.append("| " + " | ".join(row) + " |\n")

    warning = "# 비인증 추출본\n\n이 파일의 텍스트·표·조항번호는 자동 추출 후보입니다. 수치·수식·표는 원본 PDF에서 직접 검증해야 합니다.\n\n"
    metadata = {"source_file": path.name, "source_sha256": file_sha256(path), "page_count": len(pages), "clause_candidates": candidates, "certified_rules": False,
                "table_extractor": "pdfplumber" if pdfplumber is not None else "unavailable"}
    return warning + "\n".join(pages) + "\n".join(table_sections), metadata


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--markdown", required=True, type=Path)
    parser.add_argument("--metadata", required=True, type=Path)
    args = parser.parse_args()
    markdown, metadata = extract_pdf(args.pdf)
    args.markdown.write_text(markdown, encoding="utf-8")
    args.metadata.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
