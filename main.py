import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html import unescape
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


TRIAL_API = "https://clinicaltrials.gov/api/v2/studies"
TRIAL_SITE = "https://clinicaltrials.gov/study/"
PAPER_API = "https://www.ebi.ac.uk/europepmc/webservices/rest"
PUBMED_API = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
PAGE_SIZE = 100
TRIAL_LIMIT = 8
FULL_TEXT_LIMIT = 3
REQUEST_TIMEOUT = 8
DISEASE_ALIASES = {
    "당뇨병": "diabetes", "제2형 당뇨병": "type 2 diabetes",
    "t2dm": "type 2 diabetes", "t1dm": "type 1 diabetes",
    "high blood pressure": "hypertension",
}

AGE_GROUP = re.compile(
    r"(?<![\d.])(?:"
    r"(?:aged?\s+|(?:participants|patients)\s+)(?P<age_min>\d{1,3})"
    r"\s*(?:to\s*<?|[-–−])\s*(?P<age_max>\d{1,3})\b(?:\s*(?:years?|y)\b)?"
    r"|(?P<range_min>\d{1,3})\s*(?P<separator>to\s*<?|[-–−])\s*"
    r"(?P<range_max>\d{1,3})\s*(?:years?|y)\b"
    r"|(?P<exclusive_min>\d{1,3})\s*to\s*<\s*(?P<exclusive_max>\d{1,3})(?![\d.])"
    r"|(?P<operator>≥|<=|≤|>=|<|>)\s*(?P<cutoff>\d{1,3})(?![\d.])(?:\s*(?:years?|y)\b)?"
    r"|(?P<word_cutoff>\d{1,3})\s*(?:years?(?:\s+old|\s+of\s+age)?|y)\s+"
    r"(?P<direction>or (?:older|younger)|and (?:older|over|above|younger|under|below))"
    r"|(?P<prefix>younger than|older than|at least|under)\s+(?P<prefix_cutoff>\d{1,3})"
    r"(?:\s*(?:years?|y)\b)?)",
    re.IGNORECASE,
)
AGE_CONTEXT = re.compile(r"\b(?:ag(?:e|ed|es|ing)|years? old|years of age|younger|older)\b", re.I)
EFFECT = re.compile(
    r"\b(?P<kind>hazard ratio|risk ratio|odds ratio|mean difference|risk difference|HR|RR|OR)"
    r"\s*(?:was|of|=|:)?\s*(?P<estimate>[−-]?\d+(?:\.\d+)?)\s*[,;]?\s*"
    r"(?:[\[(]\s*|(?=\d+(?:\.\d+)?\s*%\s*(?:CI|confidence interval)))"
    r"(?:(?P<level>\d+(?:\.\d+)?)\s*%\s*(?:CI|confidence interval)\s*[:,]?\s*)?"
    r"(?P<low>[−-]?\d+(?:\.\d+)?)\s*(?:[-–−,]|to)\s*(?P<high>[−-]?\d+(?:\.\d+)?)(?!\d|\.\d)",
    re.I,
)
PARTICIPANTS = re.compile(r"^\s*\(\s*n\s*=\s*([\d,]+)\s*\)", re.I)
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!(?i:\bvs\.))\s+(?=[A-Z])|\n+")
SAFETY_ENDPOINT = re.compile(r"\b(?:serious adverse events?|(?:discontinu\w*|withdraw\w*)\s+(?:due to|because of)\s+(?:an?\s+)?adverse events?)\b", re.I)
ADVERSE_WITHDRAWAL = re.compile(r"\b(?:adverse events?|side effects?|toxicity)\b", re.I)


@dataclass(frozen=True)
class AgeGroup:
    label: str
    minimum: int | None
    maximum: int | None
    participants: int | None

    def includes(self, age):
        return ((self.minimum is None or age >= self.minimum)
                and (self.maximum is None or age <= self.maximum))


