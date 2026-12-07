"""Read a PharmCAT report and build the versioned public drug catalog."""

from __future__ import annotations

import argparse
import base64
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from http.client import IncompleteRead
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


CATALOG_URL = (
    "https://api.github.com/repos/PharmGKB/PharmCAT/contents/"
    "docs/Genes-Drugs.md?ref=v3.4.0"
)
CATALOG_COUNT = 197
CATALOG_HEADER = ("drug_key", "pharmcat_name")
# Provenance for the tagged snapshot shipped in a fresh checkout, before its first refresh.
SHIPPED_CATALOG_DATE = "2026-12-02"
SHIPPED_CATALOG_SHA256 = "cdde622362ad093d44072c99ce05df75d3fb9c01261ba082fb3f15a60d3fa4d8"


def use_utf8_for_pipes() -> None:
    """Keep Korean text and Unicode genotype labels intact in redirected CLI output."""
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def drug_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def catalog_names(markdown: str) -> list[str]:
    """Read only the first column of the Drugs table, preserving source spelling."""
    lines = iter(line.strip() for line in markdown.splitlines())
    if not any(line == "## Drugs" for line in lines):
        raise ValueError("공식 문서에 Drugs 절이 없습니다.")
    for line in lines:
        if line.startswith("#"):
            raise ValueError("Drugs 절에 약물 표가 없습니다.")
        if line.startswith("|") and line.split("|")[1].strip() == "Drug":
            break
    else:
        raise ValueError("공식 약물 표의 Drug 열을 찾을 수 없습니다.")

    separator = next(lines, "")
    if not separator.startswith("|") or separator.split("|")[1].strip(" :-"):
        raise ValueError("공식 약물 표의 구분 행을 확인하세요.")
    names = []
    for line in lines:
        if not line.startswith("|"):
            break
        names.append(line.split("|")[1].strip())
    keys = {drug_key(name) for name in names}
    if "" in keys or len(names) != CATALOG_COUNT or len(keys) != CATALOG_COUNT:
        raise ValueError(f"PharmCAT v3.4.0 약물 표 검증 실패: {len(names)}행, 고유 키 {len(keys)}개")
    return names


def fetch_catalog_markdown() -> str:
    request = Request(CATALOG_URL, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "gongdb-project",
    })
    for attempt in range(3):
        try:
            with urlopen(request, timeout=20) as response:
                payload = json.load(response)
        except HTTPError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError, ConnectionError, IncompleteRead):
            if attempt == 2:
                raise
        else:
            if not isinstance(payload, dict) or payload.get("encoding") != "base64":
                raise ValueError("GitHub Contents API에서 base64 파일 본문을 받지 못했습니다.")
            content = payload.get("content")
            if not isinstance(content, str):
                raise ValueError("GitHub Contents API 응답에 파일 본문이 없습니다.")
            return base64.b64decode("".join(content.split()), validate=True).decode("utf-8")
        time.sleep(2 ** attempt)
    raise RuntimeError("GitHub Contents API 조회 실패")


