# 공DB 개발 지침

저장소에서 `A 시작해`, `B 시작해`, `C 시작해`를 받으면 아래 표의 해당 역할을 수행한다. 짧은 명령 하나에 구현, 예제 실행, 검증, 역할 브랜치에 push, PR 열기까지 포함된다. 같은 명령을 다시 받으면 해당 브랜치와 열린 PR을 확인하고 이어서 작업한다.

| 명령 | 맡은 일 | 브랜치 | 소유 파일 |
|---|---|---|---|
| `A 시작해` | PharmCAT 읽기, 약물 목록, 질환별 출력 통합 | `feature/pharmcat-report` | `pharmcat_reader.py`, `main.py`, `data/drug_catalog.csv`, `tests/test_a_*.py` |
| `B 시작해` | RxNorm·RxClass 약물–질환 매핑 | `feature/rxclass-diseases` | `rxclass_mapping.py`, `data/drug_diseases.csv`, `tests/test_b_*.py` |
| `C 시작해` | 심평원 성분–국내 제품 매핑 | `feature/hira-products` | `hira_mapping.py`, `data/drug_products_kr.csv`, `tests/test_c_*.py` |

## 사용자가 받는 결과

사용자는 PharmCAT의 개인별 `*.report.json`을 입력하고 질환별로 묶인 약물 보고서를 받는다. `genes`에서 개인의 유전형과 표현형을, `drugs`에서 출처별 권고를 읽는다. RxClass는 왜 그 약이 해당 질환 목록에 들어갔는지 설명하고, 심평원 사전은 국내의 성분명과 제품명을 제공한다. 질환을 선택해도 약물유전체 권고에는 원래의 환자군·시술 조건이 붙는다.

**한 질환 → 약물별 한 항목 → 국내 제품 목록과 개인별 권고 목록** 순으로 출력한다. 같은 성분의 국내 제품이 세 개여도 권고는 성분 아래에 한 번만 표시한다. B·C의 표는 미리 생성하고, 개인 보고서를 읽을 때는 로컬 표를 사용한다.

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

1. 공식 약물표에서 목록을 생성하고 키가 197개로 고유한지 확인한다. `pharmcat_reader.py`에서 실제 공개 JSON의 `genes[유전자]`와 `drugs[출처][약물]`를 읽는다. 유전형 표기와 표현형 목록은 `sourceDiplotypes[].label`과 `sourceDiplotypes[].phenotypes` 등 실제 레코드에서 읽고, 해당 권고의 유전자 연결은 annotation의 `genotypes`를 따른다. 여러 유전자 또는 여러 가능한 결과를 보존한다.
2. `guidelines[].annotations[]`의 `drugRecommendation`, `classification`, `population`, `alternateDrugAvailable` 및 원래 출처·근거 링크를 보존한다. 대체약 이름은 원문에 명시된 경우만 표시한다. 보고서의 `pharmcatVersion`과 `dataVersion`을 결과에 기록한다. 빈 annotations, 명시적인 `No recommendation`, 실제 처방 권고를 구별한다. 비어 있는 값은 미상으로 두고 `false`와 구분한다.
3. `main.py`에서 두 매핑 표를 `drug_key`로 각각 묶은 뒤 개인 결과와 연결한다. 질환 관계가 없는 보고서 약물에는 ‘질환 미매핑’과 이유를, 국내 제품을 못 찾으면 ‘국내 제품 매핑 없음’과 이유를 표시한다. 입력 표 자체가 없으면 어떤 표가 필요한지 안내한다.
4. 통합 실행 형식은 `python main.py --report sample.report.json --data-dir data`로 통일한다. 테스트에서는 임시 폴더에 작은 B·C 데이터 표를 작성해 아래 예시를 검증한다. B·C의 브랜치가 합쳐지기 전에도 자신의 PR을 열 수 있다.

## B 시작해 — RxClass 질환

