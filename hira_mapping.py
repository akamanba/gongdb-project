"""C 역할 — PharmCAT 약물에 국내 성분명과 제품을 연결한다.

실행
    python hira_mapping.py --catalog data/drug_catalog.csv --out-dir data

쓰는 공공 OpenAPI (공공데이터포털 활용신청 필요)
    식약처 의약품 제품 허가정보  영문 성분명으로 국내 품목을 찾고, 한글 성분명을 확인한다
    심평원 약가기준정보          보험코드로 심평원 제품코드와 일반명코드를 확인한다
    심평원 의약품성분약효정보    일반명코드로 심평원이 쓰는 영문 일반명을 확인한다

인증키는 환경변수가 있으면 그것을, 없으면 read_keys() 의 기본 키를 쓴다.
아무 설정 없이도 실행되도록 수업 제출용 키를 코드에 두었다.
자기 키로 돌리려면 아래 환경변수를 설정한다.
    MFDS_SERVICE_KEY   식약처
    HIRA_SERVICE_KEY   심평원
"""

import csv
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

MFDS_LIST = "https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08/getDrugPrdtPrmsnInq08"
MFDS_DETAIL = "https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08/getDrugPrdtPrmsnDtlInq08"
HIRA_PRICE = "https://apis.data.go.kr/B551182/dgamtCrtrInfoService1.2/getDgamtList"
HIRA_INGREDIENT = "https://apis.data.go.kr/B551182/msupCmpnMeftInfoService/getMajorCmpnNmCdList"

HEADER = ["drug_key", "product_code", "ingredient_ko", "product_name_ko", "status"]
PAGE_SIZE = 100          # 한 번에 받을 품목 수 (이 API 는 최대 500)
TIMEOUT = 30
TRIES = 3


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
                raise ValueError("API 호출 실패: " + str(error))
            time.sleep(2)


def read_json_items(url, params):
    """식약처 응답(JSON)에서 품목 목록과 전체 건수를 꺼낸다."""
    answer = json.loads(call_api(url, params))
    head = answer.get("header") or {}
    if head.get("resultCode") not in ("00", None):
        raise ValueError("식약처 응답 오류: " + str(head.get("resultMsg")))
    body = answer.get("body") or {}
    items = []
    for one in body.get("items") or []:
        # 응답이 {"item": {...}} 로 한 겹 더 싸여 있는 경우가 있다
        items.append(one.get("item", one))
    return items, body.get("totalCount") or 0


def read_xml_items(url, params):
    """심평원 응답(XML)에서 항목 목록을 꺼낸다."""
    root = ET.fromstring(call_api(url, params))
    code = root.findtext("./header/resultCode")
    if code not in ("00", "0"):
        raise ValueError("심평원 응답 오류: " + str(root.findtext("./header/resultMsg")))
    items = []
    for item in root.findall("./body/items/item"):
        one = {}
        for field in item:
            one[field.tag] = (field.text or "").strip()
        items.append(one)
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


def same_composition(pharmcat_name, ingredient_text):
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
    if not found:
        return False
    if len(wanted) == 1:
        if len(found) != 1:
            return False
        return found[0].casefold().startswith(search_name(pharmcat_name).casefold())
    for one in wanted:
        matched = False
        for item in found:
            if item.casefold().startswith(one.split()[0]):
                matched = True
        if not matched:
            return False
    return True


def first_edi_code(edi_text):
    """보험코드가 '644902212,644902220' 처럼 여러 개면 첫 번째만 쓴다."""
    text = (edi_text or "").strip()
    if not text:
        return ""
    return text.split(",")[0].strip()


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
    while True:
        items, total = read_json_items(MFDS_LIST, {
            "serviceKey": mfds_key, "type": "json",
            "numOfRows": PAGE_SIZE, "pageNo": page,
            "item_ingr_name": word,
        })
        if not items:
            return products
        products.extend(items)
        if len(products) >= int(total):
            return products
        page += 1


def find_ingredient_ko(item_seq, mfds_key):
    """식약처 허가 상세에서 그 품목의 한글 주성분명을 받는다."""
    items, _ = read_json_items(MFDS_DETAIL, {
        "serviceKey": mfds_key, "type": "json",
        "numOfRows": 1, "pageNo": 1, "item_seq": item_seq,
    })
    if not items:
        return ""
    return clean_ingredient_ko(items[0].get("MAIN_ITEM_INGR"))