@dataclass(frozen=True)
class SubgroupFinding:
    location: str
    sentence: str
    group: AgeGroup
    endpoint: str | None
    comparator: str | None
    effect: re.Match | None
    events: tuple

    @property
    def has_comparison(self):
        return self.comparator is not None and (self.effect is not None or len(self.events) == 2)

    @property
    def is_safety(self):
        return bool(self.endpoint and SAFETY_ENDPOINT.search(self.endpoint))


@dataclass
class TrialReport:
    study: dict
    age_status: str
    outside: bool
    papers: list = field(default_factory=list)
    findings: list = field(default_factory=list)
    incomplete: bool = False

    @property
    def rank(self):
        if self.outside:
            return 3
        if any(finding.has_comparison for _, finding in self.findings):
            return 0
        results = self.study.get("resultsSection", {})
        if registered_outcomes(results) or serious_events(results) or adverse_withdrawals(results):
            return 1
        return 2


def get_json(url, params):
    search_url = f"{url}?{urlencode(params)}"
    with urlopen(Request(search_url, headers={"Accept": "application/json"}), timeout=REQUEST_TIMEOUT) as response:
        return json.load(response)


def disease_words(name):
    name = name.casefold()
    name = DISEASE_ALIASES.get(name, name)
    name = re.sub(r"\btype[ -]*ii\b", "type 2", name)
    name = re.sub(r"\btype[ -]*i\b", "type 1", name)
    return frozenset(word for word in re.findall(r"[^\W_]+", name) if word != "mellitus")


def trial_matches_disease(study, disease):
    target = disease_words(disease)
    if not target:
        return False
    protocol = study.get("protocolSection", {})
    conditions = protocol.get("conditionsModule", {}).get("conditions", [])
    qualifiers = {"mild", "moderate", "severe", "persistent", "uncontrolled", "refractory"}

    def matches_condition(label):
        words = disease_words(label)
        if words == target or (target <= words and words - target <= qualifiers):
            return True
        return (target == {"diabetes"} and target <= words
                and words - target <= {"type", "1", "2", "gestational"})

    # Eligibility text and broad registry search hits do not establish the treated condition.
    matched_conditions = [label for label in conditions if matches_condition(label)]
    if matched_conditions and len(matched_conditions) == len(conditions):
        return True

    primary_outcomes = protocol.get("outcomesModule", {}).get("primaryOutcomes", [])
    outcome_labels = [outcome.get("measure", "") for outcome in primary_outcomes]
    # Match a named outcome, such as 'Incidence of type 2 diabetes', even in a prevention trial.
    if any(matches_condition(re.split(r"\s+(?:of|for)\s+", label, flags=re.I)[-1])
           for label in outcome_labels):
        return True
    if matched_conditions and "diabetes" in target:
        return any(re.search(r"\b(?:HbA1c|A1c|blood glucose|fasting plasma glucose|glycemic control)\b",
                             label, re.I) for label in outcome_labels)
    return False


def trial_pages(disease, drug=None):
    params = {
        "query.cond": DISEASE_ALIASES.get(disease.casefold(), disease),
        "filter.advanced": "AREA[StudyType]INTERVENTIONAL",
        "pageSize": PAGE_SIZE,
    }
    if drug:
        params["query.intr"] = drug
        params["pageSize"] = 25
    else:
        params["fields"] = "Condition,PrimaryOutcomeMeasure,InterventionType,InterventionName"
    while True:
        result = get_json(TRIAL_API, params)
        token = result.get("nextPageToken")
        yield [study for study in result.get("studies", []) if trial_matches_disease(study, disease)], bool(token)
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
            print(f"검토한 등록 기록에서 {disease} 관련 약물 시험을 확인하지 못했습니다.")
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