1. `rxclass_mapping.py`가 공통 약물 목록을 읽고 영문명으로 RxNorm 성분 RxCUI를 확인하게 한다. 복합제와 단일제의 성분 구성을 구별하고 여러 후보 중 정확한 개념을 결정할 수 없으면 `ambiguous`로 기록한다.
2. RxClass `class/byRxcui.json`에서 `relaSource=MEDRT`로 조회한다. `classType=DISEASE`이며 `rela`가 `may_treat` 또는 `may_prevent`인 결과를 사용한다. `classId`와 `className`을 보존하고 두 관계를 구별한다. 해당 관계는 ‘RxClass 관련 질환’으로 표시한다. [RxNorm 이름 조회](https://lhncbc.nlm.nih.gov/RxNav/APIs/api-RxNorm.findRxcuiByString.html) · [RxClass 관계 조회](https://lhncbc.nlm.nih.gov/RxNav/APIs/api-RxClass.getClassByRxNormDrugId.html)
3. `python rxclass_mapping.py --catalog data/drug_catalog.csv --out-dir data`로 결과를 다시 생성할 수 있게 한다. 정상 조회, 관계 0개, 통신 실패를 오프라인 응답 예시로 각각 확인한다. 실제 조회한 목록에는 조회일과 상태별 약물 수를 PR에 함께 기록한다.

## C 시작해 — 심평원 국내 제품

1. 심평원 약가마스터 중 아래 두 원자료의 실제 헤더와 기준일을 확인한다. 의약품주성분의 `일반명코드`와 의약품표준코드의 `일반명코드(성분명코드)`를 연결한다. `product_code`에는 `제품코드(개정후)`, `product_name_ko`에는 `한글상품명`을 사용한다. 선행 0을 포함한 코드를 문자열로 다룬다. [의약품주성분](https://www.data.go.kr/data/15067461/fileData.do) · [의약품표준코드](https://www.data.go.kr/data/15067462/fileData.do)
2. 성분·염·복합제 구성을 확인해 PharmCAT 항목과 연결한다. 근거 있는 별칭은 출처와 함께 관리한다. `ingredient_ko`는 확인된 한글 성분명을 입력하고 자료에서 확인되지 않으면 빈칸으로 둔다. 제품명에서 성분명을 추정하지 않는다. 같은 제품코드의 여러 포장 행은 묶고 다른 함량·제형의 제품코드는 유지한다. 누적 약가마스터의 매칭 결과에는 자료 기준일을 명시하고, 현재 급여 여부를 표시하려면 해당 기준일의 급여목록에서 별도로 확인한다.
3. `python hira_mapping.py --catalog data/drug_catalog.csv --ingredients ingredients.csv --products products.csv --out-dir data`로 재생성할 수 있게 한다. 두 입력 경로는 내려받은 원자료로 바꿀 수 있어야 한다. 오프라인 예제로 일대다 제품, 중복 포장, 미매칭·모호한 성분을 확인한다. PR에 사용한 원자료 기준일, 상태별 약물 수와 한글 성분명 누락 수를 기록한다.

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
- 팀원이 역할별로 바로 확인할 수 있도록 `python -m unittest discover -s tests -p "test_a_*.py"` 형식을 쓴다. B·C는 각각 `test_b_*.py`, `test_c_*.py`다. PR에는 실행한 명령, 예제 키 하나의 결과, 미확인 데이터가 있으면 그 범위를 남긴다. API나 원본 다운로드에 접근할 수 없는 환경에서도 오프라인 예제로 코드를 검증하고, 실제 조회가 필요한 항목을 구체적으로 기록한다.
- 공통 헤더·키·출력의 의미를 변경할 때는 이 문서에 변경안과 영향을 먼저 기록해 세 역할이 같은 규칙을 사용하게 한다. 세 PR을 합친 뒤에는 전체 테스트와 공개 report.json 한 건으로 통합 출력을 확인한다.