def find_hira_product(product_code, hira_key):
    """심평원 약가목록에서 그 제품코드가 실제로 있는지 확인한다."""
    items = read_xml_items(HIRA_PRICE, {
        "ServiceKey": hira_key, "numOfRows": 1, "pageNo": 1, "mdsCd": product_code,
    })
    if not items:
        return {}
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
def build_rows(drug_key, pharmcat_name, products, ingredient_ko):
    """품목 목록을 CSV 한 줄씩으로 바꾼다.

    - 성분 구성이 맞지 않는 제품(복합제 등)은 뺀다
    - 보험코드가 없는 제품(수출용 등)은 심평원 제품코드를 붙일 수 없어 뺀다
    - 같은 제품코드가 여러 번 나오면(포장만 다른 경우) 한 번만 남긴다
    - 쓸 제품이 없으면 상태 한 줄만 남긴다
    """
    rows = []
    codes = []
    wrong_composition = 0
    no_insurance_code = 0
    for product in products:
        if not same_composition(pharmcat_name, product.get("ITEM_INGR_NAME")):
            wrong_composition += 1
            continue
        code = first_edi_code(product.get("EDI_CODE"))
        if not code:
            # 수출용 품목처럼 보험코드가 없으면 심평원 제품코드를 붙일 수 없다
            no_insurance_code += 1
            continue
        if code in codes:
            continue
        codes.append(code)
        rows.append({
            "drug_key": drug_key,
            "product_code": code,
            "ingredient_ko": ingredient_ko,
            "product_name_ko": (product.get("ITEM_NAME") or "").strip(),
            "status": "matched",
        })
    if rows:
        return rows
    if wrong_composition:
        state = "ambiguous"      # 품목은 있는데 성분 구성이 PharmCAT 항목과 다르다
    else:
        state = "no_match"       # 쓸 품목이 없거나 보험코드가 없어 연결하지 못했다
    return [{"drug_key": drug_key, "product_code": "", "ingredient_ko": "",
             "product_name_ko": "", "status": state}]


def map_one_drug(drug_key, pharmcat_name, mfds_key, hira_key):
    """약물 하나를 국내 제품에 연결한다."""
    try:
        products = find_products(pharmcat_name, mfds_key)
    except ValueError as error:
        print("   " + drug_key + " 품목 조회 실패: " + str(error))
        return [{"drug_key": drug_key, "product_code": "", "ingredient_ko": "",
                 "product_name_ko": "", "status": "error"}]

    ingredient_ko = ""
    for product in products:
        if same_composition(pharmcat_name, product.get("ITEM_INGR_NAME")):
            try:
                ingredient_ko = find_ingredient_ko(product.get("ITEM_SEQ"), mfds_key)
            except ValueError:
                ingredient_ko = ""      # 확인되지 않으면 빈칸으로 둔다
            break

    rows = build_rows(drug_key, pharmcat_name, products, ingredient_ko)

    # 심평원에서 첫 제품코드가 실제로 있는지 확인한다
    if rows[0]["status"] == "matched":
        try:
            found = find_hira_product(rows[0]["product_code"], hira_key)
            if not found:
                for row in rows:
                    row["status"] = "ambiguous"
            else:
                general_code = found.get("gnlNmCd", "")
                if general_code:
                    find_hira_ingredient(general_code, hira_key)
        except ValueError as error:
            print("   " + drug_key + " 심평원 확인 실패: " + str(error))
            for row in rows:
                row["status"] = "error"
    return rows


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
    """인증키 두 개를 읽는다.

    환경변수가 있으면 그것을 쓰고, 없으면 아래 기본 키를 쓴다.
    그래서 받는 사람이 아무 설정을 하지 않아도 그대로 실행된다.
    자기 키로 돌리려면 환경변수 MFDS_SERVICE_KEY, HIRA_SERVICE_KEY 를 설정한다.
    """
    basic = "3319b7c5a69149680f4627dfb10acd5b4c3ddc5f1853b2b92238e2a14eed3a31"
    return (os.environ.get("MFDS_SERVICE_KEY", basic),
            os.environ.get("HIRA_SERVICE_KEY", basic))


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

    rows = []
    for number in range(len(drugs)):
        key, name = drugs[number]
        print(" (" + str(number + 1) + "/" + str(len(drugs)) + ") " + key, flush=True)
        rows.extend(map_one_drug(key, name, mfds_key, hira_key))

    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "drug_products_kr.csv")
    write_products(path, rows)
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
    build_products_csv(catalog, out_dir, mfds_key, hira_key, count)



if __name__ == "__main__":
    main()
