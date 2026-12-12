"""Print a disease-grouped PharmCAT report using the B and C mapping tables."""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import sys
import report_ko as ko
import report_menu as menu
import variant_menu
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from pharmcat_reader import Report, drug_key, objects, read_report, use_utf8_for_pipes


DISEASE_HEADER = ("drug_key", "rxcui", "disease_id", "disease_name", "relation", "status")
PRODUCT_HEADER = ("drug_key", "product_code", "ingredient_ko", "product_name_ko", "status")
RELATIONS = {
    "may_treat": "치료",
    "may_prevent": "예방",
    "ingredient_may_treat": "구성 성분 기준 · 치료 관련",
    "ingredient_may_prevent": "구성 성분 기준 · 예방 관련",
}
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
        actual_header = tuple(reader.fieldnames or ())
        has_product_reason = header == PRODUCT_HEADER and actual_header == (*header, "reason")
        if actual_header != header and not has_product_reason:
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
    if not rows:
        return "매핑 표에 이 약물 행이 없음"
    return rows[0].get("reason") or REASONS[rows[0]["status"]]


def flag_text(value):
    if value is True:
        return "표시 있음"
    if value is False:
        return "표시 없음"
    return UNKNOWN


def call_text(call, symbol=None, *, korean=False):
    gene = call.get("gene") or symbol or UNKNOWN
    label = call.get("label") or UNKNOWN
    phenotypes = call.get("phenotypes") or []
    if korean:
        label = {"Unknown": "알 수 없음", "Unknown/Unknown": "알 수 없음",
                 "No Result": "판정 결과 없음"}.get(label, label)
        phenotypes = [ko.phenotype(value) for value in phenotypes]
    return f"{gene} {label} · {', '.join(phenotypes) or UNKNOWN}"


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


def source_lines(source, entry, include_references=True):
    lines = [f"    출처  {source}"]
    notes = message_texts(entry.get("messages"))
    guidelines = objects(entry, "guidelines")
    if not guidelines:
        lines.append("      [해당 권고 데이터 없음]")
    for guideline in guidelines:
        name = guideline.get("name") or guideline.get("id")
        if name:
            lines.append(f"      {name}")
        annotations = objects(guideline, "annotations")
        if not annotations:
            lines.append("      [해당 권고 데이터 없음]")
        for annotation in annotations:
            lines.extend(annotation_lines(annotation, notes))
    if include_references:
        lines.extend(reference_lines(entry))
    for note in notes:
        lines.append("      약물 안내  " + note)
    return lines


def reference_lines(entry):
    lines = []
    printed_urls = set()
    for guideline in objects(entry, "guidelines"):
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


@dataclass
class ReportIndex:
    groups: dict
    products: dict
    unmapped: dict
    names: dict
    calls_by_gene: dict
    calls_by_drug: dict


def index_report(report: Report, data_dir: Path, *, korean=False) -> ReportIndex:
    diseases = read_mapping(data_dir / "drug_diseases.csv", DISEASE_HEADER,
                            ("disease_id", "disease_name", "rxcui"))
    products = read_mapping(data_dir / "drug_products_kr.csv", PRODUCT_HEADER,
                            ("product_code", "product_name_ko"))
    groups: dict[str, Disease] = {}
    unmapped = {}
    names = {}
    calls_by_gene = {}
    calls_by_drug = defaultdict(list)
    for symbol, gene in sorted(report.genes.items()):
        calls = [call_text(call, symbol, korean=korean) for call in objects(gene, "sourceDiplotypes")]
        calls_by_gene[symbol] = calls or [f"{symbol} · 원본 유전형 정보 없음"]
        related = {drug_key(item["name"]) for item in objects(gene, "relatedDrugs") if item.get("name")}
        for key in related:
            calls_by_drug[key].extend(calls_by_gene[symbol])

    for key, sources in report.drugs.items():
        names[key] = next(iter(sources.values())).get("name") or key
        rows = diseases.get(key)
        if not rows or rows[0]["status"] != "matched":
            unmapped[key] = missing_reason(rows)
            continue
        for row in rows:
            group = groups.setdefault(row["disease_id"], Disease(row["disease_name"]))
            if group.name != row["disease_name"]:
                raise ValueError(f"{row['disease_id']}: 같은 질환 ID의 명칭이 다릅니다.")
            group.drugs.setdefault(key, set()).add(row["relation"])

    return ReportIndex(groups, products, unmapped, names, calls_by_gene, calls_by_drug)


