"""Browse observed patient alleles using local, public annotations."""
import csv
import json
from pathlib import Path
import re

from pharmcat_reader import objects
import report_ko as ko
import report_menu as menu

DATA = Path(__file__).resolve().parent / "data"
MISSING = "자료 없음"


def observed_positions(gene):
    """Key by genomic site; keep distinct calls if the source lists a site twice."""
    sites = {}
    for field in ("variants", "variantsOfInterest"):
        for row in objects(gene, field):
            ref = row.get("referenceAllele") or ""
            call = row.get("call") or ""
            chrom, pos = row.get("chromosome"), row.get("position")
            if not re.fullmatch("[ACGT]+", ref) or not chrom or not isinstance(pos, int) or pos < 1:
                continue
            tokens = re.split(r"[/|]", call)
            observed = {token for token in tokens if token != ref and re.fullmatch("[ACGT]+", token)}
            if not observed:
                continue
            partial = any(not re.fullmatch("[ACGT]+", token) for token in tokens)
            key = (chrom, pos)
            value = (ref, call, row.get("dbSnpId"), partial, tuple(sorted(observed)))
            if value not in sites.setdefault(key, []):
                sites[key].append(value)
    return sites


def load_reference():
    with (DATA / "gene_notes_ko.csv").open(encoding="utf-8") as f:
        notes = {r["gene"]: r for r in csv.DictReader(f)}
    with (DATA / "variant_reference.json").open(encoding="utf-8") as f:
        return notes, json.load(f)


def personal_alleles(gene):
    names = set()
    for call in objects(gene, "sourceDiplotypes"):
        for field in ("allele1", "allele2"):
            name = (call.get(field) or {}).get("name")
            if name and name.casefold() not in {"unknown", "no result", "n/a"}:
                names.add(name)
    return sorted(names)


def band_label(bands, chrom, pos):
    for start, end, band in bands.get(chrom, []):
        if start <= pos - 1 < end and band[:1] in ("p", "q"):
            arm = "짧은팔(p)" if band[0] == "p" else "긴팔(q)"
            return f"{arm} · {chrom.removeprefix('chr')}{band}"
    return MISSING


def protein_label(locations, pos, ref, alts):
    # Only attach a protein change when the exact genomic substitution is known.
    labels = {protein for _, hgvs, protein in locations.get(str(pos), [])
              if protein and any(hgvs == f"g.{pos}{ref}>{alt}" for alt in alts)}
    return ", ".join(sorted(label.replace("splicing defect", "스플라이싱 이상").replace("splice defect", "스플라이싱 이상")
                            for label in labels)) or MISSING


def detail_lines(sites, gene, symbol, build, reference, note):
    data = reference["genes"].get(symbol, {})
    same_build = bool(re.fullmatch(r"GRCh38(?:\.p\d+)?|hg38", build or "", re.I))
    lines = [f"기준 유전체  {build or '미상'}", "", "관찰된 변이"]
    if not same_build:
        lines.append("GRCh38 좌표를 확인할 수 없어 밴드·단백질 표기를 생략합니다.")
    for (chrom, pos), entries in sorted(sites.items()):
        band = band_label(reference["bands"], chrom, pos) if same_build else MISSING
        lines.append(f"  {chrom} · {pos:,} · {band}")
        for ref, call, rsid, partial, alts in entries:
            locations = data.get("locations", {}) if chrom == "chr" + str(data.get("chromosome")) else {}
            protein = protein_label(locations, pos, ref, alts) if same_build else MISSING
            suffix = " · 일부 판독" if partial else ""
            lines.append(f"    {rsid or 'rsID 미제공'} · 기준 {ref} · 내 검사값 {call}{suffix} · 단백질·기능 변화 {protein}")
    lines.extend(["", "내 대립유전자의 집단 빈도 (대립유전자별)"])
    studies = []
    names = personal_alleles(gene)
    if not names:
        lines.append("  판정된 대립유전자 이름 없음")
    for name in names:
        group = data.get("frequencies", {}).get(name, {})
        rows = group.get("studies", [])
        reported = [row for row in rows if row[0] is not None]
        count = f"빈도 제공 {len(reported)}건 / 조회 {len(rows)}건" if rows else MISSING
        east = group.get("east")
        estimate = f"{east[0]:.2%}" if east else MISSING
        lines.append(f"  {symbol} {name} · 한국인 연구 {count} · 동아시아 가중평균 {estimate}")
        for freq, population, n, subjects, pmid in rows:
            percentage = "빈도 미제공" if freq is None else f"{freq:.2%}"
            subjects = {"healthy": "건강인", "Gastric or duodenal ulcer patients": "위·십이지장궤양 환자"}.get(subjects, subjects)
            studies.append(f"{symbol} {name} · {percentage} · {population} · {subjects or '대상 특성 미상'}"
                           + (f" · {n}명" if n is not None else " · 인원 미상")
                           + (f" · PMID {pmid} https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else " · PMID 미제공"))
    lines.extend(["", f"위치·빈도 출처  UCSC hg38 / CPIC · 조회일 {reference['retrieved']}"])
    if note:
        lines.append("유전자 설명 출처  " + note["source"])
    return lines, studies


def browse_detail(sites, gene, symbol, build, reference, note):
    lines, studies = detail_lines(sites, gene, symbol, build, reference, note)
    page = 0
    while True:
        start = page * 18
        print("\n" + "\n".join(lines[start:start + 18]))
        options = []
        if studies:
            options.append("한국인 연구별 빈도·대상자 수·문헌 보기")
        if start + 18 < len(lines):
            options.append("다음 페이지")
        if page:
            options.append("이전 페이지")
        choice = menu.choose(symbol, options, "유전자 상세")
        if choice is None:
            return
        if options[choice] == "다음 페이지":
            page += 1
        elif options[choice] == "이전 페이지":
            page -= 1
        else:
            menu.show_pages("한국인 연구별 대립유전자 빈도", studies)


def browse_genes(report, show_related, show_reviews):
    found = {}
    for symbol, gene in sorted(report.genes.items()):
        sites = observed_positions(gene)
        if sites:
            found[symbol] = sites
    if not found:
        print("이번 보고서에서 기준과 다른 염기를 확인한 위치가 없습니다.")
        if menu.choose("내 변이", ["주의·조정 약물 보기"], "결과 보기") == 0:
            show_reviews()
        return
    notes, reference = load_reference()
    symbols = list(found)
    labels = []
    for symbol in symbols:
        calls = objects(report.genes[symbol], "sourceDiplotypes")
        phenotypes = dict.fromkeys(ko.phenotype(p) for call in calls for p in call.get("phenotypes") or [])
        summary = notes.get(symbol, {}).get("summary_ko", MISSING)
        labels.append(f"{symbol} · 변이 {len(found[symbol])}곳 · {', '.join(phenotypes) or '표현형 미상'}\n     {summary}")
    while True:
        choice = menu.choose("변이가 관찰된 유전자", labels, "결과 보기", page_size=6)
        if choice is None:
            return
        symbol = symbols[choice]
        gene = report.genes[symbol]
        labels_gt = dict.fromkeys(call["label"] for call in objects(gene, "sourceDiplotypes") if call.get("label"))
        while True:
            action = menu.choose(f"{symbol} · 내 유전형 {', '.join(labels_gt) or '미상'}",
                                 ["내 변이와 대립유전자 빈도 보기", "관련 약물 권고 보기"], "유전자 목록")
            if action is None:
                break
            if action == 0:
                browse_detail(found[symbol], gene, symbol, report.genome_build, reference, notes.get(symbol))
            else:
                show_related(symbol)
