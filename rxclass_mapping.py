import argparse
import csv
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

BASE = "https://rxnav.nlm.nih.gov/REST/"
HEADER = "drug_key,rxcui,disease_id,disease_name,relation,status".split(",")

# RxNorm에서 확인한 성분 ID와 복합제의 구성 성분 ID.
REVIEWED_CONCEPTS = {
    "ascorbic acid (vitamin c), plain": ("1151", "IN", set()),
    "dextromethorphan hydrobromide / bupropion hydrochloride": (
        "2611256", "MIN", {"3289", "42347", "102490", "203204"},
    ),
    "moviprep": ("1007544", "MIN", {"1151", "221147", "267366", "36721", "8591", "9863"}),
    "oxymetazoline and tetracaine": ("1809049", "MIN", {"7812", "10391", "106101", "91189"}),
    "relugolix / estradiol / norethindrone acetate": (
        "2556806", "MIN", {"2472778", "4083", "7514", "31983"},
    ),
}


def request(path, **params):
    url = BASE + path + "?" + urlencode(params)
    for attempt in range(3):
        try:
            with urlopen(url, timeout=20) as response:
                data = json.load(response)
            if not isinstance(data, dict) or "error" in data or "errorCode" in data:
                raise ValueError("Invalid RxNav response")
            return data
        except (URLError, TimeoutError) as exc:
            if isinstance(exc, HTTPError) and exc.code != 429 and exc.code < 500:
                raise
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def map_drug(key, name, get=request):
    rxcui = ""
    try:
        reviewed = REVIEWED_CONCEPTS.get(key)
        if reviewed:
            reviewed_code, expected_type, ingredients = reviewed
            props = get(f"rxcui/{reviewed_code}/properties.json").get("properties") or {}
            if props.get("tty") != expected_type:
                raise ValueError("Reviewed RxNorm concept is unavailable or changed type")
            rxcui = reviewed_code
        else:
            group = get("rxcui.json", name=name, search=0)["idGroup"]
            candidates = set()
            allowed_types = {"MIN"} if "/" in name else {"IN", "PIN", "MIN"}
            for code in group.get("rxnormId", []):
                if not code.isdigit():
                    raise ValueError("Invalid RxCUI")
                props = get(f"rxcui/{code}/properties.json")["properties"]
                if props["tty"] in allowed_types:
                    candidates.add(code)
            if len(candidates) != 1:
                return [(key, "", "", "", "", "ambiguous" if candidates else "no_match")]
            rxcui = candidates.pop()
        data = get("rxclass/class/byRxcui.json", rxcui=rxcui, relaSource="MEDRT",
                   relas="may_treat may_prevent")
        if data and "rxclassDrugInfoList" not in data:
            raise ValueError("Unexpected RxClass response")
        rows = {}
        for item in data.get("rxclassDrugInfoList", {}).get("rxclassDrugInfo", []):
            disease = item["rxclassMinConceptItem"]
            relation = item["rela"]
            if (item["relaSource"] == "MEDRT" and disease["classType"] == "DISEASE"
                    and relation in {"may_treat", "may_prevent"}):
                if not disease["classId"].strip() or not disease["className"].strip():
                    raise ValueError("RxClass disease is missing an identifier or name")
                pair = (disease["classId"], relation)
                if reviewed:
                    source_code = item["minConcept"]["rxcui"]
                    if source_code != rxcui:
                        if source_code in ingredients:
                            rows.setdefault(pair, (key, rxcui, disease["classId"], disease["className"],
                                                   "ingredient_" + relation, "matched"))
                        continue
                rows[pair] = (key, rxcui, disease["classId"], disease["className"], relation, "matched")
        return sorted(rows.values()) or [(key, rxcui, "", "", "", "no_relation")]
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
        print(f"{key}: {exc}", file=sys.stderr)
        return [(key, rxcui, "", "", "", "error")]


def build(catalog, directory):
    with catalog.open(encoding="utf-8-sig", newline="") as stream:
        drugs = list(csv.DictReader(stream))
    keys = [drug["drug_key"] for drug in drugs]
    if not keys or len(set(keys)) != len(keys) or not all(keys):
        raise ValueError("Empty catalog or invalid drug keys")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "drug_diseases.csv"
    counts = Counter()
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=directory,
                            delete=False) as stream:
        temp = Path(stream.name)
    try:
        with temp.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(HEADER)
            for drug in drugs:
                rows = map_drug(drug["drug_key"], drug["pharmcat_name"])
                counts[rows[0][-1]] += 1
                writer.writerows(rows)
        print("RxClass MEDRT", datetime.now(timezone.utc).date(), dict(counts))
        if counts["error"] and target.exists():
            print("Retaining prior CSV, last written",
                  datetime.fromtimestamp(target.stat().st_mtime, timezone.utc), file=sys.stderr)
        else:
            os.replace(temp, target)
        return int(bool(counts["error"]))
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RxClass 관련 질환 매핑")
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    sys.exit(build(args.catalog, args.out_dir))