def render_report(report: Report, data_dir: Path, disease: str | None = None) -> str:
    index = index_report(report, data_dir)
    groups, unmapped, names = index.groups, index.unmapped, index.names
    calls_by_gene = index.calls_by_gene
    blocks = {key: drug_lines(sources, index.products.get(key), index.calls_by_drug[key])
              for key, sources in report.drugs.items()}
    translations = menu.disease_names() if disease else {}
    lines = [f"PharmCAT {report.pharmcat_version or UNKNOWN} | 데이터 {report.data_version or UNKNOWN}"]
    if disease is None:
        lines.append("\n개인 유전형·표현형")
        for calls in calls_by_gene.values():
            lines.extend("  " + call for call in calls)
    lines.append("\nRxClass 관련 질환")
    selected = disease.strip().casefold() if disease is not None else None
    found = False
    for identifier, group in sorted(groups.items(), key=lambda item: (item[1].name.casefold(), item[0])):
        if selected is not None and not menu.matches(selected, identifier, group.name, translations):
            continue
        found = True
        lines.append(f"\n{group.name} ({identifier})")
        for key, values in sorted(group.drugs.items()):
            relations = ", ".join(label for rel, label in RELATIONS.items() if rel in values)
            lines.append(f"  {drug_label(key, names[key])} [{relations}]")
            lines.extend(blocks[key])
    if not found:
        lines.append("  해당하는 질환 연결이 없습니다.")
    if unmapped and disease is None:
        lines.append("\n질환 미매핑")
        for key, reason in sorted(unmapped.items()):
            lines.append(f"  {drug_label(key, names[key])} · {reason}")
            lines.extend(blocks[key])
    return "\n".join(lines)


def split_product_specification(name):
    base, separator, suffix = name.rpartition("_(")
    if separator and suffix.endswith(")") and suffix[:-1].strip():
        return base, suffix[:-1].strip()
    return name, ""


def product_summary(rows):
    if not rows:
        return "국내 제품 연결 미확정 · 매핑 표에 이 약물 행이 없음", []
    status = rows[0]["status"]
    if status != "matched":
        reason = rows[0].get("reason") or {
            "ambiguous": "성분 구성 또는 제품코드 대조 미확정",
            "no_match": "조회 자료에서 연결 가능한 국내 제품코드를 찾지 못함",
            "error": "제품 정보 조회 또는 처리 실패",
        }[status]
        return "국내 제품 연결 미확정 · " + reason, []
    unique = {row["product_code"]: row for row in rows}
    products = sorted(unique.values(), key=lambda r: (r["product_name_ko"], r["product_code"]))
    verified = sum(bool(split_product_specification(row["product_name_ko"])[1]) for row in products)
    return f"연결된 국내 제품 {len(products)}건 · 규격 확인 {verified}건", products


def drug_label(key, name, products=()):
    translated = ko.drug_names().get(key)
    if translated:
        return f"{translated} ({key})"
    ingredients = sorted({p["ingredient_ko"] for p in products if p["ingredient_ko"]})
    return f"{', '.join(ingredients)} ({name})" if ingredients else name


