# 공DB 개발 지침

공통 수집 원칙은 공식 API 우선이다. A는 버전이 고정된 약물 목록을, B는 질환 관계를, C는 국내 의약품 정보를 자동 조회한다. CSV는 모듈이 생성하는 결과와 캐시로 공유한다.

저장소에서 `A 시작해`, `B 시작해`, `C 시작해`를 받으면 아래 표의 해당 역할을 수행한다. 짧은 명령 하나에 구현, 예제 실행, 검증, 역할 브랜치에 push, PR 열기까지 포함된다. 같은 명령을 다시 받으면 해당 브랜치와 열린 PR을 확인하고 이어서 작업한다.

| 명령 | 맡은 일 | 브랜치 | 소유 파일 |
|---|---|---|---|
| `A 시작해` | PharmCAT 읽기, 약물 목록, 질환별 출력 통합 | `feature/pharmcat-report` | `pharmcat_reader.py`, `main.py`, `data/drug_catalog.csv`, `tests/test_a_*.py` |
| `B 시작해` | RxNorm·RxClass 약물–질환 매핑 | `feature/rxclass-diseases` | `rxclass_mapping.py`, `data/drug_diseases.csv`, `tests/test_b_*.py` |
| `C 시작해` | 국내 의약품 OpenAPI로 성분–제품 매핑 | `feature/hira-products` | `hira_mapping.py`, `data/drug_products_kr.csv`, `tests/test_c_*.py` |

## 사용자가 받는 결과

사용자는 PharmCAT의 개인별 `*.report.json`을 입력하고 질환별로 묶인 약물 보고서를 받는다. `genes`에서 개인의 유전형과 표현형을, `drugs`에서 출처별 권고를 읽는다. RxClass는 왜 그 약이 해당 질환 목록에 들어갔는지 설명하고, 심평원·식약처 OpenAPI는 국내 성분명과 제품 정보를 제공한다. 질환을 선택해도 약물유전체 권고에는 원래의 환자군·시술 조건이 붙는다.

**한 질환 → 약물별 한 항목 → 국내 제품 목록과 개인별 권고 목록** 순으로 출력한다. 같은 성분의 국내 제품이 세 개여도 권고는 성분 아래에 한 번만 표시한다. B·C의 표는 미리 생성하고, 개인 보고서를 읽을 때는 로컬 표를 사용한다.

## API로 수집하고 매핑 표로 공유하기

지원 약물 목록과 질환·제품 매핑에 필요한 외부 자료는 공식 API로 자동 수집한다. 사용자가 원자료 CSV를 찾아 내려받는 준비 단계 없이 실행되게 한다. 세 CSV는 프로그램이 생성하는 모듈 간 교환 파일이다. 개인 보고서를 열 때마다 동일한 197개 항목을 다시 조회할 필요는 없다.

| 역할 | API를 호출하는 시점 | 실행 결과 |
|---|---|---|
| A | 목록 생성·갱신 시 GitHub Contents API에서 PharmCAT 버전 고정 약물표 조회 | `data/drug_catalog.csv`. 개인의 유전형과 권고는 입력 `report.json`에서 읽는다. |
| B | 질환 표 생성·갱신 시 RxNorm으로 성분 확인 후 RxClass 조회 | `data/drug_diseases.csv` |
| C | 제품 표 생성·갱신 시 심평원·식약처 OpenAPI 조회 | `data/drug_products_kr.csv` |

각 수집기는 페이지가 있는 API에서 마지막 페이지까지 읽고 HTTP 상태와 응답 본문의 오류 코드를 확인한다. 타임아웃·429·일시적 서버 오류는 제한적으로 재시도한다. 조회 중단과 정상 응답 0건을 구별한다. 검증한 결과를 저장한 뒤 기존 표를 교체한다. 장애 시 이전 성공본을 쓰면 출처·마지막 성공일·이번 실패를 표시하고, 성공본이 없으면 실패를 알린다. 예시 응답은 오프라인 테스트에 사용한다.

## 세 역할이 공유하는 데이터

