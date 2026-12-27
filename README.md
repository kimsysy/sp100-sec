# sp100-sec

구글 시트 'S&P100 검색기'에 들어가는 데이터를 매일 자동으로 만드는 저장소.

- `data/sec.csv` — SEC 공시(XBRL)로 계산한 최근 12개월 실적·재무상태 (시트의 **공시** 탭)
- `data/est.csv` — 선행 EPS·평균 목표주가·연간 배당금 (yfinance, 시트의 **추정치** 탭)
- `data/price.csv` — 전일 종가·1년 전 종가 (yfinance 묶음 호출, 시트의 **주가** 탭)
- `tickers.txt` — 대상 종목 (시트 순서와 같음)

매일 한국 시간 오전 6시 47분에 GitHub Actions(`.github/workflows/update.yml`)가 실행됨.
바로 돌리려면 Actions 탭 → **공시·추정치 매일 갱신** → **Run workflow**.
SEC 요청에 쓰는 이메일은 저장소 Secrets의 `SEC_EMAIL`.