def korean_source_lines(source, entry):
    lines = [f"    {ko.SOURCES.get(source, source)}"]
    guidelines = objects(entry, "guidelines")
    if not guidelines:
        lines.append("      [해당 권고 데이터 없음]")
    for guideline in guidelines:
        if len(guidelines) > 1 and (guideline.get("name") or guideline.get("id")):
            lines.append("      " + (guideline.get("name") or guideline["id"]))
        annotations = objects(guideline, "annotations")
        if not annotations:
            lines.append("      [해당 권고 데이터 없음]")
        for annotation in annotations:
            situation = annotation.get("population") or "원문에 대상 미표기"
            strength = annotation.get("classification") or UNKNOWN
            lines.append(f"      적용 대상  {ko.POPULATIONS.get(situation, situation)}"
                         f"  |  권고 강도  {ko.CLASSIFICATIONS.get(strength, strength)}")
            text = plain_text(annotation.get("drugRecommendation") or "")
            if text:
                translated = ko.recommendations().get(text)
                lines.append("        " + (translated or f"[영문 원문] {text}"))
            elif strength.casefold() == "no recommendation":
                lines.append("        지침에서 별도 권고를 제시하지 않음")
            elif entry.get("messages") or annotation.get("messages"):
                lines.append("        지침·추가 안내 참조 (1번 원문·문헌 보기)")
            else:
                lines.append("        권고 문구 없음")
            for genotype in objects(annotation, "genotypes"):
                calls = [call_text(call, korean=True) for call in objects(genotype, "diplotypes")]
                if calls:
                    lines.append("        연결된 유전형  " + " + ".join(calls))
            if text and annotation.get("messages"):
                lines.append("        이 권고에 대한 추가 안내가 있습니다 (1번 원문·문헌 보기).")
            lines.append("")
    if entry.get("messages"):
        lines.append("      약물에 대한 추가 안내가 있습니다 (1번 원문·문헌 보기).")
    return lines


def show_drug(report, index, key, summary):
    print("    " + summary)
    print("\n  내 유전자 결과")
    for call in index.calls_by_drug[key]:
        print("    " + call)
    if not index.calls_by_drug[key]:
        print("    연결된 개인 유전자 결과 없음")
    print("\n  적용 상황별 약물 권고")
    for source, entry in report.drugs[key].items():
        print("\n".join(korean_source_lines(source, entry)))


DETAIL_OPTIONS = ["영문 원문·문헌 보기", "국내 제품 보기"]


def show_drug_detail(report, index, key, label, mode):
    if mode == 1:
        summary, products = product_summary(index.products.get(key))
        lines = ["품목명 · 규격 · 보험코드 · 성분명"] if products else []
        for row in products:
            name, specification = split_product_specification(row["product_name_ko"])
            specification = specification or "규격 미확인"
            lines.append(f"{name} · {specification} · {row['product_code']} · {row['ingredient_ko'] or UNKNOWN}")
        title = f"{label} · {summary}"
    else:
        title = f"{label} · 영문 원문·문헌"
        lines = []
        for source, entry in report.drugs[key].items():
            lines.extend(source_lines(source, entry, include_references=False))
            refs = reference_lines(entry)
            if refs:
                lines.extend(["", "    근거·참고문헌", *refs])
            lines.append("")
    menu.show_pages(title, lines)


def browse_group(report, index, identifier, translations):
    group = index.groups[identifier]
    keys = sorted(group.drugs)
    labels = []
    print("\n" + "═" * 48)
    print(menu.disease_label(identifier, index.groups, translations))
    print(f"PharmCAT {report.pharmcat_version} · 데이터 {report.data_version} · 약물 {len(keys)}개")
    for n, key in enumerate(keys, 1):
        relations = ", ".join(label for rel, label in RELATIONS.items() if rel in group.drugs[key])
        summary, products = product_summary(index.products.get(key))
        label = drug_label(key, index.names[key], products)
        labels.append(label)
        print("\n" + "─" * 48)
        print(f"[{n}] {label}  ·  {relations}")
        show_drug(report, index, key, summary)

    while True:
        mode = menu.choose("상세 보기", DETAIL_OPTIONS, "질환 선택")
        if mode is None:
            return
        drug = menu.choose("약물 선택", labels)
        if drug is not None:
            show_drug_detail(report, index, keys[drug], labels[drug], mode)