버전 기준은 PharmCAT **3.4.0**이다. 공식 문서 `## Drugs` 표의 약물 항목 **197개**가 매핑 범위다. 복합제 항목도 한 항목으로 유지한다. 환자 한 명의 JSON은 그 사람의 결과를 읽는 데 사용한다. 개발·PR 예시는 공개 샘플이나 가상 데이터로 재현한다. [버전 고정 약물표](https://github.com/PharmGKB/PharmCAT/blob/v3.4.0/docs/Genes-Drugs.md#drugs) · [공개 예시 report.json](https://raw.githubusercontent.com/PharmGKB/PharmCAT/v3.4.0/docs/examples/pharmcat.example.report.json)

CSV는 UTF-8, 첫 줄은 아래 헤더, 모든 식별자는 문자열이다. `drug_key`는 공식 표에 실린 원문 `pharmcat_name`에 Python 식 `" ".join(pharmcat_name.split()).casefold()`를 적용한 값이다. 슬래시·괄호·쉼표를 보존하고 쉼표가 있는 값은 CSV 규칙에 맞게 인용한다. B·C는 받은 키를 그대로 반환한다.

| 경로 | 헤더 순서 | 한 행의 의미 |
|---|---|---|
| `data/drug_catalog.csv` | `drug_key,pharmcat_name` | 지원 약물 한 항목 |
| `data/drug_diseases.csv` | `drug_key,rxcui,disease_id,disease_name,relation,status` | 한 약물과 한 질환의 치료 또는 예방 관계 |
| `data/drug_products_kr.csv` | `drug_key,product_code,ingredient_ko,product_name_ko,status` | 한 약물과 한 국내 제품코드의 연결 |

B·C는 모든 입력 키에 대해 결과를 남긴다. 확인된 행은 `matched`, 정확한 약물·제품 연결이 없으면 `no_match`, 후보가 모호하면 `ambiguous`, 조회나 원자료 처리 실패는 `error`다. B가 RxCUI를 확인했지만 질환 관계가 없으면 `no_relation`이다. 매핑을 확정하지 못한 키에는 상태 행 하나를 기록하고, 확인한 식별자만 채운다. 네트워크 오류가 기존의 정상 결과를 빈 표로 덮어쓰지 않게 한다.

**첫날에도 동시에 시작할 수 있다.** A의 CSV가 아직 없으면 B·C는 아래 두 줄의 약물로 임시 CSV를 만들어 개발한다. 전체 실행이 필요하면 같은 버전의 공식 표와 위 키 규칙으로 임시 목록을 생성한다. 저장소의 정식 `drug_catalog.csv`는 A가 관리한다.

```csv
drug_key,pharmcat_name
clopidogrel,clopidogrel
codeine,codeine
```

## A 시작해 — 개인 보고서와 출력

1. `python pharmcat_reader.py --build-catalog --out-dir data`로 목록을 생성한다. [GitHub Contents API의 v3.4.0 약물표](https://api.github.com/repos/PharmGKB/PharmCAT/contents/docs/Genes-Drugs.md?ref=v3.4.0)를 조회해 `## Drugs` 표를 읽고 키가 197개로 고유한지 확인한다. `pharmcat_reader.py`에서 실제 공개 JSON의 `genes[유전자]`와 `drugs[출처][약물]`를 읽는다. 유전형 표기와 표현형 목록은 `sourceDiplotypes[].label`과 `sourceDiplotypes[].phenotypes` 등 실제 레코드에서 읽고, 해당 권고의 유전자 연결은 annotation의 `genotypes`를 따른다. 여러 유전자 또는 여러 가능한 결과를 보존한다.
2. `guidelines[].annotations[]`의 `drugRecommendation`, `classification`, `population`, `alternateDrugAvailable` 및 원래 출처·근거 링크를 보존한다. 대체약 이름은 원문에 명시된 경우만 표시한다. `lookupKey`나 권고문이 비어도 약물의 `messages`에 지침 참조 안내가 있으면 링크와 함께 보존한다. 보고서의 `pharmcatVersion`과 `dataVersion`을 결과에 기록한다. 빈 annotations, 명시적인 `No recommendation`, 실제 처방 권고를 구별한다. 비어 있는 값은 미상으로 두고 `false`와 구분한다.
3. `main.py`에서 두 매핑 표를 `drug_key`로 각각 묶은 뒤 개인 결과와 연결한다. 질환 관계가 없는 보고서 약물에는 ‘질환 미매핑’과 이유를, 국내 제품을 못 찾으면 ‘국내 제품 매핑 없음’과 이유를 표시한다. 입력 표 자체가 없으면 어떤 표가 필요한지 안내한다.
4. 통합 실행 형식은 `python main.py --report sample.report.json --data-dir data`로 통일한다. 테스트에서는 임시 폴더에 작은 B·C 데이터 표를 작성해 아래 예시를 검증한다. B·C의 브랜치가 합쳐지기 전에도 자신의 PR을 열 수 있다.

## B 시작해 — RxClass 질환

1. `rxclass_mapping.py`가 공통 약물 목록을 읽고 영문명으로 RxNorm 성분 RxCUI를 확인하게 한다. 복합제와 단일제의 성분 구성을 구별하고 여러 후보 중 정확한 개념을 결정할 수 없으면 `ambiguous`로 기록한다.
2. RxClass `class/byRxcui.json`에서 요청 파라미터 `relaSource=MEDRT`, `relas=may_treat may_prevent`를 URL 인코딩해 전송한다. 요청 키는 복수형 `relas`, 응답 키는 단수형 `rela`다. `classType=DISEASE`이며 `rela`가 `may_treat` 또는 `may_prevent`인 결과를 사용한다. `classId`와 `className`을 보존하고 `(drug_key, disease_id, relation)` 기준으로 중복을 제거한다. 해당 관계는 ‘RxClass 관련 질환’으로 표시한다. [RxNorm 이름 조회](https://lhncbc.nlm.nih.gov/RxNav/APIs/api-RxNorm.findRxcuiByString.html) · [RxClass 관계 조회](https://lhncbc.nlm.nih.gov/RxNav/APIs/api-RxClass.getClassByRxNormDrugId.html)
   - 검증된 복합제의 구성 성분에서 가져온 관계는 같은 `relation` 열에 `ingredient_may_treat`, `ingredient_may_prevent`로 기록한다. A는 화면에 구성 성분 기준 연결임을 표시한다. 이 관계만으로 복합제 전체의 적응증을 판단하지 않는다.
3. `python rxclass_mapping.py --catalog data/drug_catalog.csv --out-dir data`로 결과를 다시 생성할 수 있게 한다. 정상 조회, 관계 0개, 통신 실패를 오프라인 응답 예시로 각각 확인한다. 실제 조회한 목록에는 조회일과 상태별 약물 수를 PR에 함께 기록한다.

## C 시작해 — 국내 제품 OpenAPI

실행 명령은 `python hira_mapping.py --catalog data/drug_catalog.csv --out-dir data`다. 공통 약물 목록과 API 인증키만 있으면 국내 원자료 수집부터 결과 CSV 저장까지 수행한다.

1. **심평원에서 성분과 제품코드를 연결한다.** 의약품성분약효정보조회서비스에서 일반명(`gnlNm`) 또는 일반명코드(`gnlNmCd`)로 성분을 확인한다. 약가기준정보조회서비스의 약가목록조회는 제품코드(`mdsCd`)·품목명(`itmNm`) 등 문서화된 조건을 지원한다. 성분코드로 역검색해야 하는 경우 약가목록을 페이지 단위로 받아 응답의 일반명코드로 색인을 만든 뒤 재사용한다. `product_code`에는 심평원의 제품코드, `product_name_ko`에는 해당 품목명을 넣는다. [성분약효정보 API](https://www.data.go.kr/data/15021027/openapi.do) · [약가기준정보 API](https://www.data.go.kr/data/15054445/openapi.do)
2. **식약처 허가정보로 명칭과 성분 구성을 대조한다.** 제품 허가 목록·상세·주성분 상세 기능을 사용한다. 보험코드(EDI)나 품목기준코드가 확인되면 해당 조회 기능에서 지원하는 코드로 품목을 특정하고, 실제 응답에서 한글 성분명과 염·복합제 구성을 확인한다. `ingredient_ko`에는 확인된 이름만 넣는다. 심평원 제품코드, 식약처 품목기준코드, 포장 표준코드는 각각 원래 의미를 유지한다. DUR 금기·주의 목록은 전체 국내 제품 사전의 대체 자료로 사용하지 않는다. [의약품 제품 허가정보 API](https://www.data.go.kr/data/15095677/openapi.do)
3. PharmCAT과 유효성분 구성이 일치하는 품목을 연결한다. 확인된 염·동의어는 근거를 남긴다. 같은 제품코드의 여러 포장은 한 건으로 묶고 서로 다른 제품코드는 보존한다. `no_match`는 사용한 자료 범위에서 연결을 찾지 못했다는 의미다. 인증 실패·서비스 장애·불완전한 페이지 수집은 `error`로 취급한다.
4. 각 서비스 활용 신청을 마친 공공데이터포털 키를 환경변수 `HIRA_SERVICE_KEY`, `MFDS_SERVICE_KEY`로 읽는다. 같은 키로 두 서비스가 승인되었으면 두 변수에 같은 값을 지정할 수 있다. 호출 URL·로그·커밋에는 키 값을 남기지 않는다. PR에는 조회한 서비스, 조회일, 상태별 약물 수, 한글 성분명 누락 수, 실제 조회와 테스트 응답의 검증 범위를 기록한다.

## 세 역할의 공통 합격 예시

아래 값은 출력 구조를 확인하는 가상 예시다. A는 통합 테스트에, B·C는 자신의 출력이 A에 전달되는지 점검할 때 사용한다.

| 입력 상황 | 기대하는 출력 |
|---|---|
| 약물 X가 질환 D1과 `may_treat`, D2와 `may_prevent`로 연결됨 | D1에는 ‘치료’, D2에는 ‘예방’으로 약물 X가 한 번씩 나타남 |
| X에 국내 제품 P1·P2·P3, 상황이 다른 권고 R1·R2가 있음 | 각 질환의 X 아래 `제품 [P1, P2, P3]`와 `권고 [R1, R2]`가 각각 보임. R1·R2에 출처와 적용 상황이 남음 |
| P3의 포장 행만 한 줄 더 들어옴 | 제품은 세 개로 유지됨 |
| X의 제품 매핑을 지움. C가 `no_match`를 반환함 | ‘국내 제품 매핑 없음’과 함께 X의 질환 관계와 두 권고가 표시됨 |
| 출처 하나의 annotations가 비어 있고 다른 출처가 `No recommendation`을 명시함 | 각각 ‘해당 권고 데이터 없음’, ‘지침이 별도 권고를 제시하지 않음’으로 구분됨 |

예시로 D1에서 사용자가 보게 될 내용은 다음과 같다.

```text
D1 (치료)
  약물 X
    국내 제품  P1, P2, P3
    개인 결과  유전자 G · 유전형 GT · 표현형 PH
    권고 R1    출처 S1 · 강도 K1 · 적용 상황 T1 · 대체약 언급 있음
    권고 R2    출처 S2 · 강도 K2 · 적용 상황 T2 · 대체약 정보 없음
```

## GitHub 작업 방식

- 최신 `origin/main`에서 역할 브랜치를 만들거나 기존 역할 브랜치를 이어 쓴다. 담당 파일과 그 역할의 테스트를 같은 브랜치에 커밋한다. 기본 브랜치를 대상으로 PR을 열고 기존 PR이 있으면 갱신한다.
- 팀원이 역할별로 바로 확인할 수 있도록 `python -m unittest discover -s tests -p "test_a_*.py"` 형식을 쓴다. B·C는 각각 `test_b_*.py`, `test_c_*.py`다. PR에는 실행한 명령, 예제 키 하나의 결과, 미확인 데이터가 있으면 그 범위를 남긴다. 네트워크 또는 API 인증키를 사용할 수 없는 환경에서도 오프라인 예제로 코드를 검증하고, 실제 조회가 필요한 항목을 구체적으로 기록한다.
- 공통 헤더·키·출력의 의미를 변경할 때는 이 문서에 변경안과 영향을 먼저 기록해 세 역할이 같은 규칙을 사용하게 한다. 세 PR을 합친 뒤 A가 전체 테스트를 실행하고, 실제 API로 생성한 B·C 표와 공개 report.json 한 건으로 통합 출력을 확인한다.


## 번호 메뉴

인수 없이 실행하는 `python main.py`는 결과 JSON 또는 Docker VCF 분석을 번호로 선택합니다. 질환은 영문 알파벳 구간 또는 한글·영문·ID로 찾고, 연결된 모든 약물의 권고를 질환 화면에서 비교합니다. 국내 제품 연결이 미확정인 약도 포함합니다. 제품과 참고문헌은 각각 상세 화면에 표시합니다. 기존 `--report` 실행은 전체 상세 출력에 사용합니다. 한글 표시명·검색 동의어는 `data/disease_names_ko.csv`에서 질환 ID를 기준으로 관리합니다.

결과 메뉴 1은 개인 보고서에 실린 약물을 질환 매핑과 무관하게 검토하고, 2는 질환별로 조회합니다. `data/recommendations_ko.json`은 전체 원문을 키로 사용합니다. 각 항목의 `ko`는 번역, `actions`는 해당 약물에 명시된 조치 목록, `condition`은 해당 조치의 조건이나 대상을 설명하는 문구입니다. 빈 목록은 이 보기에서 표시할 조치가 없다는 뜻이고, null 또는 미등록 원문은 추가 확인 대상으로 둡니다. 권고 강도, 대체약 플래그, 대사형만으로 조치를 추정하지 않습니다.
