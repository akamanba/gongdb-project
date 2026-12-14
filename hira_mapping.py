"""C 역할 — PharmCAT 약물에 국내 성분명과 제품을 연결한다.

실행
    python hira_mapping.py --catalog data/drug_catalog.csv --out-dir data

쓰는 공공 OpenAPI (공공데이터포털 활용신청 필요)
    식약처 의약품 제품 허가정보  영문 성분명으로 국내 품목을 찾고, 한글 성분명을 확인한다
    심평원 약가기준정보          보험코드로 심평원 제품코드와 일반명코드를 확인한다
    심평원 의약품성분약효정보    일반명코드로 심평원이 쓰는 영문 일반명을 확인한다

RxNorm 공개 API에서 성분의 다른 이름을 확인한다.

인증키는 아래 환경변수에서 읽는다.
    MFDS_SERVICE_KEY   식약처
    HIRA_SERVICE_KEY   심평원
"""

import csv
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import closing

from rxclass_mapping import request as rxnorm_request

MFDS_LIST = "https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08/getDrugPrdtPrmsnInq08"
MFDS_DETAIL = "https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08/getDrugPrdtPrmsnDtlInq08"
HIRA_PRICE = "https://apis.data.go.kr/B551182/dgamtCrtrInfoService1.2/getDgamtList"
HIRA_INGREDIENT = "https://apis.data.go.kr/B551182/msupCmpnMeftInfoService/getMajorCmpnNmCdList"

HEADER = ["drug_key", "product_code", "ingredient_ko", "product_name_ko", "status", "reason"]
NO_INGREDIENT_MATCH = "현재 자료에서 성분 일치 후보 없음"
NO_INSURANCE_CODE = "허가 품목 후보 있음 · 보험코드 미확인"
INACTIVE_APPROVALS = {"취하", "취소", "행정(취소)", "유효기간만료", "폐업"}
NO_ACTIVE_APPROVAL = "성분 일치 품목의 식약처 허가가 종료됨"
UNKNOWN_APPROVAL = "성분 일치 품목의 식약처 허가 상태 미확인"
API_ERROR = "조회 또는 원자료 처리 실패"
PAGE_SIZE = 100          # 한 번에 받을 품목 수 (이 API 는 최대 500)
TIMEOUT = 30
TRIES = 3
BUSY_TRIES = 6           # 심평원이 바쁘다고 답할 때(코드 99) 다시 묻는 횟수
SALT_NAMES = frozenset({
    "acetate", "besylate", "bisulfate", "bromide", "chloride", "dihydrochloride",
    "fumarate", "hydrobromide", "hydrochloride", "maleate", "mesylate",
    "sulfate", "sulphate", "tartrate",
})


# ─────────────────────────────────────────────────────────────
# 1. 공통 — API 호출
# ─────────────────────────────────────────────────────────────
def call_api(url, params):
    """주소와 조건을 합쳐 호출하고 응답 글자를 돌려준다.

    잠깐 끊긴 경우를 대비해 세 번까지 다시 시도한다.
    """
    address = url + "?" + urllib.parse.urlencode(params)
    for number in range(TRIES):
        try:
            with urllib.request.urlopen(address, timeout=TIMEOUT) as response:
                return response.read().decode("utf-8", "replace")
        except Exception as error:
            if number == TRIES - 1:
                raise ValueError("API 호출 실패: " + type(error).__name__) from None
            time.sleep(2)


def read_json_items(url, params):
    """식약처 응답(JSON)에서 품목 목록과 전체 건수를 꺼낸다."""
    answer = json.loads(call_api(url, params))
    head = answer.get("header") or {}
    if head.get("resultCode") not in ("00", "0"):
        raise ValueError("식약처 API 응답 오류")
    body = answer.get("body")
    if not isinstance(body, dict) or "totalCount" not in body:
        raise ValueError("식약처 응답에 전체 건수가 없습니다.")
    items = []
    for one in body.get("items") or []:
        # 응답이 {"item": {...}} 로 한 겹 더 싸여 있는 경우가 있다
        items.append(one.get("item", one))
    return items, body.get("totalCount") or 0