def find_pubmed_papers(trial_id, registered_pmids):
    trial_term = f"({trial_id}[si] OR {trial_id}[tiab])"
    if registered_pmids:
        linked = " OR ".join(f"{pmid}[pmid]" for pmid in sorted(registered_pmids))
        trial_term = f"({trial_term} OR {linked})"
    result = get_json(
        f"{PUBMED_API}/esearch.fcgi",
        {"db": "pubmed", "term": trial_term, "retmode": "json", "retmax": 12},
    )
    ids = list(dict.fromkeys([*sorted(registered_pmids), *result["esearchresult"]["idlist"]]))[:12]
    if not ids:
        return []
    query = urlencode({"db": "pubmed", "id": ",".join(ids), "retmode": "xml"})
    with urlopen(f"{PUBMED_API}/efetch.fcgi?{query}", timeout=REQUEST_TIMEOUT) as response:
        root = ET.parse(response).getroot()
    papers = []
    for record in root.findall("PubmedArticle"):
        citation = record.find("MedlineCitation")
        if citation is None:
            continue
        pmid = citation.findtext("PMID")
        title = citation.find("Article/ArticleTitle")
        abstract = citation.findall("Article/Abstract/AbstractText")
        papers.append({
            "pmid": pmid,
            "title": "".join(title.itertext()) if title is not None else "(제목 없음)",
            "abstractText": " ".join("".join(section.itertext()) for section in abstract),
        })
    return papers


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
    for index, query in enumerate(queries, 1):
        print(f"논문 검색 중 ({index}/{len(queries)}) · Ctrl+C로 검색 취소", flush=True)
        try:
            data = get_json(
                f"{PAPER_API}/search",
                {"query": query, "resultType": "core", "format": "json", "pageSize": 12},
            )
        except (URLError, TimeoutError, ValueError) as exc:
            if not papers:
                print(f"Europe PMC 요청 실패 ({exc}). PubMed에서 초록을 검색합니다.", flush=True)
                return find_pubmed_papers(trial_id, pmids)
            print(f"추가 논문 검색에 실패했습니다. 이미 받은 응답을 검토합니다. {exc}")
            break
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
        elif match["exclusive_min"]:
            minimum = int(match["exclusive_min"])
            maximum = int(match["exclusive_max"]) - 1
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


def subgroup_arm_events(sentence, arm):
    events = re.search(
        rf"\b([\d,]+)\s+(?:of|out of)\s+([\d,]+)\s*(?:\([^)]*%\))?\s*"
        rf"(?:patients|participants)\s+(?:randomly\s+)?assigned\s+to\s+"
        rf"(?:the\s+)?{re.escape(arm)}(?!\w)", sentence, re.I,
    )
    if events:
        affected, total = (int(value.replace(",", "")) for value in events.groups())
        if 0 <= affected <= total and total > 0:
            return arm, affected, total


def find_evidence(passages, age, drug, comparator_names=()):
    evidence = {}
    comparators = "|".join(re.escape(name) for name in ("placebo", *comparator_names))
    drug_name = re.escape(drug)
    comparison = re.compile(
        rf"(?<!\w){drug_name}\s+(?:group\s+)?"
        rf"(?:vs\.?|versus|compared\s+(?:with|to)|relative\s+to|against)\s+"
        rf"(?:the\s+)?(?:matching\s+)?(?P<comparator>{comparators})(?!\w)", re.I,
    )
    assigned_comparison = re.compile(
        rf"\b(?:randomly\s+)?assigned\s+to\s+{drug_name}(?!\w)"
        rf"\s+and\s+[\d,]+\s+(?:of|out of)\s+[\d,]+\s*(?:\([^)]*%\))?\s*"
        rf"(?:(?:patients|participants)\s+)?(?:(?:randomly\s+)?assigned\s+to|in)\s+"
        rf"(?:the\s+)?(?P<comparator>{comparators})(?!\w)", re.I,
    )
    for location, passage in passages:
        for sentence in SENTENCE_END.split(passage):
            groups = list(age_groups(sentence))
            if not groups:
                continue
            effects = list(EFFECT.finditer(sentence))
            explicit_comparison = comparison.search(sentence) or assigned_comparison.search(sentence)
            endpoint_match = re.search(
                r"(?:^|,\s+)(?:the\s+)?([^,;()]{3,110}?)\s+(?:occurred|was observed)\s+in\b",
                sentence, re.I,
            )
            endpoint = endpoint_match[1].strip() if endpoint_match else None
            comparator = effect = None
            events = ()
            if len(groups) == 1 and explicit_comparison:
                comparator = explicit_comparison["comparator"]
                if len(effects) == 1:
                    effect = effects[0]
                if endpoint:
                    events = tuple(filter(None, (subgroup_arm_events(sentence, arm)
                                                 for arm in (drug, comparator))))
            for group in groups:
                if not group.includes(age):
                    continue
                finding = SubgroupFinding(location, sentence, group, endpoint, comparator, effect, events)
                if not finding.has_comparison and group.participants is None and not effects:
                    continue
                key = (sentence, group.minimum, group.maximum)
                evidence.setdefault(key, finding)
    return list(evidence.values())


