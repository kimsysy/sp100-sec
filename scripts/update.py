"""매일 GitHub Actions에서 실행: SEC 공시와 애널리스트 추정치를 받아 data/ 아래 CSV로 저장.

- data/sec.csv : 공시 탭 (SEC XBRL companyfacts, 최근 12개월 실적·재무상태)
- data/est.csv : 추정치 탭 (yfinance: 선행 EPS, 평균 목표주가, 연간 배당금)
구글 시트는 IMPORTDATA로 이 파일들을 읽기만 함.
"""
import csv, os, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from sec_core import HEADERS, collect, now_str  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EMAIL = os.environ.get('SEC_EMAIL') or 'contact@example.com'
YF_ALIAS = {'BRK.B': 'BRK-B'}
EST_HEADERS = ['티커', '선행 EPS', '평균 목표주가', '목표가 애널리스트 수', '연간 배당금',
               '지난 12개월 배당', '갱신 시각', '메모']


def write_csv(path, header, rows):
    path.parent.mkdir(exist_ok=True)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def dividend_check(yahoo_rate, yahoo_trailing, sec_dps):
    """야후 배당금이 기준값(공시 12개월 배당, 없으면 야후 지난 12개월)과 2배 넘게 다르면 메모를 남김."""
    y, ref = num(yahoo_rate), num(sec_dps)
    src = '공시'
    if not ref:
        ref, src = num(yahoo_trailing), '야후 지난 12개월'
    if y and ref and (y / ref > 2 or y / ref < 0.5):
        return f'배당 확인 필요: 야후 {y:g} vs {src} {ref:g}'
    return ''


def estimates(tickers, sec_dps):
    import yfinance as yf
    rows = []
    for t in tickers:
        memo = ''
        try:
            i = yf.Ticker(YF_ALIAS.get(t, t)).info or {}
        except Exception as e:  # 야후가 막으면 빈 값으로 두고 시트는 이전 값(원자료)을 씀
            i, memo = {}, f'오류: {e}'[:120]
        rate, trailing = i.get('dividendRate', ''), i.get('trailingAnnualDividendRate', '')
        check = dividend_check(rate, trailing, sec_dps.get(t))
        memo = '; '.join(x for x in [memo, check] if x)
        rows.append([t, i.get('forwardEps', ''), i.get('targetMeanPrice', ''),
                     i.get('numberOfAnalystOpinions', ''), rate if rate is not None else '',
                     trailing if trailing is not None else '', now_str(), memo])
        time.sleep(0.5)
    return rows


PRICE_HEADERS = ['티커', '전일 종가', '종가 날짜', '1년 전 종가', '1년 전 날짜', '갱신 시각']


def prices(tickers):
    """주가는 yf.download 한 번으로 묶어서 받음(종목별 호출보다 빠르고 차단 위험이 적음).
    종가는 분할만 반영한 값(배당 미반영) = GOOGLEFINANCE 'close'와 같은 기준."""
    import datetime as dt
    import yfinance as yf
    ymap = {t: YF_ALIAS.get(t, t) for t in tickers}
    data = yf.download(list(ymap.values()), period='400d', interval='1d', auto_adjust=False,
                       progress=False, threads=True)
    close = data['Close']
    rows = []
    for t, y in ymap.items():
        try:
            s = close[y].dropna()
        except KeyError:
            s = None
        if s is None or s.empty:
            rows.append([t, '', '', '', '', now_str()])
            continue
        last_d = s.index[-1].date()
        past = s[s.index.date <= last_d - dt.timedelta(days=365)]
        rows.append([t, round(float(s.iloc[-1]), 4), last_d.isoformat(),
                     round(float(past.iloc[-1]), 4) if len(past) else '',
                     past.index[-1].date().isoformat() if len(past) else '', now_str()])
    return rows


def main():
    tickers = [l.strip() for l in open(ROOT / 'tickers.txt') if l.strip()]
    try:
        write_csv(ROOT / 'data' / 'price.csv', PRICE_HEADERS, prices(tickers))
    except Exception as e:   # 실패하면 이전 파일을 그대로 두고, 시트는 날짜가 오래되면 GOOGLEFINANCE로 넘어감
        print('주가 수집 실패:', e)
    sec_rows = collect(tickers, EMAIL)
    write_csv(ROOT / 'data' / 'sec.csv', HEADERS, sec_rows)
    est_rows = estimates(tickers, {r[0]: r[20] for r in sec_rows})
    write_csv(ROOT / 'data' / 'est.csv', EST_HEADERS, est_rows)
    ok = sum(1 for r in sec_rows if r[2])
    est_ok = sum(1 for r in est_rows if r[1] != '')
    print(f'공시 {ok}/{len(tickers)}, 추정치 {est_ok}/{len(tickers)}')
    if ok < len(tickers) * 0.5:
        sys.exit('공시를 절반도 못 받음 - 파일은 저장했지만 확인 필요')


if __name__ == '__main__':
    main()
