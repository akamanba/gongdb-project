# 공DB 프로젝트 · 질환별 약물유전체 보고서

PharmCAT `report.json`의 개인별 유전형·표현형과 약물 권고를 RxClass 관련 질환으로 묶고, 심평원·식약처 OpenAPI에서 확인한 한글 성분명과 국내 제품명을 함께 보여주는 Python 프로젝트입니다. 권고마다 출처, 강도, 적용 상황과 대체약 정보를 보존합니다.

## 팀원 시작 방법

이 저장소를 개발 도구에서 열고 AI에게 아래에서 **자기 역할 한 줄만** 입력하세요. 브라우저에서도 [GitHub Codespaces](https://github.com/codespaces/new/akamanba/gongdb-project)로 열 수 있습니다.

| AI에 입력 | 담당 |
|---|---|
| `A 시작해` | 공식 약물 목록을 자동 생성하고 PharmCAT JSON을 읽어 국내 제품·권고를 질환별로 출력 |
| `B 시작해` | RxNorm·RxClass API로 치료·예방 관련 질환 연결 |
| `C 시작해` | 심평원·식약처 OpenAPI로 한글 성분명과 국내 제품 연결 |

역할별 담당 파일, 공통 CSV 헤더, 공개 샘플과 완성 예시는 [AGENT.md](./AGENT.md)에 있습니다. 저장소 지침을 자동으로 읽지 않는 AI에는 새 대화의 첫 메시지에 `루트 AGENT.md를 읽고 A 시작해`처럼 말하면 됩니다.

각자 역할 브랜치에 push하고 `main`으로 Pull Request를 엽니다.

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