def paper_passages(paper, use_full_text):
    abstract = unescape(re.sub(r"</?[A-Za-z][^>]*>", " ", paper.get("abstractText") or ""))
    if abstract:
        yield "초록", " ".join(abstract.split())
    if not use_full_text or not paper.get("pmcid") or paper.get("isOpenAccess") != "Y":
        return
    full_text_url = f"{PAPER_API}/{quote(paper['pmcid'], safe='')}/fullTextXML"
    print(f"공개 본문 요청 중 ({paper['pmcid']}) · Ctrl+C로 검색 취소", flush=True)
    with urlopen(full_text_url, timeout=REQUEST_TIMEOUT) as response:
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


def reported_number(value):
    return value is not None and re.fullmatch(r"[+−-]?[\d,]+(?:\.\d+)?(?:[Ee][+-]?\d+)?",
                                               str(value).strip()) is not None


def registered_outcomes(results):
    outcomes = results.get("outcomeMeasuresModule", {}).get("outcomeMeasures", [])
    return [outcome for outcome in outcomes if any(
        reported_number(entry.get("value"))
        for group_class in outcome.get("classes", [])
        for category in group_class.get("categories", [])
        for entry in category.get("measurements", [])
    ) or any(reported_number(analysis.get("paramValue")) for analysis in outcome.get("analyses", []))]


def serious_events(results):
    return [group for group in results.get("adverseEventsModule", {}).get("eventGroups", [])
            if group.get("seriousNumAffected") is not None
            and group.get("seriousNumAtRisk") is not None]


def adverse_withdrawals(results):
    flow = results.get("participantFlowModule", {})
    names = {group["id"]: group.get("title") or group["id"] for group in flow.get("groups", [])}
    for_period = []
    for period in flow.get("periods", []):
        started = {
            item.get("groupId"): item["numSubjects"]
            for milestone in period.get("milestones", []) if milestone.get("type", "").casefold() == "started"
            for item in milestone.get("achievements", []) if reported_number(item.get("numSubjects"))
        }
        for reason in period.get("dropWithdraws", []):
            label = reason.get("type", "")
            if not ADVERSE_WITHDRAWAL.search(label):
                continue
            for entry in reason.get("reasons", []):
                group_id, count = entry.get("groupId"), entry.get("numSubjects")
                if reported_number(count):
                    for_period.append((period.get("title"), label, names.get(group_id, group_id),
                                       count, started.get(group_id)))
    return for_period