def read_xml_items(url, params):
    """심평원 응답(XML)에서 항목 목록을 꺼낸다.

    심평원은 서버가 바쁘면 resultCode 를 99 로 돌려준다(접속 자리 부족).
    이때 HTTP 는 200 이라서 call_api 의 재시도가 걸리지 않는다.
    같은 요청이 조금 뒤에는 성공하므로, 잠깐 쉬고 다시 묻는다.
    """
    for number in range(BUSY_TRIES):
        root = ET.fromstring(call_api(url, params))
        code = root.findtext("./header/resultCode")
        if code in ("00", "0"):
            break
        if code != "99":
            raise ValueError("심평원 API 응답 오류 (코드 " + str(code) + ")")
        if number == BUSY_TRIES - 1:
            raise ValueError("심평원 서버가 계속 바쁩니다 (코드 99)")
        time.sleep(2 + number)
    items = []
    for item in root.findall("./body/items/item"):
        one = {}
        for field in item:
            one[field.tag] = (field.text or "").strip()
        items.append(one)
    if url == HIRA_PRICE:
        total = int(root.findtext("./body/totalCount", "-1"))
        if len(items) != min(total, 1):
            raise ValueError("심평원 제품 조회 건수가 응답과 일치하지 않습니다.")
    return items


# ─────────────────────────────────────────────────────────────
# 2. 이름 다루기
# ─────────────────────────────────────────────────────────────
def search_name(pharmcat_name):
    """PharmCAT 이름을 식약처 검색어로 바꾼다.

    식약처 성분명은 'Clopidogrel Bisulfate' 처럼 낱말마다 첫 글자가 대문자다.
    소문자로 보내면 한 건도 안 나오므로 맞춰 준다.
        'clopidogrel'                      -> 'Clopidogrel'
        'ascorbic acid (vitamin c), plain' -> 'Ascorbic Acid'
        'fluoxetine / olanzapine'          -> 'Fluoxetine'   (첫 성분으로 찾는다)
    """
    name = pharmcat_name
    if "(" in name:
        name = name[:name.find("(")]
    if "," in name:
        name = name[:name.find(",")]
    if "/" in name:
        name = name[:name.find("/")]
    words = []
    for word in name.split():
        words.append(word.capitalize())
    return " ".join(words)


def catalog_parts(pharmcat_name):
    """PharmCAT 이름에 들어 있는 성분들을 소문자 목록으로 돌려준다."""
    parts = []
    for piece in pharmcat_name.split("/"):
        piece = piece.strip().casefold()
        if piece and piece not in parts:
            parts.append(piece)
    return parts


def product_parts(ingredient_text):
    """제품의 영문 성분 구성을 겹치지 않게 목록으로 돌려준다.

    'Warfarin Sodium/Warfarin Sodium' 은 같은 성분이 두 번 적힌 것이므로 하나로 센다.
    """
    parts = []
    for piece in (ingredient_text or "").split("/"):
        piece = piece.strip()
        if piece and piece not in parts:
            parts.append(piece)
    return parts


def find_ingredient_names(name, _key):
    """동일한 RxNorm 성분 개념에서 식약처 조회에 쓸 다른 이름을 얻는다."""
    group = rxnorm_request("rxcui.json", name=name, search=0).get("idGroup")
    if not isinstance(group, dict):
        raise ValueError("RxNorm 성분 조회 응답이 올바르지 않습니다.")
    codes = set(group.get("rxnormId") or ())
    if len(codes) != 1:
        return []
    code = codes.pop()
    if not code.isascii() or not code.isdecimal():
        raise ValueError("RxNorm 성분 ID가 올바르지 않습니다.")
    props = rxnorm_request(f"rxcui/{code}/properties.json").get("properties")
    if not isinstance(props, dict) or not props.get("tty"):
        raise ValueError("RxNorm 성분 속성 응답이 올바르지 않습니다.")
    if props["tty"] not in {"IN", "PIN"}:
        return []
    names = [" ".join((props.get(field) or "").casefold().split()) for field in ("name", "synonym")]
    return list(dict.fromkeys(value for value in names if value and value != name.casefold()))


def matches_alternate(ingredient, alternatives):
    ingredient = " ".join(ingredient.casefold().split())
    for alternative in alternatives:
        if ingredient == alternative:
            return True
        if ingredient.startswith(alternative + " ") and ingredient[len(alternative) + 1:] in SALT_NAMES:
            return True
    return False


