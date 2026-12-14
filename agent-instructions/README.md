# 팀 개발 및 자료 갱신

저장소 루트에서 작업합니다. AI에 `agent-instructions/AGENTS.md를 읽고 A 시작해`처럼 담당 역할을 지정합니다. [역할별 지침](AGENTS.md)에 공통 파일 형식과 검증 기준이 있습니다.

## GitHub에서 공개 VCF로 PharmCAT 실행

팀원은 [PharmCAT example 워크플로](https://github.com/akamanba/gongdb-project/actions/workflows/pharmcat-example.yml)에서 **Run workflow**를 누르고 `main`을 선택해 실행할 수 있습니다. GitHub의 임시 Linux 서버가 공식 PharmCAT 3.4.0 Docker 이미지로 공개 예제 VCF를 분석합니다. 개인 PC에 Docker를 설치하거나 국내 제품 API 키를 준비할 필요가 없습니다.

실행이 끝나면 해당 실행 페이지의 **Artifacts → pharmcat-example-report**에서 ZIP을 받습니다. 압축을 풀면 `*.report.json`이 들어 있습니다. 결과 다운로드 기간은 7일입니다. 질환별 국내 약물 보고서를 만들 때 이 JSON을 아래 `main.py --report` 입력으로 사용합니다.

## 매핑 자료 갱신

1. C의 수집 환경에 공공데이터포털에서 활용 승인된 키를 `HIRA_SERVICE_KEY`, `MFDS_SERVICE_KEY`로 설정합니다. 국내 의약품 원자료는 프로그램이 API로 가져옵니다.
2. 아래 첫 세 명령은 지원 약물 목록과 매핑 표를 생성·갱신합니다. B와 C는 첫 명령이 생성한 동일한 목록을 사용합니다.
3. 매핑 표가 준비되면 개인 보고서마다 마지막 명령만 실행합니다. 개인별 권고는 PharmCAT이 생성한 JSON에서 읽습니다.

```bash
python pharmcat_reader.py --build-catalog --out-dir data
python rxclass_mapping.py --catalog data/drug_catalog.csv --out-dir data
python hira_mapping.py --catalog data/drug_catalog.csv --out-dir data
python main.py --report examples/NA18526.preprocessed.report.json --data-dir data
```


## 변이 참고 자료

팀의 공개 자료 갱신 명령은 `python refresh_variants.py`입니다. CPIC 위치·대립유전자 빈도, UCSC hg38 밴드, NCBI 유전자 요약을 모아 `data/variant_reference.json`을 한 번에 교체합니다. 실패하면 이전 파일을 보존합니다. 한국어 설명과 근거 링크는 `data/gene_notes_ko.csv`에서 관리합니다. 보고서에 새 유전자가 들어오면 관찰된 위치는 표시되고, 참조 설명·빈도는 추가될 때까지 자료 없음으로 표시됩니다.

화면은 기준 염기와 다른 염기서열을 판독한 위치만 셉니다. 일부만 읽힌 위치에도 대체 염기가 있으면 ‘일부 판독’으로 표시합니다. 외부 판정에 개별 위치가 없거나 기준 염기가 없으면 변이 수에 포함하지 않습니다. 빈도는 보고서에서 판정한 이름별 대립유전자 빈도입니다. 건강인·환자 등 연구 대상이 다를 수 있어 한국인 값을 임의로 합산하지 않습니다. 단백질 표기는 기준 유전체·염색체·염기 치환까지 일치하는 CPIC 레코드가 있을 때 표시합니다.

## 오프라인 테스트

```bash
python -m unittest discover -s tests
```