def print_registered_outcomes(results):
    outcomes = sorted(registered_outcomes(results), key=lambda outcome: outcome.get("type") != "PRIMARY")
    for outcome in outcomes[:3]:
        print(f"  평가지표: {outcome.get('title', '미기재')}")
        details = ", ".join(value for key in ("timeFrame", "paramType", "unitOfMeasure")
                            if (value := outcome.get(key)))
        if details:
            print(f"    측정 시점·통계·단위: {details}")
        names = {group["id"]: group.get("title") or group["id"] for group in outcome.get("groups", [])}
        if names:
            print("    보고된 비교군: " + " / ".join(names.values()))
        for denominator in outcome.get("denoms", []):
            units = denominator.get("units") or "등록 단위"
            counts = [f"{names.get(item['groupId'], item['groupId'])} {item['value']}"
                      for item in denominator.get("counts", []) if reported_number(item.get("value"))]
            if counts:
                print(f"    분석 분모 ({units}): " + " / ".join(counts))
        rows = []
        for group_class in outcome.get("classes", []):
            for category in group_class.get("categories", []):
                for entry in category.get("measurements", []):
                    if not reported_number(entry.get("value")):
                        continue
                    group_id = entry.get("groupId", "")
                    labels = [group_class.get("title"), category.get("title"), names.get(group_id, group_id)]
                    rows.append((" / ".join(dict.fromkeys(filter(None, labels))), entry["value"]))
        for label, value in rows[:6]:
            print(f"    {label or '보고값'}: {value}")
        if len(rows) > 6:
            print(f"    외 {len(rows) - 6}개 값은 등록 결과에서 확인할 수 있습니다.")
        for analysis in [row for row in outcome.get("analyses", [])
                         if reported_number(row.get("paramValue"))][:3]:
            groups = " / ".join(names.get(group_id, group_id) for group_id in analysis.get("groupIds", []))
            estimate = f"{analysis.get('paramType') or '효과 추정치'} {analysis['paramValue']}"
            low, high = analysis.get("ciLowerLimit"), analysis.get("ciUpperLimit")
            if reported_number(low) and reported_number(high):
                level = analysis.get("ciPctValue")
                ci = f"{level}% 신뢰구간" if reported_number(level) else "신뢰구간 (수준 미기재)"
                estimate += f" ({ci} {low}~{high})"
            print(f"    군 간 분석: {estimate}" + (f" · {groups}" if groups else ""))


def print_subgroup_result(drug, finding):
    group, effect = finding.group, finding.effect
    print(f"  논문의 연령군: {group.label.strip()}")
    if group.participants is not None:
        print(f"  연령군 전체 인원: {group.participants:,}명")
    print(f"  평가지표: {finding.endpoint or '원문 근거 참조'}")
    if finding.has_comparison:
        print(f"  비교: {drug} 대 {finding.comparator}")
        for arm, affected, total in finding.events:
            print(f"  사건 발생 인원: {arm} {affected:,}/{total:,}명")
        if effect is not None:
            interval = f"{effect['level']}% 신뢰구간" if effect['level'] else "보고된 구간 · 신뢰수준 미기재"
            print(f"  효과 추정치: {effect['kind']} {effect['estimate']} "
                  f"({interval} {effect['low']}~{effect['high']})")
    elif group.participants is not None:
        print("  연령군 인원을 확인했습니다. 치료군 간 비교 수치는 자동 확인되지 않았습니다.")
    else:
        print("  치료군 간 비교 수치는 자동 확인되지 않았습니다.")
    print(f"  근거 위치: {finding.location}")
    print(f"  원문 근거: {finding.sentence}")


def collect_trial_report(study, drug, age):
    protocol = study["protocolSection"]
    trial_id = protocol["identificationModule"]["nctId"]
    eligibility = protocol.get("eligibilityModule", {})
    minimum = age_in_years(eligibility.get("minimumAge"))
    maximum = age_in_years(eligibility.get("maximumAge"))
    outside = (minimum is not None and age < minimum) or (maximum is not None and age > maximum)
    if outside:
        return TrialReport(study, "등록 연령 범위 밖", outside=True)
    limits = [eligibility.get(key) for key in ("minimumAge", "maximumAge")]
    if any(limit and age_in_years(limit) is None for limit in limits) or (minimum is maximum is None):
        status = "등록 연령 범위를 자동 확인하지 못함"
    else:
        status = "확인된 등록 연령 기준에 해당"
    report = TrialReport(study, status, outside=False)
    refs = protocol.get("referencesModule", {}).get("references", [])
    try:
        report.papers = find_papers(trial_id, refs)
    except (URLError, TimeoutError, ValueError, ET.ParseError) as exc:
        print(f"{trial_id} 논문 검색 일부 실패. {exc}")
        report.incomplete = True
        return report

    alternatives = sorted({name for name in drug_names(study).values()
                           if name.casefold() != drug.casefold()})
    full_text_count = 0
    for paper in report.papers:
        use_full_text = (
            full_text_count < FULL_TEXT_LIMIT and paper.get("pmcid") and paper.get("isOpenAccess") == "Y"
        )
        if use_full_text:
            full_text_count += 1
        passages = []
        try:
            passages.extend(paper_passages(paper, use_full_text))
        except (URLError, ET.ParseError, TimeoutError) as exc:
            print(f"공개 본문을 읽지 못했습니다. {paper_links(paper)} ({exc})")
            report.incomplete = True
        for finding in find_evidence(passages, age, drug, alternatives):
            report.findings.append((paper, finding))
    return report


