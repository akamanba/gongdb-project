import argparse
import csv
import hashlib
import json
import os
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing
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
    entries = [(drug.get("drug_key"), drug.get("pharmcat_name")) for drug in drugs]
    keys = [key for key, _ in entries]
    if (not keys or len(set(keys)) != len(keys)
            or any(not key or not name for key, name in entries)):
        raise ValueError("Empty catalog or invalid drug keys")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "drug_diseases.csv"
    checkpoint = target.with_suffix(".resume.sqlite3")
    signature = hashlib.sha256(Path(__file__).read_bytes())
    signature.update(json.dumps(entries, ensure_ascii=False).encode("utf-8"))
    run_id = signature.hexdigest()
    counts = Counter()
    results = []
    with closing(sqlite3.connect(checkpoint)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS completed "
                   "(run_id TEXT, drug_key TEXT, payload TEXT NOT NULL, PRIMARY KEY(run_id, drug_key))")
        for key, name in entries:
            saved = db.execute("SELECT payload FROM completed WHERE run_id=? AND drug_key=?",
                               (run_id, key)).fetchone()
            if saved is not None:
                rows = json.loads(saved[0])
            else:
                rows = map_drug(key, name)
                if rows[0][-1] == "error":
                    print(f"RxClass 수집 중단 ({len(results)}/{len(entries)}개 완료). "
                          f"같은 명령을 실행하면 {key}부터 다시 조회합니다.", file=sys.stderr)
                    if target.exists():
                        updated = datetime.fromtimestamp(target.stat().st_mtime, timezone.utc)
                        print(f"기존 CSV 보존 · 마지막 저장 {updated.isoformat()}", file=sys.stderr)
                    else:
                        print("전체 수집이 완료되면 CSV를 저장합니다.", file=sys.stderr)
                    return 1
                with db:
                    db.execute("INSERT OR REPLACE INTO completed VALUES (?, ?, ?)",
                               (run_id, key, json.dumps(rows, ensure_ascii=False)))
            counts[rows[0][-1]] += 1
            results.append(rows)

        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=directory,
                                delete=False) as stream:
            temp = Path(stream.name)
        try:
            with temp.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(HEADER)
                for rows in results:
                    writer.writerows(rows)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        with db:
            db.execute("DELETE FROM completed WHERE run_id=?", (run_id,))

    try:
        checkpoint.unlink(missing_ok=True)
    except OSError as exc:
        print(f"CSV는 저장했지만 이어받기 파일을 지우지 못했습니다: {exc}", file=sys.stderr)
    print("RxClass MEDRT", datetime.now(timezone.utc).date(), dict(counts))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RxClass 관련 질환 매핑")
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        status = build(args.catalog, args.out_dir)
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"RxClass 수집 실패: {exc}", file=sys.stderr)
        status = 1
    except KeyboardInterrupt:
        print("RxClass 수집을 중단했습니다. 같은 명령으로 이어서 실행할 수 있습니다.", file=sys.stderr)
        status = 130
    sys.exit(status)
