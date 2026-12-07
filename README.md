# 공DB 프로젝트 · 질환별 약물유전체 보고서

PharmCAT `report.json`의 개인별 유전형·표현형과 약물 권고를 RxClass 관련 질환으로 묶고, 심평원·식약처 OpenAPI에서 확인한 한글 성분명과 국내 제품명을 함께 보여주는 Python 프로젝트입니다. 권고마다 출처, 강도, 적용 상황과 대체약 정보를 보존합니다.

## 번호로 실행하기

저장소 폴더에서 `python main.py`를 실행합니다. 분석할 VCF(`.vcf`, `.vcf.gz`)나 PharmCAT 결과(`*.report.json`)를 저장소 폴더 또는 하위 폴더에 두면 번호 목록에 표시됩니다. VCF 모드에는 공식 예제 다운로드도 있습니다. VCF 분석은 Docker와 PharmCAT 3.4.0을 사용하고 결과는 매번 새 `demo/runs/` 하위 폴더에 저장합니다. 기존 JSON을 열 때는 Docker와 API 키가 필요하지 않습니다.

1. 기존 JSON 또는 VCF 분석을 선택하고 파일 번호를 입력합니다.
2. 결과 보기에서 `1`을 고르면 보고서 전체의 주의·조정 권고를 봅니다. 각 약물의 조치와 적용 조건, 출처를 확인하고 약물 번호로 전체 권고를 펼칩니다. 질환·국내 제품 연결이 없는 약도 포함합니다. 미분류 문구나 불완전한 결과는 ‘추가 확인 필요’로 표시합니다.
3. 결과 보기에서 `2`를 고르면 질환의 영문 알파벳 구간을 고르거나 한글·영문·ID 일부를 검색합니다. `우울`처럼 여러 질환이 나오면 한글명·영문명·ID를 보고 번호를 고릅니다.
4. 질환의 약물별 권고를 한 화면에서 비교합니다. 국내 성분명이 확인된 약은 한글·영문 이름을 함께 표시합니다. ‘내 유전자 결과’에서 유전형·표현형을, ‘적용 상황별 약물 권고’에서 출처별 적용 대상과 권고 강도를 확인합니다. 등록된 권고는 전체 문장이 일치할 때 한국어로 표시하고 새 문구는 영문 전체를 표시합니다. 상세 메뉴에서 `1`은 영문 권고·근거·참고문헌, `2`는 국내 제품 목록입니다. 원하는 약물을 번호로 고르세요. 각 메뉴에서 0은 화면에 표시된 이전 단계 또는 종료입니다.

`data/disease_names_ko.csv`는 현재 B의 304개 질환 ID에 붙인 프로젝트용 한글 표시명과 일부 검색 동의어입니다. 영문 원명과 원래 ID를 함께 표시합니다. 새 ID에 번역이 없으면 영문명·ID로 검색할 수 있습니다. 기존 명령형 실행도 지원합니다. 예를 들어 `python main.py --report demo/pharmcat.example.report.json --disease 고콜레스테롤혈증`으로 전체 상세 텍스트를 출력합니다.

## 팀원 시작 방법

이 저장소를 개발 도구에서 열고 AI에게 아래에서 **자기 역할 한 줄만** 입력하세요. 브라우저에서도 [GitHub Codespaces](https://github.com/codespaces/new/akamanba/gongdb-project)로 열 수 있습니다.

| AI에 입력 | 담당 |
|---|---|
| `A 시작해` | 공식 약물 목록을 자동 생성하고 PharmCAT JSON을 읽어 국내 제품·권고를 질환별로 출력 |
| `B 시작해` | RxNorm·RxClass API로 치료·예방 관련 질환 연결 |
| `C 시작해` | 심평원·식약처 OpenAPI로 한글 성분명과 국내 제품 연결 |

역할별 담당 파일, 공통 CSV 헤더, 공개 샘플과 완성 예시는 [AGENT.md](./AGENT.md)에 있습니다. 저장소 지침을 자동으로 읽지 않는 AI에는 새 대화의 첫 메시지에 `루트 AGENT.md를 읽고 A 시작해`처럼 말하면 됩니다.

각자 역할 브랜치에 push하고 `main`으로 Pull Request를 엽니다.

## GitHub에서 공개 VCF로 PharmCAT 실행

팀원은 [PharmCAT example 워크플로](https://github.com/akamanba/gongdb-project/actions/workflows/pharmcat-example.yml)에서 **Run workflow**를 누르고 `main`을 선택해 실행할 수 있습니다. GitHub의 임시 Linux 서버가 공식 PharmCAT 3.4.0 Docker 이미지로 공개 예제 VCF를 분석합니다. 개인 PC에 Docker를 설치하거나 국내 제품 API 키를 준비할 필요가 없습니다.

실행이 끝나면 해당 실행 페이지의 **Artifacts → pharmcat-example-report**에서 ZIP을 받습니다. 압축을 풀면 `*.report.json`이 들어 있습니다. 결과 다운로드 기간은 7일입니다. 질환별 국내 약물 보고서를 만들 때 이 JSON을 아래 `main.py --report` 입력으로 사용합니다.

## 모듈 구현 후 실행 순서

1. C의 수집 환경에 공공데이터포털에서 활용 승인된 키를 `HIRA_SERVICE_KEY`, `MFDS_SERVICE_KEY`로 설정합니다. 국내 의약품 원자료는 프로그램이 API로 가져옵니다.
2. 아래 첫 세 명령은 지원 약물 목록과 매핑 표를 생성·갱신합니다. B와 C는 첫 명령이 생성한 동일한 목록을 사용합니다.
3. 매핑 표가 준비되면 개인 보고서마다 마지막 명령만 실행합니다. 개인별 권고는 PharmCAT이 생성한 JSON에서 읽습니다.

```bash
python pharmcat_reader.py --build-catalog --out-dir data
python rxclass_mapping.py --catalog data/drug_catalog.csv --out-dir data
python hira_mapping.py --catalog data/drug_catalog.csv --out-dir data
python main.py --report sample.report.json --data-dir data
```