def atomic_write(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        temp_path.write_bytes(data)
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def previous_fetch_date(path: Path, receipt_path: Path) -> str | None:
    if not path.is_file():
        return None
    contents = path.read_bytes()
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        receipt = None
    if (isinstance(receipt, dict) and receipt.get("url") == CATALOG_URL
            and isinstance(receipt.get("fetched_at"), str) and receipt["fetched_at"]
            and receipt.get("sha256") == hashlib.sha256(contents).hexdigest()):
        return receipt["fetched_at"]
    # Git on Windows can check out the same CSV with CRLF line endings.
    if hashlib.sha256(contents.replace(b"\r\n", b"\n")).hexdigest() == SHIPPED_CATALOG_SHA256:
        return SHIPPED_CATALOG_DATE
    return None


def refresh_catalog(out_dir: Path) -> Path:
    """Refresh the CSV atomically; a verified earlier download can be used offline."""
    path = out_dir / "drug_catalog.csv"
    receipt_path = out_dir / ".drug_catalog.fetch.json"
    try:
        names = catalog_names(fetch_catalog_markdown())
    except (OSError, ValueError, IncompleteRead) as exc:
        fetched_at = previous_fetch_date(path, receipt_path)
        if not fetched_at:
            raise ValueError(
                f"공식 목록 갱신 실패: {exc}. 출처 {CATALOG_URL}. "
                "확인 가능한 이전 API 조회 기록이 없습니다. 기존 CSV는 보존했습니다."
            ) from exc
        print(f"이번 조회 실패: {exc}\n이전 성공본 사용: {fetched_at} {CATALOG_URL}",
              file=sys.stderr)
        return path

    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(CATALOG_HEADER)
    writer.writerows((drug_key(name), name) for name in names)
    data = output.getvalue().encode("utf-8")
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    receipt = {"url": CATALOG_URL, "fetched_at": fetched_at, "sha256": hashlib.sha256(data).hexdigest()}
    out_dir.mkdir(parents=True, exist_ok=True)
    atomic_write(path, data)
    atomic_write(receipt_path, (json.dumps(receipt, indent=2) + "\n").encode("utf-8"))
    return path


@dataclass
class Report:
    pharmcat_version: str | None
    data_version: str | None
    genes: dict
    # Outer key is the shared drug key. Inner keys are the original source labels.
    drugs: dict[str, dict[str, dict]]
    genome_build: str | None = None


def objects(record: dict, field: str) -> list[dict]:
    """Read an optional PharmCAT array of objects; report malformed structures."""
    value = record.get(field)
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError(f"PharmCAT의 {field} 필드에는 객체 배열이 필요합니다.")
    return value


def read_report(path: Path) -> Report:
    with path.open(encoding="utf-8-sig") as handle:
        raw = json.load(handle)
    if not isinstance(raw, dict) or not all(isinstance(raw.get(k), dict) for k in ("genes", "drugs")):
        raise ValueError(f"{path.name}: genes와 drugs가 있는 PharmCAT report.json을 입력하세요.")

    genes = dict(raw["genes"])
    # PharmCAT stores calls with no guideline annotation separately (e.g. F2, F5).
    for gene in objects(raw, "unannotatedGeneCalls"):
        if not gene.get("geneSymbol"):
            raise ValueError(f"{path.name}: unannotatedGeneCalls 형식을 확인하세요.")
        genes.setdefault(gene["geneSymbol"], gene)

    if any(not isinstance(gene, dict) for gene in genes.values()):
        raise ValueError(f"{path.name}: genes의 유전자별 객체를 확인하세요.")

    drugs: dict[str, dict[str, dict]] = {}
    for source, entries in raw["drugs"].items():
        if not isinstance(entries, dict):
            raise ValueError(f"{source}: 약물별 객체가 필요합니다.")
        for name, entry in entries.items():
            if not isinstance(entry, dict) or not drug_key(name):
                raise ValueError(f"{source}: 약물 항목 형식을 확인하세요.")
            sources = drugs.setdefault(drug_key(name), {})
            if source in sources:
                raise ValueError(f"{name}: {source}의 약물 키가 중복됩니다.")
            sources[source] = entry if entry.get("name") else {**entry, "name": name}
    return Report(raw.get("pharmcatVersion"), raw.get("dataVersion"), genes, drugs,
                  (raw.get("matcherMetadata") or {}).get("genomeBuild"))


def main() -> int:
    parser = argparse.ArgumentParser(description="PharmCAT v3.4.0 공식 지원 약물 목록 생성")
    parser.add_argument("--build-catalog", action="store_true", required=True)
    parser.add_argument("--out-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    try:
        path = refresh_catalog(args.out_dir)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"목록 생성 실패: {exc}\n")
    print(f"{path} ({CATALOG_COUNT}개)")
    return 0


if __name__ == "__main__":
    use_utf8_for_pipes()
    raise SystemExit(main())
