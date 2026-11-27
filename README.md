# 증권사 취업 도우미

증권사 취업 준비를 돕는 로컬 Windows 앱. 공고 수집, 자료 정리, 자소서 15인 모의 심사, 회사 양식 채우기까지 내 PC에서.

## 개발

```bash
python -m venv .venv && .venv\Scripts\activate   # Windows
pip install -e ".[dev]"
python -m app.main      # 브라우저가 자동으로 열려요
python -m pytest -q
```

데이터는 `%LOCALAPPDATA%\SecuritiesJobHelper` 에 저장돼요. 다른 곳을 쓰려면 `SJH_DATA_DIR` 를 지정하세요.
