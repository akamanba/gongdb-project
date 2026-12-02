"""Print a disease-grouped PharmCAT report using the B and C mapping tables."""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from pharmcat_reader import Report, drug_key, objects, read_report, use_utf8_for_pipes


DISEASE_HEADER = ("drug_key", "rxcui", "disease_id", "disease_name", "relation", "status")
PRODUCT_HEADER = ("drug_key", "product_code", "ingredient_ko", "product_name_ko", "status")
RELATIONS = {"may_treat": "치료", "may_prevent": "예방"}
REASONS = {
    "no_match": "원자료에서 일치 항목을 찾지 못함",
    "ambiguous": "후보가 모호함",
    "error": "조회 또는 자료 처리 실패",
    "no_relation": "확인된 성분에 치료·예방 관계 없음",
}
UNKNOWN = "미상"


class MessageText(HTMLParser):
    """Keep the visible text and actual link targets from PharmCAT's HTML snippets."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.link = None

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.link = dict(attrs).get("href")
        elif tag in ("br", "p", "li", "div"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag == "a" and self.link:
            self.parts.append(f" ({self.link})")
            self.link = None
        elif tag in ("p", "li", "div"):
            self.parts.append(" ")


def plain_text(text: str) -> str:
    parser = MessageText()
    parser.feed(text)
    parser.close()
    return " ".join("".join(parser.parts).split())


def message_texts(messages) -> list[str]:
    texts = []
    for item in messages or []:
        text = item.get("message") if isinstance(item, dict) else item
        if text:
            texts.append(plain_text(text))
    return texts


def read_mapping(path, header, required_values):
    by_key = defaultdict(list)
    if not path.is_file():
        raise ValueError(f"매핑 표가 필요합니다: {path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != header:
            raise ValueError(f"{path.name}: 필요한 헤더는 {','.join(header)}입니다.")
        for raw in reader:
            if None in raw or None in raw.values():
                raise ValueError(f"{path.name} {reader.line_num}행: 열 개수를 확인하세요.")
            row = {name: value.strip() for name, value in raw.items()}
            key, status = row["drug_key"], row["status"]
            error_at = f"{path.name} {reader.line_num}행"
            if not key or key != drug_key(key):
                raise ValueError(f"{error_at}: 공통 drug_key 규칙을 확인하세요.")
            if status == "matched":
                if any(not row[name] for name in required_values):
                    raise ValueError(f"{error_at}: matched 행에 필요한 값이 없습니다.")
                if "relation" in row and row["relation"] not in RELATIONS:
                    raise ValueError(f"{error_at}: 알 수 없는 치료·예방 관계입니다.")
            elif status not in REASONS or (status == "no_relation" and "relation" not in row):
                raise ValueError(f"{error_at}: 알 수 없는 매핑 상태 {status!r}")
            if by_key[key] and by_key[key][0]["status"] != status:
                raise ValueError(f"{error_at}: {key}에 서로 다른 매핑 상태가 있습니다.")
            by_key[key].append(row)
    return by_key


def missing_reason(rows):
    return REASONS[rows[0]["status"]] if rows else "매핑 표에 이 약물 행이 없음"


def flag_text(value):
    if value is True:
        return "표시 있음"
    if value is False:
        return "표시 없음"
    return UNKNOWN


def call_text(call, symbol=None):
    gene = call.get("gene") or symbol or UNKNOWN
    phenotypes = ", ".join(call.get("phenotypes") or []) or UNKNOWN
    return f"{gene} {call.get('label') or UNKNOWN} · {phenotypes}"


def annotation_lines(annotation, source_notes):
    wording = plain_text(annotation.get("drugRecommendation") or "")
    classification = annotation.get("classification") or UNKNOWN
    notes = message_texts(annotation.get("messages"))
    if classification.casefold() == "no recommendation" or wording.casefold() == "no recommendation":
        state = "지침이 별도 권고를 제시하지 않음"
    elif wording:
        state = "권고 원문"
    elif source_notes or notes:
        state = "지침·추가 안내 참조"
    else:
        state = "권고 문구 없음"

    lines = [f"      [{state}] {wording}".rstrip()]
    lines.append(
        f"        적용 상황 {annotation.get('population') or UNKNOWN} | "
        f"강도 {classification} | 대체약 {flag_text(annotation.get('alternateDrugAvailable'))} | "
        f"용량 정보 {flag_text(annotation.get('dosingInformation'))}"
    )
    # Each genotype is an alternative. The diplotypes within it apply together.
    for genotype in objects(annotation, "genotypes"):
        calls = [call_text(call) for call in objects(genotype, "diplotypes")]
        if calls:
            lines.append("        권고에 연결된 유전형  " + " + ".join(calls))
    for implication in annotation.get("implications") or []:
        lines.append("        의미  " + plain_text(implication))
    for note in notes:
        lines.append("        안내  " + note)
    return lines


def source_lines(source, entry):
    lines = [f"    출처  {source}"]
    notes = message_texts(entry.get("messages"))
    guidelines = objects(entry, "guidelines")
    if not guidelines:
        lines.append("      [해당 권고 데이터 없음]")
    printed_urls = set()
    for guideline in guidelines:
        name = guideline.get("name") or guideline.get("id")
        if name:
            lines.append(f"      {name}")
        annotations = objects(guideline, "annotations")
        if not annotations:
            lines.append("      [해당 권고 데이터 없음]")
        for annotation in annotations:
            lines.extend(annotation_lines(annotation, notes))
        url = guideline.get("url")
        if url:
            lines.append("      근거  " + url)
            printed_urls.add(url)
    for url in entry.get("urls") or []:
        if url and url not in printed_urls:
            lines.append("      근거  " + url)
            printed_urls.add(url)
    for citation in objects(entry, "citations"):
        url = citation.get("_sameAs")
        title = citation.get("title") or ""
        if not title and citation.get("pmid"):
            title = f"PMID {citation['pmid']}"
        if url and url not in printed_urls:
            lines.append(f"      참고문헌  {title} ({url})" if title else f"      참고문헌  {url}")
            printed_urls.add(url)
        elif title and not url:
            lines.append("      참고문헌  " + title)
    for note in notes:
        lines.append("      약물 안내  " + note)
    return lines


def drug_lines(sources, products, personal_calls):
    lines = []
    if products and products[0]["status"] == "matched":
        seen = set()
        for product in sorted(products, key=lambda row: row["product_code"]):
            code = product["product_code"]
            if code in seen:
                continue
            seen.add(code)
            lines.append(
                f"    국내 제품  {product['product_name_ko']} ({code}) | "
                f"성분 {product['ingredient_ko'] or UNKNOWN}"
            )
    else:
        lines.append("    국내 제품 매핑 없음 · " + missing_reason(products))
    for call in personal_calls:
        lines.append("    개인 결과  " + call)
    for source, entry in sources.items():
        lines.extend(source_lines(source, entry))
    return lines


@dataclass
class Disease:
    name: str
    # Drug keys are unique within a disease, even if both relations apply.
    drugs: dict[str, set[str]] = field(default_factory=dict)


def render_report(report: Report, data_dir: Path, disease: str | None = None) -> str:
    diseases = read_mapping(data_dir / "drug_diseases.csv", DISEASE_HEADER,
                            ("disease_id", "disease_name", "rxcui"))
    products = read_mapping(data_dir / "drug_products_kr.csv", PRODUCT_HEADER,
                            ("product_code", "product_name_ko"))
    groups: dict[str, Disease] = {}
    unmapped = {}
    blocks = {}
    names = {}
    calls_by_gene = {}
    calls_by_drug = defaultdict(list)
    for symbol, gene in sorted(report.genes.items()):
        calls = [call_text(call, symbol) for call in objects(gene, "sourceDiplotypes")]
        calls_by_gene[symbol] = calls or [f"{symbol} · 원본 유전형 정보 없음"]
        related = {drug_key(item["name"]) for item in objects(gene, "relatedDrugs") if item.get("name")}
        for key in related:
            calls_by_drug[key].extend(calls_by_gene[symbol])

    for key, sources in report.drugs.items():
        names[key] = next(iter(sources.values())).get("name") or key
        blocks[key] = drug_lines(sources, products.get(key), calls_by_drug[key])
        rows = diseases.get(key)
        if not rows or rows[0]["status"] != "matched":
            unmapped[key] = missing_reason(rows)
            continue
        for row in rows:
            group = groups.setdefault(row["disease_id"], Disease(row["disease_name"]))
            if group.name != row["disease_name"]:
                raise ValueError(f"{row['disease_id']}: 같은 질환 ID의 명칭이 다릅니다.")
            group.drugs.setdefault(key, set()).add(row["relation"])

    lines = [f"PharmCAT {report.pharmcat_version or UNKNOWN} | 데이터 {report.data_version or UNKNOWN}"]
    if disease is None:
        lines.append("\n개인 유전형·표현형")
        for calls in calls_by_gene.values():
            lines.extend("  " + call for call in calls)
    lines.append("\nRxClass 관련 질환")
    selected = disease.strip().casefold() if disease is not None else None
    found = False
    for identifier, group in sorted(groups.items(), key=lambda item: (item[1].name.casefold(), item[0])):
        if selected is not None and selected not in (identifier.casefold(), group.name.casefold()):
            continue
        found = True
        lines.append(f"\n{group.name} ({identifier})")
        for key, values in sorted(group.drugs.items()):
            relations = ", ".join(label for rel, label in RELATIONS.items() if rel in values)
            lines.append(f"  {names[key]} [{relations}]")
            lines.extend(blocks[key])
    if not found:
        lines.append("  해당하는 질환 연결이 없습니다.")
    if unmapped and disease is None:
        lines.append("\n질환 미매핑")
        for key, reason in sorted(unmapped.items()):
            lines.append(f"  {names[key]} · {reason}")
            lines.extend(blocks[key])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="PharmCAT 개인별 질환·약물 보고서")
    parser.add_argument("--report", required=True, type=Path, help="PharmCAT *.report.json")
    parser.add_argument("--data-dir", default=Path("data"), type=Path, help="B·C 매핑 CSV 폴더")
    parser.add_argument("--disease", help="RxClass 질환 ID 또는 질환명으로 결과를 선택")
    args = parser.parse_args()
    try:
        result = render_report(read_report(args.report), args.data_dir, args.disease)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"보고서 생성 실패: {exc}\n")
    print(result)


if __name__ == "__main__":
    use_utf8_for_pipes()
    main()
