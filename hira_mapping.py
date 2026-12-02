import argparse
import csv
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode
from urllib.request import urlopen
from xml.etree import ElementTree as ET

BASE = "https://apis.data.go.kr/"
GN = "B551182/msupCmpnMeftInfoService/getMajorCmpnNmCdList"
PRICE = "B551182/dgamtCrtrInfoService1.2/getDgamtList"
MF = "1471000/DrugPrdtPrmsnInfoService08/"
HEADER = ("drug_key", "product_code", "ingredient_ko", "product_name_ko", "status")


def read_page(path, params):
    url = BASE + path + "?" + urlencode(params)
    for attempt in range(3):
        try:
            with urlopen(url, timeout=30) as response:
                return ET.fromstring(response.read())
        except (HTTPError, URLError, TimeoutError) as exc:
            retry = not isinstance(exc, HTTPError) or exc.code == 429 or exc.code >= 500
            if not retry or attempt == 2:
                raise ValueError("OpenAPI 통신 실패: " + path) from None
            time.sleep(2 ** attempt)


def pages(path, key, **query):
    seen = 0
    page = 1
    total = None
    while True:
        key_field = "ServiceKey" if path.startswith("B551182") else "serviceKey"
        root = read_page(path, {key_field: unquote(key), "pageNo": page,
                                "numOfRows": 100, **query})
        if root.findtext("./header/resultCode") not in {"00", "0", "0000"}:
            raise ValueError("OpenAPI 응답 오류: " + path)
        count = int(root.findtext("./body/totalCount", "-1"))
        rows = root.findall("./body/items/item")
        if (count < 0 or (total is not None and count != total)
                or int(root.findtext("./body/pageNo", str(page))) != page
                or seen + len(rows) > count or (not rows and seen < count)):
            raise ValueError("불완전한 페이지: " + path)
        total = count
        for row in rows:
            yield {field.tag: (field.text or "").strip() for field in row}
        seen += len(rows)
        if seen == count:
            return
        page += 1


def composition(name):
    return tuple(sorted(" ".join(part.split()).casefold()
                        for part in re.split(r"\s*[/+|]\s*", name)))


def verified_name(code, wanted, key):
    permits = list(pages(MF + "getDrugPrdtPrmsnInq08", key, edi_code=code))
    seqs = {r.get("ITEM_SEQ") or r.get("PRDLST_STDR_CODE") for r in permits}
    if len(seqs) != 1 or not all(seqs):
        return ""
    seq = seqs.pop()
    details = list(pages(MF + "getDrugPrdtPrmsnDtlInq08", key, item_seq=seq))
    active = list(pages(MF + "getDrugPrdtMcpnDtlInq08", key, Item_seq=seq))
    if not active or len(details) != 1 or details[0].get("ITEM_SEQ") != seq:
        return ""
    detail = details[0]
    english = detail.get("ITEM_INGR_NAME", "")
    korean = re.sub(r"\[[^\]]+\]", "", detail.get("MAIN_ITEM_INGR", "")).strip()
    if composition(english) == wanted and re.search("[가-힣]", korean):
        return korean
    return ""


def map_catalog(catalog, hira, mfds):
    index = defaultdict(set)
    for row in pages(PRICE, hira):
        index[row["gnlNmCd"]].add((row["mdsCd"], row["itmNm"]))
    for drug in catalog:
        key = drug["drug_key"]
        wanted = composition(drug["pharmcat_name"])
        candidates = set()
        for row in pages(GN, hira, gnlNm=wanted[0]):
            if composition(row["gnlNm"]) == wanted:
                candidates.update(index.get(row["gnlNmCd"], ()))
        confirmed = {}
        for code, name in sorted(candidates):
            korean = verified_name(code, wanted, mfds)
            if korean and code and name:
                confirmed[code] = (key, code, korean, name, "matched")
        if confirmed:
            yield from confirmed.values()
        else:
            yield key, "", "", "", "ambiguous" if candidates else "no_match"


def build(catalog, directory):
    with catalog.open(encoding="utf-8-sig", newline="") as stream:
        drugs = list(csv.DictReader(stream))
    keys = [r["drug_key"] for r in drugs]
    if not keys or not all(keys) or len(keys) != len(set(keys)):
        raise ValueError("약물 목록이 비어 있거나 키가 중복되었습니다.")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "drug_products_kr.csv"
    try:
        rows = list(map_catalog(drugs, os.environ["HIRA_SERVICE_KEY"],
                                os.environ["MFDS_SERVICE_KEY"]))
        failed = False
    except (KeyError, ValueError, OSError, ET.ParseError):
        print("심평원·식약처 조회 실패: 인증 설정과 응답 형식을 확인해 주세요.", file=sys.stderr)
        if target.exists():
            print("기존 CSV 최종 저장 시각:", time.ctime(target.stat().st_mtime), file=sys.stderr)
            return 1
        rows = [(key, "", "", "", "error") for key in keys]
        failed = True
    with NamedTemporaryFile(dir=directory, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(HEADER)
            writer.writerows(rows)
        os.replace(path, target)
    finally:
        path.unlink(missing_ok=True)
    print(dict(Counter(dict((row[0], row[-1]) for row in rows).values())))
    return int(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    sys.exit(build(args.catalog, args.out_dir))