@dataclass
class DrugReview:
    actions: list[str] = field(default_factory=list)
    pending: set[str] = field(default_factory=set)


def incomplete_call(call):
    missing = {"unknown", "no result", "indeterminate"}
    label = (call.get("label") or "").casefold()
    return (not label or any(part.strip() in missing for part in label.split("/"))
            or any(p.casefold() in missing for p in call.get("phenotypes") or []))


def classify_annotation(review, annotation, source, records):
    calls = [call for gt in objects(annotation, "genotypes") for call in objects(gt, "diplotypes")]
    for call in calls:
        if incomplete_call(call):
            review.pending.add(f"{source} · {call.get('gene') or '연결 유전자'} 판정 불완전")
    text = plain_text(annotation.get("drugRecommendation") or "")
    if not text:
        if (annotation.get("classification") or "").casefold() != "no recommendation":
            review.pending.add(f"{source} · 권고 본문 없음")
        return
    record = records.get(text)
    if record is None or record.get("actions") is None:
        review.pending.add(f"{source} · 조치 유형 미분류")
        return
    if not record["actions"]:
        return
    population = annotation.get("population")
    context = [record["condition"]]
    if population and population not in ("general", "n/a"):
        target = ko.POPULATIONS.get(population, population)
        if target not in context:
            context.append(target)
    genes = sorted({call["gene"] for call in calls if call.get("gene")})
    if genes:
        context.append("연결 유전자 " + ", ".join(genes))
    labels = " · ".join(record["actions"])
    line = f"[{labels}] " + " · ".join([*context, source])
    if line not in review.actions:
        review.actions.append(line)


def review_drugs(report):
    records = ko.recommendation_records()
    reviews = {key: DrugReview() for key in report.drugs}
    for gene, entry in report.genes.items():
        calls = objects(entry, "sourceDiplotypes")
        if not calls or any(incomplete_call(call) for call in calls):
            for related in objects(entry, "relatedDrugs"):
                key = drug_key(related.get("name") or "")
                if key in reviews:
                    reviews[key].pending.add(f"{gene} 개인 판정 불완전")
    for key, sources in report.drugs.items():
        review = reviews[key]
        for source, entry in sources.items():
            label = ko.SOURCES.get(source, source)
            guidelines = objects(entry, "guidelines")
            if not guidelines:
                review.pending.add(f"{label} · 권고 데이터 없음")
            for guideline in guidelines:
                annotations = objects(guideline, "annotations")
                if not annotations:
                    review.pending.add(f"{label} · 해당 지침의 권고 데이터 없음")
                for annotation in annotations:
                    classify_annotation(review, annotation, label, records)
    return reviews


def browse_review_drug(report, index, key):
    summary, products = product_summary(index.products.get(key))
    label = drug_label(key, index.names[key], products)
    print("\n" + label)
    show_drug(report, index, key, summary)
    while True:
        mode = menu.choose("상세 보기", DETAIL_OPTIONS, "약물 목록")
        if mode is None:
            return
        show_drug_detail(report, index, key, label, mode)


