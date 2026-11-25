생물학공용DB를 이용한 데이터프로세싱 파이썬 프로젝트 레포지토리입니다

각자 ai를 이 레포지토리에 연결하셔서 수정해서 push해달라고 하면 편할 것 같습니다

일단은 질병-약물 ->임상시험 집단 검색기로 맞추어 놓았으나,

세부적인 기능을 더 생각하거나 바뀌는대로 기능 class화하면 될 것 같습니다!

## 브라우저에서 실행하기

1. 저장소에 접근할 수 있는 GitHub 계정으로 로그인하고 [공DB 프로젝트의 Codespace 생성 화면](https://github.com/codespaces/new/akamanba/gongdb-project)을 엽니다.
2. 브랜치로 `main`을 선택하고 **Create codespace**를 누릅니다.
3. 브라우저에 VS Code가 열리면 아래쪽 터미널에서 다음 명령을 실행합니다. 터미널이 보이지 않으면 **Terminal → New Terminal**을 선택합니다.

   ```bash
   python main.py
   ```

4. 질환명을 묻는 메시지가 뜨면 예를 들어 `asthma`를 입력하고 Enter를 누릅니다. 이어서 약물 목록에서 번호를 고르고 나이를 입력하면 관련 임상시험 검색 결과가 표시됩니다.

`main.py`가 같은 폴더의 `search_config.py`를 자동으로 불러옵니다. 검색 결과를 확인하려면 외부 데이터베이스에 연결할 수 있어야 합니다.