def same_composition(pharmcat_name, ingredient_text, alternates=None):
    """PharmCAT 항목과 제품의 성분 구성이 맞는지 본다.

    단일 성분 약이면 제품도 성분이 하나여야 하고, 그 성분이 찾던 이름으로 시작해야 한다.
    복합제면 PharmCAT 이름의 성분이 모두 제품 성분에 들어 있어야 한다.
    어떤 성분이 더 들어가는지 이름에 적혀 있지 않으면(combinations) 연결하지 않는다.
    """
    # 'combinations' 처럼 어떤 성분이 더 들어가는지 적혀 있지 않으면 연결하지 않는다
    if "combination" in pharmcat_name.casefold():
        return False
    wanted = catalog_parts(pharmcat_name)
    found = product_parts(ingredient_text)
    alternates = alternates or {}
    if not wanted or not found:
        return False
    if len(wanted) == 1:
        if len(found) != 1:
            return False
        return (found[0].casefold().startswith(search_name(pharmcat_name).casefold())
                or matches_alternate(found[0], alternates.get(wanted[0], ())))
    for one in wanted:
        matched = False
        for item in found:
            if (item.casefold().startswith(one.split()[0])
                    or matches_alternate(item, alternates.get(one, ()))):
                matched = True
        if not matched:
            return False
    return True


def edi_codes(edi_text):
    """품목의 보험코드를 순서대로 뽑고 중복을 제거한다."""
    return list(dict.fromkeys(filter(None, re.split(r"[,;\s]+", edi_text or ""))))


def product_name_with_specification(name, hira_product):
    """심평원 품목명 끝의 규격을 식약처 품목명에 붙인다."""
    _, separator, specification = (hira_product.get("itmNm") or "").strip().rpartition("_(")
    if separator and specification.endswith(")") and specification[:-1].strip():
        return f"{name}_({specification[:-1].strip()})"
    return name


def clean_ingredient_ko(main_ingredient):
    """식약처 주성분 칸에서 한글 성분명만 남긴다.

    성분이 여러 개면 '|' 나 '/' 로 이어져 오고, 앞에는 성분코드가 붙어 있다.
        '[M250541]클로피도그렐황산염'                  -> '클로피도그렐황산염'
        '주석산에피네프린|[M098432]아티카인염산염'      -> '주석산에피네프린 + 아티카인염산염'
    """
    text = (main_ingredient or "").strip().replace("/", "|")
    names = []
    for piece in text.split("|"):
        piece = piece.strip()
        if "]" in piece:
            piece = piece[piece.find("]") + 1:]
        piece = piece.strip()
        if piece and piece not in names:
            names.append(piece)
    return " + ".join(names)


# ─────────────────────────────────────────────────────────────
# 3. 조회
# ─────────────────────────────────────────────────────────────
def find_products(pharmcat_name, mfds_key):
    """식약처에서 그 성분이 들어간 국내 품목을 모두 받는다."""
    word = search_name(pharmcat_name)
    if not word:
        return []
    products = []
    page = 1
    expected = None
    while True:
        items, total = read_json_items(MFDS_LIST, {
            "serviceKey": mfds_key, "type": "json",
            "numOfRows": PAGE_SIZE, "pageNo": page,
            "item_ingr_name": word,
        })
        total = int(total)
        if (total < 0 or (expected is not None and total != expected)
                or len(products) + len(items) > total or (not items and len(products) < total)):
            raise ValueError("식약처 품목 목록 수집이 불완전합니다.")
        expected = total
        products.extend(items)
        if len(products) == total:
            return products
        page += 1


def find_product_detail(item_seq, mfds_key):
    """식약처 품목기준코드로 해당 품목의 허가 상세를 읽는다."""
    items, _ = read_json_items(MFDS_DETAIL, {
        "serviceKey": mfds_key, "type": "json",
        "numOfRows": 1, "pageNo": 1, "item_seq": item_seq,
    })
    if not items:
        return {}
    if str(items[0].get("ITEM_SEQ")) != str(item_seq):
        raise ValueError("식약처 상세 응답의 품목기준코드가 요청과 일치하지 않습니다.")
    return items[0]


def find_ingredient_ko(item_seq, mfds_key):
    """식약처 허가 상세에서 그 품목의 한글 주성분명을 받는다."""
    return clean_ingredient_ko(find_product_detail(item_seq, mfds_key).get("MAIN_ITEM_INGR"))


def find_hira_product(product_code, hira_key):
    """심평원 약가목록에서 그 제품코드가 실제로 있는지 확인한다."""
    items = read_xml_items(HIRA_PRICE, {
        "ServiceKey": hira_key, "numOfRows": 1, "pageNo": 1, "mdsCd": product_code,
    })
    if not items:
        return {}
    if items[0].get("mdsCd") != product_code:
        raise ValueError("심평원 응답의 제품코드가 요청과 일치하지 않습니다.")
    return items[0]


