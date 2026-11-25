import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html import unescape
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


TRIAL_API = "https://clinicaltrials.gov/api/v2/studies"
TRIAL_SITE = "https://clinicaltrials.gov/study/"
PAPER_API = "https://www.ebi.ac.uk/europepmc/webservices/rest"
PAGE_SIZE = 100
TRIAL_LIMIT = 8
FULL_TEXT_LIMIT = 3

AGE_GROUP = re.compile(
    r"(?<![\d.])(?:"
    r"(?:aged?\s+|(?:participants|patients)\s+)(?P<age_min>\d{1,3})"
    r"\s*(?:to\s*<?|[-–−])\s*(?P<age_max>\d{1,3})\b(?:\s*(?:years?|y)\b)?"
    r"|(?P<range_min>\d{1,3})\s*(?P<separator>to\s*<?|[-–−])\s*"
    r"(?P<range_max>\d{1,3})\s*(?:years?|y)\b"
    r"|(?P<operator>≥|<=|≤|>=|<|>)\s*(?P<cutoff>\d{1,3})(?![\d.])(?:\s*(?:years?|y)\b)?"
    r"|(?P<word_cutoff>\d{1,3})\s*(?:years?(?:\s+old|\s+of\s+age)?|y)\s+"
    r"(?P<direction>or (?:older|younger)|and (?:older|over|above|younger|under|below))"
    r"|(?P<prefix>younger than|older than|at least|under)\s+(?P<prefix_cutoff>\d{1,3})"
    r"(?:\s*(?:years?|y)\b)?)",
    re.IGNORECASE,
)
AGE_CONTEXT = re.compile(r"\b(?:ag(?:e|ed|es|ing)|years? old|years of age|younger|older)\b", re.I)
EFFECT = re.compile(
    r"\b(?P<kind>hazard ratio|risk ratio|odds ratio|HR|RR|OR)\s*(?:was|of|=|:)?\s*"
    r"(?P<estimate>\d+(?:\.\d+)?)(?:\s*[,;]?\s*[\[(]\s*(?:95\s*%\s*CI\s*[:,]?\s*)?"
    r"|\s*[,;]?\s*95\s*%\s*CI\s*[:,]?\s*)"
    r"(?P<low>\d+(?:\.\d+)?)\s*(?:[-–−,]|to)\s*(?P<high>\d+(?:\.\d+)?)(?![\d.])",
    re.I,
)
PARTICIPANTS = re.compile(r"^\s*\(\s*n\s*=\s*([\d,]+)\s*\)", re.I)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])|\n+")


@dataclass(frozen=True)
class AgeGroup:
    label: str
    minimum: int | None
    maximum: int | None
    participants: int | None

    def includes(self, age):
        return ((self.minimum is None or age >= self.minimum)
                and (self.maximum is None or age <= self.maximum))


def get_json(url, params):
    search_url = f"{url}?{urlencode(params)}"
    with urlopen(Request(search_url, headers={"Accept": "application/json"}), timeout=20) as response:
        return json.load(response)


def trial_pages(disease, drug=None):
    params = {
        "query.cond": disease,
        "filter.advanced": "AREA[StudyType]INTERVENTIONAL",
        "pageSize": PAGE_SIZE,
    }
    if drug:
        params["query.intr"] = drug
        params["pageSize"] = 25
    else:
        params["fields"] = "InterventionType,InterventionName"
    while True:
        result = get_json(TRIAL_API, params)
        token = result.get("nextPageToken")
        yield result.get("studies", []), bool(token)
        if not token:
            return
        params["pageToken"] = token


def drug_names(study):
    protocol = study.get("protocolSection", {})
    interventions = protocol.get("armsInterventionsModule", {}).get("interventions", [])
    return {
        alias.casefold(): treatment["name"]
        for treatment in interventions
        if treatment.get("type") in {"DRUG", "BIOLOGICAL"} and treatment.get("name")
        and not re.search(r"\bplacebo\b", treatment["name"], re.I)
        for alias in [treatment["name"], *treatment.get("otherNames", [])]
    }