def print_trial_reports(reports, drug, age):
    reports = sorted(reports, key=lambda report: report.rank)
    labels = ("해당 연령군 비교 결과 확인", "등록 결과 확인 · 연령군 비교 미확인",
              "검토한 범위에서 공개 결과 수치 미확인", "입력 나이가 등록 연령 범위 밖")
    print(f"\n{drug} · 만 {age}세 조회 결과")
    for index, report in enumerate(reports, 1):
        info = report.study["protocolSection"]["identificationModule"]
        print(f"  {index}. {info['nctId']} · {labels[report.rank]}")
    for index, report in enumerate(reports, 1):
        study = report.study
        info = study["protocolSection"]["identificationModule"]
        trial_id = info["nctId"]
        title = info.get("briefTitle", trial_id)
        rank = report.rank
        print(f"\n{index}. {title} ({trial_id})")
        print(f"  {labels[rank]} · {report.age_status}" if rank != 3 else f"  {labels[rank]}")
        if report.incomplete:
            print("  일부 논문 조회에 실패해 확인 가능한 자료만 표시합니다.")

        findings = sorted(report.findings, key=lambda row: (not row[1].has_comparison, row[1].is_safety))
        efficacy = [(paper, finding) for paper, finding in findings if not finding.is_safety]
        safety = [(paper, finding) for paper, finding in findings if finding.is_safety and finding.has_comparison]
        for paper, finding in efficacy[:3]:
            print_subgroup_result(drug, finding)
            print(f"  논문: {paper.get('title', '(제목 없음)')} · {paper_links(paper)}")

        if rank in (0, 1):
            results = study.get("resultsSection", {})
            if not any(finding.has_comparison for _, finding in efficacy) and registered_outcomes(results):
                print("  등록 효과 결과 · 시험에서 보고한 분석 대상 기준")
                print_registered_outcomes(results)
            for paper, finding in safety[:2]:
                print("  해당 연령군의 위해 결과")
                print_subgroup_result(drug, finding)
                print(f"  논문: {paper.get('title', '(제목 없음)')} · {paper_links(paper)}")
            events, withdrawals = serious_events(results), adverse_withdrawals(results)
            if events or withdrawals:
                print("  등록 위해 결과 · 시험에서 보고한 안전성 분석 대상 기준")
                time_frame = results.get("adverseEventsModule", {}).get("timeFrame")
                if time_frame and events:
                    print(f"    이상반응 관찰 기간: {time_frame}")
                for group in events:
                    print(f"    중대한 이상반응: {group.get('title') or group.get('id')} "
                          f"{group['seriousNumAffected']:,}/{group['seriousNumAtRisk']:,}명")
                for period, reason, name, count, started in withdrawals:
                    denominator = f"/{started}" if started is not None else ""
                    print(f"    이상반응에 따른 중단: {name} {count}{denominator}명"
                          f" · {period or '등록 기간'} · {reason}")
            elif not safety:
                print("  위해 결과: 검토한 자료에서 자동 확인되지 않았습니다.")
        if not findings and not report.outside:
            for paper in report.papers[:2]:
                print(f"  관련 논문: {paper.get('title', '(제목 없음)')} · {paper_links(paper)}")
        if study.get("resultsSection"):
            print(f"  등록 결과: {TRIAL_SITE}{trial_id}?tab=results")
        print(f"  시험 등록 기록: {TRIAL_SITE}{trial_id}")
    return reports