def find_hira_ingredient(general_code, hira_key):
    """심평원 성분약효정보에서 일반명코드의 영문 일반명을 받는다."""
    items = read_xml_items(HIRA_INGREDIENT, {
        "ServiceKey": hira_key, "numOfRows": 1, "pageNo": 1, "gnlNmCd": general_code,
    })
    if not items:
        return ""
    return items[0].get("gnlNm", "")


# ─────────────────────────────────────────────────────────────
# 4. 한 약물의 결과 줄 만들기 (여기는 인터넷 없이 시험할 수 있다)
# ─────────────────────────────────────────────────────────────
def approval_state(product):
    # 해외 판매명이 적힌 품목도 국내 허가 상태와 보험코드를 확인한다.
    if "수출용" in (product.get("ITEM_NAME") or ""):
        return "export_only"
    status = (product.get("CANCEL_NAME") or "").strip()
    end_date = (product.get("CANCEL_DATE") or "").strip()
    if status in INACTIVE_APPROVALS:
        return "inactive"
    if status == "정상" and not end_date:
        return "active"
    return "unknown"


def build_rows(drug_key, pharmcat_name, products, ingredient_ko, *, alternates=None):
    """품목 목록을 CSV 한 줄씩으로 바꾼다.

    - 성분 구성이 맞지 않는 제품(복합제 등)은 뺀다
    - 식약처 허가 상태가 정상으로 확인된 품목을 사용한다
    - 보험코드가 없는 제품(수출용 등)은 심평원 제품코드를 붙일 수 없어 뺀다
    - 같은 제품코드가 여러 번 나오면(포장만 다른 경우) 한 번만 남긴다
    - 쓸 제품이 없으면 상태 한 줄만 남긴다
    """
    rows = []
    seen_codes = set()
    wrong_composition = 0
    no_insurance_code = 0
    inactive = 0
    unknown = 0
    for product in products:
        approval = approval_state(product)
        if approval == "export_only":
            continue
        if not same_composition(pharmcat_name, product.get("ITEM_INGR_NAME"), alternates):
            wrong_composition += 1
            continue
        if approval == "inactive":
            inactive += 1
            continue
        if approval == "unknown":
            unknown += 1
            continue
        codes = edi_codes(product.get("EDI_CODE"))
        if not codes:
            # 수출용 품목처럼 보험코드가 없으면 심평원 제품코드를 붙일 수 없다
            no_insurance_code += 1
            continue
        for code in codes:
            if code in seen_codes:
                continue
            seen_codes.add(code)
            rows.append({
                "drug_key": drug_key,
                "product_code": code,
                "ingredient_ko": ingredient_ko,
                "product_name_ko": (product.get("ITEM_NAME") or "").strip(),
                "status": "matched",
            })
    if rows:
        return rows
    if unknown:
        state = "ambiguous"
        reason = UNKNOWN_APPROVAL
    elif no_insurance_code:
        state = "no_match"
        reason = NO_INSURANCE_CODE
    elif inactive:
        state = "no_match"
        reason = NO_ACTIVE_APPROVAL
    elif wrong_composition:
        state = "ambiguous"      # 품목은 있는데 성분 구성이 PharmCAT 항목과 다르다
        reason = ""
    else:
        state = "no_match"
        reason = NO_INGREDIENT_MATCH
    return [{"drug_key": drug_key, "product_code": "", "ingredient_ko": "",
             "product_name_ko": "", "status": state, "reason": reason}]


def map_one_drug(drug_key, pharmcat_name, mfds_key, hira_key, *, cached=None):
    """약물 하나를 국내 제품에 연결한다."""
    def query(fetch, value, key):
        return cached(fetch, value, key) if cached else fetch(value, key)

    parts = catalog_parts(pharmcat_name)
    alternates = {}
    for part in parts:
        name = search_name(part).casefold()
        if name:
            alternates[part] = query(find_ingredient_names, name, "")
    additional_terms = alternates.get(parts[0], ()) if parts else ()
    search_terms = dict.fromkeys([pharmcat_name, *additional_terms])
    products = []
    seen_items = set()
    for term in search_terms:
        for product in query(find_products, term, mfds_key):
            item_seq = product.get("ITEM_SEQ")
            if item_seq and item_seq in seen_items:
                continue
            products.append(product)
            if item_seq:
                seen_items.add(item_seq)
    rows = build_rows(drug_key, pharmcat_name, products, "", alternates=alternates)
    if rows[0]["status"] != "matched":
        return rows

    item_ids = {}
    for product in products:
        if approval_state(product) == "active" and same_composition(
                pharmcat_name, product.get("ITEM_INGR_NAME"), alternates):
            for code in edi_codes(product.get("EDI_CODE")):
                item_ids.setdefault(code, product.get("ITEM_SEQ"))
    confirmed = []
    for row in rows:
        code = row["product_code"]
        hira_product = query(find_hira_product, code, hira_key)
        if not hira_product:
            print(f"   {drug_key}: 심평원 제품 조회 0건 ({code})", flush=True)
            continue
        item_seq = item_ids[code]
        if item_seq:
            row["ingredient_ko"] = query(find_ingredient_ko, item_seq, mfds_key)
        row["product_name_ko"] = product_name_with_specification(row["product_name_ko"], hira_product)
        confirmed.append(row)
    return confirmed or [{"drug_key": drug_key, "product_code": "", "ingredient_ko": "",
                          "product_name_ko": "", "status": "ambiguous",
                          "reason": "후보 제품코드를 심평원 약가목록에서 확인하지 못함"}]