def choose_drug(disease):
    candidates = {}
    for studies, has_more in trial_pages(disease):
        for study in studies:
            for name in drug_names(study).values():
                candidates.setdefault(name.casefold(), name)
        drugs = sorted(candidates.values(), key=str.casefold)
        for index, drug in enumerate(drugs, 1):
            print(f"{index:>3}. {drug}")
        if has_more:
            print("Enter M to load more trials.")
        if not drugs and not has_more:
            print("검색한 등록 시험에서 약물 또는 생물학적 제제를 찾지 못했습니다.")
            return None
        while True:
            selection = read_input("Enter drug name or number (B to change disease, Q to quit): ").casefold()
            if selection == "b":
                return None
            if selection == "m" and has_more:
                break
            if selection in candidates:
                return candidates[selection]
            if re.fullmatch(r"[0-9]{1,9}", selection) and 1 <= int(selection) <= len(drugs):
                return drugs[int(selection) - 1]
            print("Choose a drug from the list.")


def age_in_years(value):
    match = re.fullmatch(r"(\d+)\s+years?", value or "", re.I)
    return int(match[1]) if match else None


def paper_links(paper):
    if paper.get("pmid"):
        return f"https://pubmed.ncbi.nlm.nih.gov/{quote(paper['pmid'], safe='')}/"
    if paper.get("pmcid"):
        return f"https://europepmc.org/articles/{quote(paper['pmcid'], safe='')}"
    return f"https://europepmc.org/article/{quote(paper['source'], safe='')}/{quote(paper['id'], safe='')}"


def find_papers(trial_id, references):
    pmids = {
        ref["pmid"] for ref in references if ref.get("type") == "RESULT"
        and re.fullmatch(r"\d+", ref.get("pmid", ""))
    }
    queries = [f'"{trial_id}" AND (age OR aged OR older OR pediatric OR subgroup)']
    if pmids:
        ids = " OR ".join(f"EXT_ID:{pmid}" for pmid in sorted(pmids))
        queries.append(f"({ids}) AND SRC:MED")
    queries.append(f'"{trial_id}"')
    papers = {}
    for query in queries:
        data = get_json(
            f"{PAPER_API}/search",
            {"query": query, "resultType": "core", "format": "json", "pageSize": 12},
        )
        for paper in data.get("resultList", {}).get("result", []):
            papers.setdefault((paper["source"], paper["id"]), paper)
    return list(papers.values())


def age_groups(text):
    if not AGE_CONTEXT.search(text):
        return
    for match in AGE_GROUP.finditer(text):
        minimum = maximum = None
        if match["age_min"] or match["range_min"]:
            minimum = int(match["age_min"] or match["range_min"])
            maximum = int(match["age_max"] or match["range_max"])
            if "<" in (match["separator"] or match[0]):
                maximum -= 1
        elif match["operator"]:
            cutoff = int(match["cutoff"])
            operator = match["operator"]
            if operator in (">", ">=", "≥"):
                minimum = cutoff + (operator == ">")
            else:
                maximum = cutoff - (operator == "<")
        elif match["word_cutoff"]:
            cutoff = int(match["word_cutoff"])
            if match["direction"].casefold().endswith(("older", "over", "above")):
                minimum = cutoff
            else:
                maximum = cutoff
        else:
            cutoff = int(match["prefix_cutoff"])
            prefix = match["prefix"].casefold()
            if prefix in ("older than", "at least"):
                minimum = cutoff + (prefix == "older than")
            else:
                maximum = cutoff - 1
        if minimum is not None and maximum is not None and minimum > maximum:
            continue
        count = PARTICIPANTS.match(text[match.end():])
        yield AgeGroup(match[0], minimum, maximum,
                       int(count[1].replace(",", "")) if count else None)