def print_trial_details(report):
    protocol = report.study["protocolSection"]
    trial_id = protocol["identificationModule"]["nctId"]
    design = protocol.get("designModule", {})
    eligibility = protocol.get("eligibilityModule", {})
    enrollment = design.get("enrollmentInfo", {})
    print(f"\n시험 상세 ({trial_id})")
    conditions = protocol.get("conditionsModule", {}).get("conditions", [])
    print("대상 질환: " + (", ".join(conditions) or "미기재"))
    print(f"등록 연령: {eligibility.get('minimumAge') or '미기재'} ~ "
          f"{eligibility.get('maximumAge') or '미기재'}")
    status = protocol.get("statusModule", {}).get("overallStatus")
    print(f"시험 상태: {status or '미기재'}")
    print("시험 단계: " + (", ".join(design.get("phases", [])) or "미기재"))
    if enrollment.get("count") is not None:
        label = {"ACTUAL": "실제 등록 인원", "ESTIMATED": "예상 등록 인원"}.get(
            enrollment.get("type"), "등록 인원"
        )
        print(f"{label}: {enrollment['count']:,}명")
    arms = protocol.get("armsInterventionsModule", {}).get("armGroups", [])
    for arm in arms:
        if arm.get("description"):
            print(f"등록된 시험군 설명 · {arm.get('label', '시험군')}: {arm['description']}")
    for outcome in protocol.get("outcomesModule", {}).get("primaryOutcomes", [])[:3]:
        print(f"등록된 1차 평가지표: {outcome.get('measure', '미기재')}")
        if outcome.get("timeFrame"):
            print(f"  측정 시점: {outcome['timeFrame']}")
    if eligibility.get("eligibilityCriteria"):
        print(f"참여 기준\n{eligibility['eligibilityCriteria']}")
    print(f"등록 기록: {TRIAL_SITE}{trial_id}")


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
        print(f"검토한 등록 기록에서 {disease}와 {drug}에 모두 해당하는 시험을 확인하지 못했습니다.")
    if len(selected) > TRIAL_LIMIT or has_more:
        print(f"관련 시험 중 최대 {TRIAL_LIMIT}건의 논문을 검토합니다.")
    return selected[:TRIAL_LIMIT]


def next_action(reports):
    print("\n1. 질환 재입력\n2. 약물 재입력\n3. 연령 재입력\n0. 프로그램 종료")
    if reports:
        print("D. 시험 상세 보기")
    while True:
        action = read_input("번호를 선택해 주세요: ")
        if action in {"0", "1", "2", "3"}:
            return action
        if action.casefold() == "d" and reports:
            index = read_input(f"상세 기록을 볼 시험 번호를 입력해 주세요 (1~{len(reports)}): ")
            if re.fullmatch(r"[0-9]{1,2}", index) and 1 <= int(index) <= len(reports):
                print_trial_details(reports[int(index) - 1])
            else:
                print("조회 결과에 표시된 시험 번호를 입력해 주세요.")
        else:
            print("메뉴에 표시된 값을 입력해 주세요.")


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
                elif action == "2":
                    while True:
                        choice = read_input(
                            f"현재 조건은 만 {age}세입니다. 조건을 다시 입력하시겠습니까? (Y/N, Q 종료): "
                        ).casefold()
                        if choice in {"y", "n"}:
                            break
                        print("Y 또는 N을 입력해 주세요.")
                    if choice == "y":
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
            reports = []
            try:
                for index, study in enumerate(selected, 1):
                    print(f"\n시험 검토 중 ({index}/{len(selected)})", flush=True)
                    reports.append(collect_trial_report(study, drug, age))
            except KeyboardInterrupt:
                print("\n현재 논문 검색을 취소했습니다.")
            if reports:
                reports = print_trial_reports(reports, drug, age)
                if not any(not report.outside and (
                    any(finding.has_comparison and not finding.is_safety for _, finding in report.findings)
                    or registered_outcomes(report.study.get("resultsSection", {}))
                ) for report in reports):
                    print(f"검토한 범위에서 {disease}에 관한 공개 효과 결과 수치를 확인하지 못했습니다.")
            action = next_action(reports)
    except (EOFError, KeyboardInterrupt):
        pass
    print("\n프로그램을 종료했습니다.")


if __name__ == "__main__":
    main()