def map_one_drug_safely(drug_key, pharmcat_name, mfds_key, hira_key, cached=None):
    """한 약물을 조회하되, 조회나 자료 처리가 실패하면 error 줄 하나를 돌려준다.

    인증 실패, 서비스 장애, 응답이 예상과 다른 경우를 모두 error 로 본다.
    이렇게 해야 '국내에 제품이 없다(no_match)' 와 '조회를 못 했다(error)' 가
    섞이지 않는다.
    """
    try:
        return map_one_drug(drug_key, pharmcat_name, mfds_key, hira_key, cached=cached)
    except (OSError, KeyError, TypeError, AttributeError, ValueError, ET.ParseError) as error:
        print("   " + drug_key + ": " + str(error), file=sys.stderr)
        return [{"drug_key": drug_key, "product_code": "", "ingredient_ko": "",
                 "product_name_ko": "", "status": "error", "reason": API_ERROR}]


# ─────────────────────────────────────────────────────────────
# 5. 파일 읽고 쓰기
# ─────────────────────────────────────────────────────────────
def read_catalog(path):
    """A 가 만든 약물 목록을 읽는다."""
    drugs = []
    with open(path, encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            key = (row.get("drug_key") or "").strip()
            name = (row.get("pharmcat_name") or "").strip()
            if key:
                drugs.append((key, name))
    return drugs


def write_products(path, rows):
    """결과를 CSV 로 저장한다."""
    # utf-8-sig 로 저장하면 엑셀에서 더블클릭으로 열어도 한글이 깨지지 않는다
    with open(path, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=HEADER)
        writer.writeheader()
        writer.writerows(rows)


def read_reviewed_rows(path):
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != HEADER:
            return {}
        return {
            row["drug_key"]: row for row in reader
            if (row["status"] == "no_match" and row["reason"] == NO_INSURANCE_CODE)
            or (row["drug_key"] == "sacituzumab govitecan"
                and row["status"] == "matched" and row["product_code"] == "625900181")
        }


def read_option(name, basic):
    """명령줄에서 --catalog 같은 값을 읽는다."""
    for number in range(len(sys.argv)):
        if sys.argv[number] == name and number + 1 < len(sys.argv):
            return sys.argv[number + 1]
    return basic


def count_status(rows):
    """상태별로 약물이 몇 개인지 센다."""
    counts = {}
    seen = []
    for row in rows:
        pair = (row["drug_key"], row["status"])
        if pair in seen:
            continue
        seen.append(pair)
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return counts


def read_keys():
    """환경변수에서 식약처와 심평원 인증키를 읽는다."""
    return (os.environ.get("MFDS_SERVICE_KEY", "").strip(),
            os.environ.get("HIRA_SERVICE_KEY", "").strip())


def build_products_csv(catalog, out_dir, mfds_key, hira_key, limit=0):
    """약물 목록을 읽어 API 로 조회하고 CSV 를 만든 뒤 저장한 경로를 돌려준다.

    main.py 에서 표가 아직 없을 때 이 함수를 불러 자료를 직접 만들 수 있다.
        import hira_mapping
        mfds_key, hira_key = hira_mapping.read_keys()
        hira_mapping.build_products_csv("data/drug_catalog.csv", "data",
                                        mfds_key, hira_key)

    limit 에 0 보다 큰 수를 주면 앞의 그 개수만 조회한다(발표·시험용).
    """
    drugs = read_catalog(catalog)
    if limit > 0:
        drugs = drugs[:limit]
    print("약물 " + str(len(drugs)) + "개를 국내 제품에 연결합니다.")

    os.makedirs(out_dir, exist_ok=True)
    filename = "drug_products_kr_sample.csv" if limit > 0 else "drug_products_kr.csv"
    path = os.path.join(out_dir, filename)
    reviewed_rows = read_reviewed_rows(os.path.join(out_dir, "drug_products_kr.csv"))
    if not drugs:
        raise ValueError("약물 목록이 비어 있습니다.")
    checkpoint = path + ".sqlite3"
    rows = []
    with closing(sqlite3.connect(checkpoint)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS api_results "
                   "(operation TEXT, query TEXT, payload TEXT, PRIMARY KEY(operation, query))")

        def cached(fetch, value, key):
            identity = (fetch.__name__, str(value))
            saved = db.execute("SELECT payload FROM api_results WHERE operation=? AND query=?",
                               identity).fetchone()
            if saved is not None:
                return json.loads(saved[0])
            result = fetch(value, key)
            with db:
                db.execute("INSERT INTO api_results VALUES (?, ?, ?)",
                           (*identity, json.dumps(result, ensure_ascii=False)))
            return result

        for number, (key, name) in enumerate(drugs, 1):
            print(f" ({number}/{len(drugs)}) {key}", flush=True)
            mapped = map_one_drug_safely(key, name, mfds_key, hira_key, cached=cached)
            if mapped[0]["status"] == "error":
                print("")
                print("수집을 중단합니다 (" + str(number - 1) + "/" + str(len(drugs)) + "개 완료).")
                if os.path.exists(path):
                    when = time.strftime("%Y-%m-%d %H:%M",
                                         time.localtime(os.path.getmtime(path)))
                    print("기존 표를 그대로 둡니다: " + path + " · 마지막 저장 " + when)
                else:
                    print("아직 저장된 표가 없어 이번에는 표를 만들지 못했습니다.")
                print("같은 명령을 실행하면 " + key + " 부터 다시 조회합니다.")
                return None
            reviewed = reviewed_rows.get(key)
            if reviewed and len(mapped) == 1 and mapped[0].get("reason") == NO_INGREDIENT_MATCH:
                if reviewed["status"] == "no_match":
                    mapped = [reviewed]
                else:
                    # The reviewed Trodelvy row has a known MFDS item identifier.
                    detail = cached(find_product_detail, "202301485", mfds_key)
                    code = reviewed["product_code"]
                    if (approval_state(detail) == "active"
                            and code in edi_codes(detail.get("EDI_CODE"))
                            and cached(find_hira_product, code, hira_key)):
                        mapped = [reviewed]
            rows.extend(mapped)

        with tempfile.NamedTemporaryFile(dir=out_dir, delete=False) as handle:
            temporary = handle.name
        try:
            write_products(temporary, rows)
            with open(temporary, encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file)
                if reader.fieldnames != HEADER or list(reader) != [
                    {field: row.get(field, "") for field in HEADER} for row in rows
                ]:
                    raise ValueError("저장한 CSV가 조회 결과와 일치하지 않습니다.")
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    os.unlink(checkpoint)
    print("")
    print(path + " 에 " + str(len(rows)) + "줄을 저장했습니다.")
    print("상태별 약물 수: " + str(count_status(rows)))
    return path


def main():
    catalog = read_option("--catalog", os.path.join("data", "drug_catalog.csv"))
    out_dir = read_option("--out-dir", "data")
    limit = read_option("--limit", "")          # 시험할 때 앞의 몇 개만 조회

    mfds_key, hira_key = read_keys()
    if not mfds_key or not hira_key:
        print("환경변수 MFDS_SERVICE_KEY 와 HIRA_SERVICE_KEY 를 설정해 주세요.")
        return
    if not os.path.exists(catalog):
        print("약물 목록 파일이 없습니다: " + catalog)
        print("먼저 python pharmcat_reader.py --build-catalog --out-dir data 를 실행하세요.")
        return

    count = 0
    if limit.isdigit():
        count = int(limit)
    try:
        saved = build_products_csv(catalog, out_dir, mfds_key, hira_key, count)
    except (ValueError, OSError, sqlite3.Error, ET.ParseError, KeyboardInterrupt) as error:
        print(f"수집 중단: {error}. 같은 명령으로 저장된 조회부터 이어받을 수 있습니다.", file=sys.stderr)
        raise SystemExit(1) from None
    if saved is None:
        raise SystemExit(1)



if __name__ == "__main__":
    main()