def browse_reviews(report, index):
    reviews = review_drugs(report)
    keys = sorted(key for key, row in reviews.items() if row.actions)
    pending = sorted(key for key, row in reviews.items() if row.pending and not row.actions)
    names = {key: drug_label(key, index.names[key], product_summary(index.products.get(key))[1])
             for key in keys + pending}
    labels = []
    for key in keys:
        lines = [names[key], *reviews[key].actions]
        if reviews[key].pending:
            lines.append("추가 확인 필요 · " + " / ".join(sorted(reviews[key].pending)))
        labels.append("\n     ".join(lines))
    footer = f"추가 확인 필요만 있는 약물 {len(pending)}개 보기" if pending else None
    title = (f"주의·조정 권고가 있는 약물 {len(keys)}개 · 추가 확인만 필요한 약물 {len(pending)}개"
             "\n원문에 명시된 적용 조건을 확인하세요")
    while True:
        selected = menu.choose(title, labels, "결과 보기", page_size=5, footer=footer)
        if selected is None:
            return
        if selected < len(keys):
            browse_review_drug(report, index, keys[selected])
            continue
        pending_labels = [names[key] + "\n     " + " / ".join(sorted(reviews[key].pending))
                          for key in pending]
        while True:
            choice = menu.choose("추가 확인 필요 · 약물 선택", pending_labels, "주의·조정 권고 목록")
            if choice is None:
                break
            browse_review_drug(report, index, pending[choice])


def browse_gene_drugs(report, index, symbol):
    entries = []
    records = ko.recommendation_records()
    for key, sources in report.drugs.items():
        review = DrugReview()
        linked = False
        for source, drug in sources.items():
            for guideline in objects(drug, "guidelines"):
                for annotation in objects(guideline, "annotations"):
                    if any(call.get("gene") == symbol for gt in objects(annotation, "genotypes")
                           for call in objects(gt, "diplotypes")):
                        linked = True
                        classify_annotation(review, annotation, ko.SOURCES.get(source, source), records)
        if linked:
            label = drug_label(key, index.names[key], product_summary(index.products.get(key))[1])
            entries.append((not bool(review.actions), key, label + (" · 주의·조정" if review.actions else "")))
    entries.sort()
    if not entries:
        print(f"{symbol}에 연결된 개인별 약물 권고가 없습니다.")
        return
    while True:
        choice = menu.choose(f"{symbol} · 관련 약물 권고", [row[2] for row in entries], "유전자 상세")
        if choice is None:
            return
        browse_review_drug(report, index, entries[choice][1])


def interactive(data_dir):
    translations = menu.disease_names()
    while True:
        path = menu.select_input(Path.cwd())
        if path is None:
            return
        try:
            report = read_report(path)
        except (OSError, ValueError) as exc:
            print(f"보고서를 열 수 없습니다: {exc}")
            continue
        index = index_report(report, data_dir, korean=True)
        while True:
            mode = menu.choose("결과 보기", ["내 유전자 결과에서 주의·조정 권고가 있는 약물",
                                         "질환별로 약물 찾아보기", "변이가 관찰된 유전자만 보기"], "파일 선택")
            if mode is None:
                break
            if mode == 0:
                browse_reviews(report, index)
            elif mode == 2:
                variant_menu.browse_genes(report, lambda gene: browse_gene_drugs(report, index, gene),
                                          lambda: browse_reviews(report, index))
            elif index.groups:
                while (identifier := menu.select_disease(index.groups, translations)) is not None:
                    browse_group(report, index, identifier, translations)
            else:
                print("이 보고서에 연결된 질환이 없습니다.")


def main() -> None:
    parser = argparse.ArgumentParser(description="PharmCAT 개인별 질환·약물 보고서")
    parser.add_argument("--report", type=Path, help="PharmCAT *.report.json")
    parser.add_argument("--data-dir", default=Path("data"), type=Path, help="B·C 매핑 CSV 폴더")
    parser.add_argument("--disease", help="RxClass 질환 ID 또는 질환명으로 결과를 선택")
    args = parser.parse_args()
    if args.disease and not args.report:
        parser.error("--disease 사용 시 --report가 필요합니다.")
    try:
        if args.report is None:
            interactive(args.data_dir)
            return
        result = render_report(read_report(args.report), args.data_dir, args.disease)
    except (EOFError, KeyboardInterrupt):
        print("\n종료합니다.", file=sys.stderr)
        return
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"보고서 생성 실패: {exc}\n")
    print(result)


if __name__ == "__main__":
    use_utf8_for_pipes()
    main()
