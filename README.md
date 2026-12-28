# sp100-sec

구글 시트 'S&P100 검색기'에 들어가는 데이터를 매일 자동으로 만드는 저장소.

- `data/sec.csv` — SEC 공시(XBRL)로 계산한 최근 12개월 실적·재무상태 (시트의 **공시** 탭)
- `data/est.csv` — 선행 EPS·평균 목표주가·연간 배당금 (yfinance, 시트의 **추정치** 탭)
- `data/price.csv` — 전일 종가·1년 전 종가 (yfinance 묶음 호출, 시트의 **주가** 탭)
- `tickers.txt` — 대상 종목 (시트 순서와 같음)

매일 한국 시간 오전 6시 47분에 GitHub Actions(`.github/workflows/update.yml`)가 실행됨.
바로 돌리려면 Actions 탭 → **공시·추정치 매일 갱신** → **Run workflow**.
SEC 요청에 쓰는 이메일은 저장소 Secrets의 `SEC_EMAIL`.

## v2 (구글 시트 '주식 v2')

`scripts/v2/build.py`가 매일 한국 시간 오전 7시 7분(`.github/workflows/v2.yml`)에 실행되어 `data/v2/`를 만든다.

- `sp100.csv`, `sp500.csv`, `top2000.csv` — 같은 열의 스크리닝 표(시가총액 순)
- `sector.csv` — S&P 500 기준 섹터 중앙값(5곳 미만이면 비움)
- `meta.csv` — 갱신 시각, 종목 수, 소스 상태
- `fund_cache.json`, `est_cache.json` — 다음 실행 때 새 공시가 나온 회사만 다시 받기 위한 저장분

종목 목록: S&P 500은 SPY 보유 종목, S&P 100은 위키백과(실패 시 tickers.txt), 전체는 SEC 상장사 목록(NYSE·나스닥).
시가총액 순위는 주가 × SEC 희석 주식 수.

### v2 기계적 적정가 (S&P 500, `scripts/v2/valuation.py`)
- 평가 방법: 은행·보험·리츠 P/B / 흑자 포워드 PER / 적자 EV/매출 / 흑자+매출 성장 25% 이상은 PER과 EV/매출 평균
- 비교 그룹: GICS 세부 업종(8곳 이상)과 섹터 결과의 평균. 성장·이익률(P/B는 ROE) 순위로 배수 분포에서 위치를 고름(Base 25~75%, Bear·Bull ±25%p, 15~85% 범위)
- 안전마진: 방법별 20~35% + 불확실성(Bull÷Bear) 가산. 매수 희망가 = Base × (1 − 안전마진)
- 시장 기대 성장률: 현재 EV를 정당화하는 10년 FCF 성장률(할인율 9%, 영구성장 3%)
- 회사 고유 사정(일회성 이익, 대형 투자, 소송 등)은 반영하지 않음. 리서치노트의 '내 값'이 있으면 그것을 우선