def find_evidence(passages, age, drug, comparator_names=()):
    evidence = {}
    comparators = "|".join(re.escape(name) for name in ("placebo", *comparator_names))
    comparison = re.compile(
        rf"(?<!\w){re.escape(drug)}\s+(?:group\s+)?"
        rf"(?:vs\.?|versus|compared\s+(?:with|to)|relative\s+to|against)\s+"
        rf"(?:the\s+)?(?:matching\s+)?(?P<comparator>{comparators})(?!\w)", re.I,
    )
    for location, passage in passages:
        for sentence in SENTENCE_END.split(passage):
            groups = list(age_groups(sentence))
            if not groups:
                continue
            effects = list(EFFECT.finditer(sentence))
            explicit_comparison = comparison.search(sentence)
            for group in groups:
                if not group.includes(age):
                    continue
                # Multiple age groups in a sentence can refer to different estimates.
                effect = effects[0] if len(groups) == len(effects) == 1 and explicit_comparison else None
                if effect is None and group.participants is None and not effects:
                    continue
                comparator = explicit_comparison["comparator"] if effect is not None else None
                key = (sentence, group.minimum, group.maximum)
                evidence.setdefault(key, (location, sentence, group, effect, comparator))
    return list(evidence.values())


def paper_passages(paper, use_full_text):
    abstract = unescape(re.sub(r"<[^>]*>", " ", paper.get("abstractText") or ""))
    if abstract:
        yield "초록", " ".join(abstract.split())
    if not use_full_text or not paper.get("pmcid") or paper.get("isOpenAccess") != "Y":
        return
    full_text_url = f"{PAPER_API}/{quote(paper['pmcid'], safe='')}/fullTextXML"
    with urlopen(full_text_url, timeout=20) as response:
        root = ET.parse(response).getroot()
    for section in root.findall(".//body//sec"):
        heading = section.findtext("title", "").strip()
        if section.get("sec-type") != "results" and not re.search(
            r"results|outcomes|efficacy|subgroup|treatment effect", heading, re.I
        ):
            continue
        for paragraph in section.findall("p"):
            text = "".join(paragraph.itertext())
            yield heading or "본문 결과", " ".join(text.split())


def report_trial(study, drug, age):
    protocol = study["protocolSection"]
    info = protocol["identificationModule"]
    trial_id = info["nctId"]
    eligibility = protocol.get("eligibilityModule", {})
    alternatives = {
        name for name in drug_names(study).values() if name.casefold() != drug.casefold()
    }
    print(f"\n{info.get('briefTitle', trial_id)} ({trial_id})")
    print(f"등록 기록: {TRIAL_SITE}{trial_id}")
    print("등록 질환: " + ", ".join(protocol.get("conditionsModule", {}).get("conditions", [])))
    minimum = eligibility.get("minimumAge")
    maximum = eligibility.get("maximumAge")
    print(f"등록 연령: {minimum or '미기재'} ~ {maximum or '미기재'}")
    if eligibility.get("eligibilityCriteria"):
        print("시험 등록 기록의 Eligibility Criteria에서 나이 외 참여 요건을 확인할 수 있습니다.")
    minimum_years, maximum_years = age_in_years(minimum), age_in_years(maximum)
    if ((minimum_years is not None and age < minimum_years)
            or (maximum_years is not None and age > maximum_years)):
        print("입력한 나이는 이 시험의 등록 연령 범위 밖입니다.")
        return

    refs = protocol.get("referencesModule", {}).get("references", [])
    papers = find_papers(trial_id, refs)
    if not papers:
        print("논문 검색에서 연결된 문헌을 찾지 못했습니다.")
        return
    print(f"연결 문헌 {len(papers)}건 검토")
    full_text_count = 0
    found = False
    for paper in papers:
        use_full_text = (
            full_text_count < FULL_TEXT_LIMIT
            and paper.get("pmcid") and paper.get("isOpenAccess") == "Y"
        )
        if use_full_text:
            full_text_count += 1
        passages = []
        try:
            passages.extend(paper_passages(paper, use_full_text))
        except (URLError, ET.ParseError, TimeoutError) as exc:
            print(f"공개 본문을 읽지 못했습니다. {paper_links(paper)} ({exc})")
        matches = find_evidence(passages, age, drug, sorted(alternatives))
        if not matches:
            continue
        found = True
        print(f"\n논문: {paper.get('title', '(제목 없음)')}")
        print(f"출처: {paper_links(paper)}")
        for location, sentence, group, effect, comparator in sorted(
            matches, key=lambda row: row[3] is None
        )[:5]:
            print(f"  연령군: {group.label.strip()} | 근거 위치: {location}")
            if group.participants is not None:
                print(f"  보고된 연령군 인원: {group.participants:,}명")
            if effect is not None:
                print(f"  {drug} 대 {comparator}: {effect['kind']} {effect['estimate']} "
                      f"(95% CI {effect['low']}~{effect['high']})")
            print(f"  평가지표·결과 근거: {sentence}")
        if any(row[3] is not None for row in matches):
            print("해당 연령군의 치료군 간 비교 결과를 확인했습니다.")
        elif any(row[2].participants is not None for row in matches):
            print("연령군 인원은 확인했습니다. 별도 치료군 간 비교 결과는 자동 확인되지 않았습니다.")
        else:
            print("연령군 관련 수치가 있는 문장입니다. 치료군 간 비교 여부는 원문을 확인해 주세요.")
    if not found:
        print("검토한 범위에서 입력 나이의 참여 여부와 연령군별 비교 결과는 자동 확인되지 않았습니다.")
        for paper in papers[:5]:
            print(f"  {paper.get('title', '(제목 없음)')} — {paper_links(paper)}")


def read_input(prompt):
    value = input(prompt).strip()
    if value.casefold() == "q":
        raise EOFError
    return value


def read_age():
    while True:
        value = read_input("Enter age in years (Q to quit): ")
        if re.fullmatch(r"[0-9]{1,9}", value):
            return int(value)
        print("Enter a non-negative whole number in years.")


def search_trials(disease, drug):
    selected = []
    for studies, has_more in trial_pages(disease, drug):
        selected.extend(study for study in studies if drug.casefold() in drug_names(study))
        if len(selected) >= TRIAL_LIMIT or not has_more:
            break
    selected.sort(key=lambda study: not study.get("hasResults"))
    if not selected:
        print("선택한 약물이 중재로 등록된 시험을 찾지 못했습니다.")
    if len(selected) > TRIAL_LIMIT or has_more:
        print(f"관련 시험 중 최대 {TRIAL_LIMIT}건의 논문을 검토합니다.")
    return selected[:TRIAL_LIMIT]


def next_action():
    print("\n1. 질환 재입력\n2. 약물 재입력\n3. 연령 재입력\n0. 프로그램 종료")
    while True:
        action = read_input("번호를 선택해 주세요: ")
        if action in {"0", "1", "2", "3"}:
            return action
        print("0, 1, 2, 3 중 하나를 입력해 주세요.")


def main():
    action = "1"
    try:
        while action != "0":
            try:
                if action == "1":
                    disease = read_input("Enter disease (English, Q to quit): ")
                    if not disease:
                        print("Enter a disease name, for example asthma.")
                        continue
                if action in {"1", "2"}:
                    drug = choose_drug(disease)
                    if not drug:
                        action = "1"
                        continue
                if action in {"1", "3"}:
                    age = read_age()
                if action in {"1", "2"}:
                    selected = search_trials(disease, drug)
            except HTTPError as exc:
                print(f"임상시험 API 요청에 실패했습니다. HTTP {exc.code}")
                action = "1"
                continue
            except (URLError, TimeoutError, ValueError) as exc:
                print(f"임상시험 API에 접속하거나 응답을 읽지 못했습니다. {exc}")
                action = "1"
                continue
            for study in selected:
                try:
                    report_trial(study, drug, age)
                except (URLError, TimeoutError, ValueError) as exc:
                    print(f"논문 검색을 완료하지 못했습니다. {exc}")
            action = next_action()
    except (EOFError, KeyboardInterrupt):
        pass
    print("\n프로그램을 종료했습니다.")


if __name__ == "__main__":
    main()
