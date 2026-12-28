"""주식 v2: S&P 100 / S&P 500 / 미국 상장사 시가총액 상위 2,000개 스크리닝 데이터.

매일 GitHub Actions에서 실행되어 data/v2/ 아래 CSV를 만든다. 구글 시트는 IMPORTDATA로 읽기만 한다.
  sp100.csv, sp500.csv, top2000.csv  같은 열 구성의 스크리닝 표 (시가총액 순)
  sector.csv                         S&P 500 기준 섹터별 중앙값
  meta.csv                           갱신 시각·종목 수·소스 상태

자료 출처
  종목 목록   S&P 500: SPY 보유 종목(State Street, 매일), S&P 100: 위키백과(실패 시 v1 목록)
              전체 상장사: SEC company_tickers_exchange (NYSE·나스닥)
  섹터        S&P 500은 GICS(위키백과), 그 밖은 SEC 산업분류(SIC)로 추정
  순위용 주식 수  SEC XBRL frames(희석 가중평균 주식 수, 최근 분기)
  실적·재무   SEC XBRL companyfacts (v1과 같은 계산: sec_core.build_row)
              새 10-K·10-Q가 나온 회사만 다시 받음(EDGAR 일별 색인으로 확인)
  주가        yfinance 묶음 호출 (분할만 반영한 종가)
  추정치      yfinance(S&P 500만): 선행 EPS, 평균 목표주가, 배당금
"""
import csv, io, json, os, re, sys, time, datetime as dt
from pathlib import Path
from statistics import median

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sec_core as sc  # noqa: E402
import valuation  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'data' / 'v2'
EMAIL = os.environ.get('SEC_EMAIL') or 'contact@example.com'
BROWSER = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'}
TOP_N = 2000
CACHE_VERSION = 5          # 계산 방식을 바꾸면 올림 → 다음 실행에서 모든 회사 실적을 다시 받음
FUND_BUDGET_MIN = float(os.environ.get('FUND_BUDGET_MIN', '110'))   # 실적 수집에 쓸 최대 시간(분)
START = time.time()
KST = dt.timezone(dt.timedelta(hours=9))

GICS_KO = {'Information Technology': 'IT', 'Communication Services': '통신', 'Consumer Discretionary': '경기소비',
           'Consumer Staples': '필수소비', 'Health Care': '헬스', 'Financials': '금융', 'Energy': '에너지',
           'Industrials': '산업재', 'Materials': '소재', 'Utilities': '유틸', 'Real Estate': '부동산'}
FIN = ('은행', '보험')
EXCHANGES = ('NYSE', 'Nasdaq')


def log(*a):
    print(f'[{(time.time() - START) / 60:5.1f}분]', *a, flush=True)


def norm(t):
    return str(t).strip().upper().replace('.', '-').replace('/', '-')


def num(x):
    try:
        v = float(x)
        return v if v == v else None   # NaN 제외
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 섹터(SIC → 11개 섹터 추정)
SIC_RULES = [  # (시작, 끝, 섹터) 앞에 있는 규칙이 우선
    (1311, 1389, '에너지'), (2830, 2836, '헬스'), (2840, 2844, '필수소비'), (2900, 2999, '에너지'),
    (3570, 3579, 'IT'), (3630, 3639, '경기소비'), (3651, 3652, '경기소비'), (3660, 3679, 'IT'),
    (3711, 3716, '경기소비'), (3812, 3812, '산업재'), (3820, 3829, 'IT'), (3841, 3851, '헬스'),
    (4812, 4899, '통신'), (4900, 4949, '유틸'), (5122, 5122, '헬스'), (5140, 5149, '필수소비'),
    (5331, 5331, '필수소비'), (5400, 5499, '필수소비'), (5912, 5912, '필수소비'), (6500, 6599, '부동산'),
    (6798, 6798, '부동산'), (7310, 7319, '통신'), (7370, 7379, 'IT'), (7812, 7841, '통신'), (8731, 8731, '헬스'),
    (100, 999, '필수소비'), (1000, 1099, '소재'), (1400, 1499, '소재'), (1500, 1799, '산업재'),
    (2000, 2199, '필수소비'), (2200, 2399, '경기소비'), (2400, 2499, '소재'), (2500, 2599, '경기소비'),
    (2600, 2699, '소재'), (2700, 2799, '통신'), (2800, 2899, '소재'), (3000, 3199, '경기소비'),
    (3200, 3399, '소재'), (3400, 3699, '산업재'), (3700, 3799, '산업재'), (3800, 3899, 'IT'),
    (3900, 3999, '경기소비'), (4000, 4799, '산업재'), (4950, 4999, '산업재'), (5000, 5199, '산업재'),
    (5200, 5999, '경기소비'), (6000, 6499, '금융'), (6700, 6799, '금융'), (7000, 7299, '경기소비'),
    (7300, 7399, '산업재'), (7800, 7999, '경기소비'), (8000, 8099, '헬스'), (8200, 8299, '경기소비'),
    (8700, 8799, '산업재'),
]


# SIC가 실제 사업과 크게 다른 회사(예: 비트코인 채굴에서 AI 데이터센터로 바뀐 회사)
SECTOR_OVERRIDE = {'IREN': 'IT', 'CIFR': 'IT', 'WULF': 'IT', 'CORZ': 'IT', 'HUT': 'IT',
                   'MARA': 'IT', 'RIOT': 'IT', 'CLSK': 'IT', 'APLD': 'IT', 'BTDR': 'IT'}


def sic_sector(sic, name=''):
    code = num(sic)
    if code is None:
        # SIC가 없는 회사는 대부분 사업개발회사(BDC)·대출 펀드
        return '금융' if re.search(r'Capital|Lending|BDC|Credit|Finance|Income Fund', str(name), re.I) else '기타'
    for a, b, s in SIC_RULES:
        if a <= code <= b:
            return s
    return '기타'


def short_name(n):
    n = str(n or '').strip()
    if n.isupper():
        n = n.title()
    n = re.sub(r',?\s+(Inc\.?|Incorporated|Corp\.?|Corporation|Co\.?|Company|Ltd\.?|Limited|plc|PLC|N\.?V\.?|S\.?A\.?|Holdings?,? Inc\.?|Group,? Inc\.?)$', '', n)
    n = re.sub(r',?\s+(Inc\.?|Corp\.?|Ltd\.?)$', '', n)
    return n.strip(' ,')


# ---------------------------------------------------------------- 종목 목록
def spy_holdings():
    import openpyxl
    url = 'https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spy.xlsx'
    r = requests.get(url, headers=BROWSER, timeout=60)
    r.raise_for_status()
    ws = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True).active
    out, started, asof = {}, False, ''
    for row in ws.iter_rows(values_only=True):
        if row and row[0] == 'Holdings:':
            asof = str(row[1])
        if row and row[0] == 'Name' and row[1] == 'Ticker':
            started = True
            continue
        if not started:
            continue
        if not row or not row[1] or row[1] in ('-', 'CASH_USD') or num(row[4]) is None:
            if started and out and not (row and row[0]):
                break
            continue
        t = norm(row[1])
        if not re.match(r'^[A-Z][A-Z0-9-]{0,6}$', t):
            continue
        out[t] = {'name': row[0], 'weight': num(row[4])}
    return out, asof


def wiki_table(url, ticker_col='Symbol'):
    import pandas as pd
    html = requests.get(url, headers=BROWSER, timeout=60).text
    for df in pd.read_html(io.StringIO(html)):
        if ticker_col in df.columns:
            return df
    raise RuntimeError('위키 표 없음 ' + url)


def sec_universe(s):
    j = sc.fetch_json(s, 'https://www.sec.gov/files/company_tickers_exchange.json')
    rows = []
    for cik, name, ticker, ex in j['data']:
        if ex in EXCHANGES and ticker:
            rows.append({'cik': int(cik), 'name': name, 'ticker': norm(ticker), 'exchange': ex})
    return rows


def last_quarters(n=2):
    """끝난 지 45일 넘은 최근 달력 분기 n개 (예: CY2026Q3)."""
    d = dt.date.today() - dt.timedelta(days=45)
    q = (d.month - 1) // 3 + 1
    y = d.year
    end_month = q * 3
    if dt.date(y, end_month, 28) > d:   # 아직 안 끝난 분기면 한 분기 전으로
        q -= 1
        if q == 0:
            q, y = 4, y - 1
    out = []
    for _ in range(n):
        out.append(f'CY{y}Q{q}')
        q -= 1
        if q == 0:
            q, y = 4, y - 1
    return out


def frame_shares(s):
    shares = {}
    # 오래된 분기·대체 태그부터 넣고, 최근 분기의 희석 주식 수로 덮어씀
    for period in reversed(last_quarters(2)):
        for tag in ('WeightedAverageNumberOfShareOutstandingBasicAndDiluted',
                    'WeightedAverageNumberOfDilutedSharesOutstanding'):
            try:
                j = sc.fetch_json(s, f'https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/shares/{period}.json')
            except Exception as e:
                log('frames 실패', period, tag, e)
                continue
            for d in j['data']:
                shares[int(d['cik'])] = d['val']
            log('frames', period, tag[:40], len(j['data']))
            time.sleep(0.15)
    return shares


# ---------------------------------------------------------------- 주가
def download_prices(tickers):
    import yfinance as yf
    res = {}
    for i in range(0, len(tickers), 400):
        chunk = tickers[i:i + 400]
        try:
            data = yf.download(chunk, period='400d', interval='1d', auto_adjust=False, actions=True,
                               progress=False, threads=True, group_by='column')
            close = data['Close']
            splits = data['Stock Splits'] if 'Stock Splits' in data.columns.get_level_values(0) else None
        except Exception as e:
            log('주가 묶음 실패', i, e)
            continue
        for t in chunk:
            try:
                srs = close[t].dropna() if len(chunk) > 1 else close.dropna()
            except KeyError:
                continue
            if len(srs) < 2:
                continue
            last_d = srs.index[-1].date()
            year = srs[srs.index.date > last_d - dt.timedelta(days=365)]
            past = srs[srs.index.date <= last_d - dt.timedelta(days=365)]
            sp = []
            if splits is not None and t in splits:
                ss = splits[t].dropna()
                # 1.5배 미만은 분사(스핀오프) 가격 조정이 분할로 잡힌 경우가 많아서 뺌
                sp = [(d.date().isoformat(), float(v)) for d, v in ss[ss > 0].items() if v >= 1.5 or v <= 1 / 1.5]
            res[t] = {'p': float(srs.iloc[-1]), 'date': last_d.isoformat(), 'prev': float(srs.iloc[-2]),
                      'y1': float(past.iloc[-1]) if len(past) else None, 'hi': float(year.max()), 'splits': sp}
        log('주가', i + len(chunk), '/', len(tickers), '받음', len(res))
    return res


# ---------------------------------------------------------------- 실적 (새 공시만 다시 받음)
def recent_filers(s, days_back=10):
    """EDGAR 일별 색인에서 최근 days_back일 동안 10-K·10-Q를 낸 CIK."""
    ciks = set()
    today = dt.date.today()
    for k in range(days_back):
        d = today - dt.timedelta(days=k)
        if d.weekday() >= 5:
            continue
        url = f'https://www.sec.gov/Archives/edgar/daily-index/{d.year}/QTR{(d.month - 1) // 3 + 1}/form.{d:%Y%m%d}.idx'
        try:
            r = s.get(url, timeout=30)
        except Exception:
            continue
        if r.status_code != 200:
            continue
        for line in r.text.splitlines():
            m = re.match(r'^(10-[KQ](?:/A)?|10-KT)\s+.*?\s(\d{3,10})\s+\d{4}-?\d{2}-?\d{2}\s', line)
            if m:
                ciks.add(int(m.group(2)))
        time.sleep(0.15)
    return ciks


def refresh_fundamentals(s, members, cache, prices):
    fresh = recent_filers(s)
    today = dt.date.today().isoformat()
    todo = []
    for m in members:
        c = cache.get(str(m['cik']))
        if not c or c.get('v') != CACHE_VERSION:
            todo.append((0, m))                          # 처음 보는 회사
        elif m['cik'] in fresh and c.get('checked', '') < today:
            todo.append((1, m))                          # 최근 새 공시
        elif c.get('checked', '') < today and (c.get('row') or ['', '', ''])[2] < (dt.date.today() - dt.timedelta(days=150)).isoformat():
            todo.append((1, m))                          # 최근 분기가 너무 오래됨 → 태그 보강 후 다시 확인
        elif c.get('checked', '') < (dt.date.today() - dt.timedelta(days=45)).isoformat():
            todo.append((2, m))                          # 45일 넘게 확인 안 함(안전장치)
    todo.sort(key=lambda x: (x[0], x[1]['rank']))
    log('실적 다시 받을 회사', len(todo), '(새 공시', sum(1 for t in todo if t[0] == 1), ')')
    done = 0
    for _, m in todo:
        if (time.time() - START) / 60 > FUND_BUDGET_MIN:
            log('시간 한도 도달, 나머지는 다음 실행에서', len(todo) - done)
            break
        t, cik = m['ticker'], m['cik']
        try:
            facts = sc.fetch_json(s, f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json')
            for old in sc.PREDECESSOR_CIK.get(t, []):
                facts = sc.merge_facts(facts, sc.fetch_json(s, f'https://data.sec.gov/api/xbrl/companyfacts/CIK{old:010d}.json'))
            sic = (cache.get(str(cik)) or {}).get('sic', '')
            if not sic:
                try:
                    sic = sc.fetch_json(s, f'https://data.sec.gov/submissions/CIK{cik:010d}.json').get('sic', '')
                except Exception:
                    sic = ''
            recent = bool((prices.get(t) or {}).get('splits'))
            row = sc.build_row(t, cik, facts, sic, recent_split=recent)
            if sc.PREDECESSOR_CIK.get(t):
                row[19] = '; '.join(x for x in [row[19], '이전 CIK 합산'] if x)
        except Exception as e:
            row = sc.blank_row(t, f'오류: {e}'[:120])
            sic = (cache.get(str(cik)) or {}).get('sic', '')
        cache[str(cik)] = {'row': row, 'sic': sic, 'checked': today, 'v': CACHE_VERSION}
        done += 1
        if done % 100 == 0:
            log('실적', done, '/', len(todo))
        time.sleep(0.12)
    return cache


# ---------------------------------------------------------------- 추정치 (S&P 500만)
def refresh_estimates(tickers, cache):
    import yfinance as yf
    fails = 0
    today = dt.date.today().isoformat()
    for t in tickers:
        if cache.get(t, {}).get('date') == today and 'marketCap' in cache.get(t, {}):
            continue
        try:
            i = yf.Ticker(t).info or {}
            if not i:
                raise RuntimeError('빈 응답')
            cache[t] = {k: i.get(k) for k in ('forwardEps', 'targetMeanPrice', 'numberOfAnalystOpinions',
                                              'dividendRate', 'trailingAnnualDividendRate', 'trailingEps',
                                              'marketCap', 'currentPrice')}
            cache[t]['date'] = today
            fails = 0
        except Exception as e:
            fails += 1
            if fails >= 5:
                log('야후 연속 실패, 추정치는 이전 값 유지', e)
                break
        time.sleep(0.4)
    return cache


# ---------------------------------------------------------------- 표 계산
COLS = ['순위', '티커', '회사', '섹터', '전일 종가', '1일 등락', '시가총액($십억)',
        # 질적 지표: 얼마나 좋은 회사인가
        'ROE', '섹터 대비 ROE', '영업이익률', '순이익률', '현금전환율', '부채/자본', '순현금($십억)', '순현금/시총',
        # 성장
        '매출 성장(분기)', '추정/공시 EPS', '주식 수 1년 증감',
        # 가격 멀티플: 얼마나 싼가
        'PER', '섹터 대비 PER', '포워드 PER', 'P/S', 'P/B', 'P/FCF', 'EV/매출', 'EV/FCF',
        # 기계적 적정가 (S&P 500만, valuation.py)
        '평가 방법', 'Bear 적정가', 'Base 적정가', 'Bull 적정가', 'Base 대비 상승여력', '안전마진',
        '매수 희망가', '희망가까지', '시장 기대 성장률', '비교 그룹', '비교 수',
        # 기대·주가
        '목표주가', '목표가 괴리율', '배당수익률', '1년 수익률', '52주 고점 대비',
        '공시 기준', '공시일', '확인', '메모', '섹터 기준', '금융 구분', 'S&P100', 'S&P500', '종가 날짜']


def div(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def compute(m, fund, px, est):
    F = lambda i: num(fund[i]) if fund and i < len(fund) else None
    p = px.get('p') if px else None
    memo = [fund[19]] if fund and fund[19] else []
    cls = fund[22] if fund and len(fund) > 22 else ''
    fin = cls in FIN
    shares = F(11) or m.get('frame_shares')
    filed = fund[4] if fund and len(fund) > 4 and fund[4] else ''
    later = [r for d, r in (px.get('splits') or [] if px else []) if filed and d > filed]
    split_adj = 1.0
    for r_ in later:
        split_adj *= r_
    if split_adj != 1.0 and shares:
        shares = shares * split_adj                                 # 공시 이후 분할: 주식 수·주당 값 보정
        memo.append(f'공시 이후 분할 반영(×{split_adj:g})')
    mcap = p * shares if p and shares else None                       # 달러
    per_override = False
    ymc, ypx = num(est.get('marketCap')), num(est.get('currentPrice'))
    if ymc and p:
        ymc = ymc * (p / ypx if ypx else 1)
        if mcap is None:
            mcap = ymc                                                # 공시에 주식 수가 없으면 야후 시가총액
            memo.append('시가총액은 야후 값')
        elif not 0.5 <= mcap / ymc <= 2:
            mcap, per_override = ymc, True                            # ADR 비율·주식 종류 문제로 2배 넘게 다르면
            memo.append('시가총액은 야후 값(공시 주식 수와 차이 큼)')
    eps = F(8)
    if eps is not None and split_adj != 1.0:
        eps = eps / split_adj
    if eps is None and est.get('trailingEps') is not None:
        eps = num(est['trailingEps'])
        if eps is not None:
            memo.append('EPS는 야후 값')
    rev, op, ni, eq = F(5), F(6), F(7), F(13)
    cash, debt, ocf, capex = F(14), F(15), F(16), F(17)
    fcf = ocf - (capex or 0) if ocf is not None else None
    netcash = cash - debt if cash is not None and debt is not None and not fin else None
    ev = mcap - netcash if mcap and netcash is not None else None
    dps = F(20) / split_adj if F(20) is not None else None
    y_rate = num(est.get('dividendRate'))
    check = ''
    ref = dps or num(est.get('trailingAnnualDividendRate'))
    if y_rate and ref and (y_rate / ref > 2 or y_rate / ref < 0.5):
        check = '배당 확인'
    d_ps = dps if dps and dps > 0 else y_rate
    fwd = num(est.get('forwardEps'))
    tgt = num(est.get('targetMeanPrice'))
    if fund and fund[2] and fund[2] < (dt.date.today() - dt.timedelta(days=150)).isoformat():
        memo.append(f'최근 분기 실적이 오래됨({fund[2]})')
    warn = any(k in ' '.join(memo) for k in ('분할', '단위', '이전 CIK', 'EPS는 야후', '표지 값', '차이 큼', '오래됨')) or bool(check)
    if check:
        memo.append(check)
    return {
        '전일 종가': p, '1일 등락': div(p, px.get('prev')) - 1 if px and px.get('prev') else None,
        '시가총액($십억)': mcap / 1e9 if mcap else None,
        'PER': (div(mcap, F(7)) if F(7) and F(7) > 0 else None) if per_override else (div(p, eps) if eps and eps > 0 else None),
        '포워드 PER': div(p, fwd) if fwd and fwd > 0 else None,
        'P/S': div(mcap, rev) if rev and rev > 0 else None,
        'P/B': div(mcap, eq) if eq and eq > 0 else None,
        'P/FCF': div(mcap, fcf) if fcf and fcf > 0 and not fin else None,
        'EV/매출': div(ev, rev) if ev is not None and rev and rev > 0 and not fin else None,
        'EV/FCF': div(ev, fcf) if ev is not None and fcf and fcf > 0 and not fin else None,
        '매출 성장(분기)': div(F(9), F(10)) - 1 if F(9) is not None and F(10) and F(10) > 0 else None,
        '영업이익률': div(op, rev) if op is not None and rev and rev > 0 and not fin else None,
        '순이익률': div(ni, rev) if ni is not None and rev and rev > 0 else None,
        'ROE': div(ni, eq) if ni is not None and eq and eq > 0 else None,
        # 잉여현금흐름 ÷ 순이익: 회계 이익이 실제 현금으로 얼마나 남는지. 적자·은행·보험은 비움
        '현금전환율': div(fcf, ni) if fcf is not None and ni and ni > 0 and not fin else None,
        # 애널리스트 선행 EPS(보통 조정 이익) ÷ 공시 EPS(회계 이익). 성장률이 아니라 두 기준의 차이로 읽을 것
        '추정/공시 EPS': div(fwd, eps) if fwd and fwd > 0 and eps and eps > 0 else None,
        '부채/자본': div(debt, eq) if debt is not None and eq and eq > 0 else None,
        '순현금($십억)': netcash / 1e9 if netcash is not None else None,
        '순현금/시총': div(netcash, mcap) if netcash is not None and mcap else None,
        '주식 수 1년 증감': div(F(11), F(12)) - 1 if F(11) and F(12) else None,
        '목표주가': tgt, '목표가 괴리율': div(tgt, p) - 1 if tgt and p else None,
        '배당수익률': div(d_ps, p) if d_ps and p else None,
        '1년 수익률': div(p, px.get('y1')) - 1 if px and px.get('y1') else None,
        '52주 고점 대비': div(p, px.get('hi')) - 1 if px and px.get('hi') else None,
        '공시 기준': fund[2] if fund and fund[2] else '',
        '확인': '⚠' if warn else '', '메모': '; '.join(x for x in memo if x),
        '금융 구분': cls, '종가 날짜': px.get('date', '') if px else '',
        '공시일': fund[4] if fund and len(fund) > 4 else '',
        # 적정가 계산용(표에는 안 나감)
        '_eps': eps, '_fwd': fwd, '_rev': rev, '_eq': eq, '_ni': ni, '_fcf': fcf if not fin else None,
        '_netcash': netcash, '_mcap': mcap,
    }


def fmt(v):
    if v is None:
        return ''
    if isinstance(v, float):
        return f'{v:.6g}' if abs(v) < 1e6 else f'{v:.0f}'
    return v


def write_csv(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def load_json(name, default):
    p = OUT / name
    return json.loads(p.read_text()) if p.exists() else default


def save_json(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, separators=(',', ':')))


def main():
    s = sc.make_session(EMAIL)
    status = {}

    # 1) 종목 목록
    spy, spy_asof = spy_holdings()
    status['SPY 보유 종목'] = f'{len(spy)}개 ({spy_asof})'
    log('SPY', len(spy), spy_asof)
    gics, wiki_cik, wiki_name, wiki_sub = {}, {}, {}, {}
    try:
        df = wiki_table('https://en.wikipedia.org/wiki/List_of_S%26P_500_companies')
        for _, r in df.iterrows():
            t = norm(r['Symbol'])
            gics[t] = GICS_KO.get(str(r.get('GICS Sector')), '')
            wiki_name[t] = str(r.get('Security') or '')
            wiki_sub[t] = str(r.get('GICS Sub-Industry') or '')
            if num(r.get('CIK')):
                wiki_cik[t] = int(r['CIK'])
        status['GICS 섹터'] = f'위키백과 {len(gics)}개'
    except Exception as e:
        status['GICS 섹터'] = f'실패: {e}'[:80]
    try:
        sp100 = {norm(x) for x in wiki_table('https://en.wikipedia.org/wiki/S%26P_100')['Symbol']}
        if not 95 <= len(sp100) <= 105:
            raise RuntimeError(f'{len(sp100)}개')
        status['S&P 100 목록'] = f'위키백과 {len(sp100)}개'
    except Exception as e:
        sp100 = {norm(l) for l in open(ROOT / 'tickers.txt') if l.strip()}
        status['S&P 100 목록'] = f'v1 목록 사용 ({e})'[:80]

    uni = sec_universe(s)
    by_ticker = {u['ticker']: u for u in uni}
    shares = frame_shares(s)
    log('SEC 상장사', len(uni), '주식 수 있는 회사', len(shares))

    # 회사(CIK)당 티커 1개: S&P 500 종목은 SPY 비중이 가장 큰 클래스, 나머지는 SEC 목록의 첫 티커
    pick = {}
    for t, h in sorted(spy.items(), key=lambda x: -(x[1]['weight'] or 0)):
        cik = (by_ticker.get(t) or {}).get('cik') or wiki_cik.get(t)
        if cik and cik not in pick:
            pick[cik] = {'ticker': t, 'cik': cik, 'name': wiki_name.get(t) or h['name'], 'sp500': True}
    for u in uni:
        if u['cik'] not in pick and u['cik'] in shares:
            pick[u['cik']] = {'ticker': u['ticker'], 'cik': u['cik'], 'name': u['name'], 'sp500': False}
    for m in pick.values():
        sh = shares.get(m['cik'])
        if sh and sh < 1e6:
            sh *= 1e6                       # 백만 주 단위로 잘못 적은 경우
        if sh:
            sh *= sc.PER_SHARE_DIVISOR.get(m['ticker'], 1)
        m['frame_shares'] = sh

    # 2) 주가 → 시가총액 순위
    prices = download_prices(sorted(m['ticker'] for m in pick.values()))
    status['주가'] = f'{len(prices)}/{len(pick)}개'
    fund = load_json('fund_cache.json', {})
    for m in pick.values():
        px = prices.get(m['ticker'])
        c = fund.get(str(m['cik'])) or {}
        sh = num(c['row'][11]) if c.get('v') == CACHE_VERSION and c.get('row') else None   # 지난번에 보정한 주식 수 우선
        sh = sh or m['frame_shares']
        if sh and px and c.get('row'):
            for d, r_ in px.get('splits') or []:
                if c['row'][4] and d > c['row'][4]:
                    sh *= r_
        m['mcap'] = px['p'] * sh if px and sh else 0
    trusts = {int(k) for k, v in fund.items() if str(v.get('sic')) == '6221'}   # 지난번에 신탁으로 확인된 곳
    ranked = sorted((m for m in pick.values() if m['cik'] not in trusts), key=lambda m: -m['mcap'])
    members = [m for m in ranked if m['mcap'] > 0][:TOP_N]
    keep = {m['cik'] for m in members}
    members += [m for m in ranked if m['sp500'] and m['cik'] not in keep]   # 혹시 빠진 S&P 500 종목
    for i, m in enumerate(members, 1):
        m['rank'] = i
    log('대상 종목', len(members), '2000위 시가총액 $%.2fB' % (members[min(TOP_N, len(members)) - 1]['mcap'] / 1e9))

    # 3) 실적·추정치
    fund = refresh_fundamentals(s, members, fund, prices)
    save_json('fund_cache.json', fund)
    # 추정치는 S&P 500만. 그 밖에 시가총액 $10B 이상 회사는 야후 시가총액만 받아 ADR 비율 같은 오류를 확인
    big = [m['ticker'] for m in members if not m['sp500'] and m['mcap'] > 10e9]
    est = refresh_estimates([m['ticker'] for m in members if m['sp500']] + big, load_json('est_cache.json', {}))
    log('야후 시가총액 확인 대상(S&P 500 밖)', len(big))
    save_json('est_cache.json', est)
    status['실적'] = f"{sum(1 for m in members if (fund.get(str(m['cik'])) or {}).get('row', [None]*3)[2])}/{len(members)}개"
    status['추정치'] = f"{sum(1 for m in members if m['sp500'] and m['ticker'] in est)}/{sum(1 for m in members if m['sp500'])}개"

    # 4) 표 계산 (시가총액은 공시 주식 수로 다시 계산해 순위 확정)
    rows = []
    for m in members:
        c = fund.get(str(m['cik'])) or {}
        if str(c.get('sic')) == '6221':     # 원자재·통화·코인 신탁(ETF 성격)은 회사가 아니라서 뺌
            continue
        f = c.get('row')
        e = est.get(m['ticker'], {})
        if not m['sp500']:
            e = {k: e.get(k) for k in ('marketCap', 'currentPrice')}   # S&P 500 밖은 시가총액 확인용만
        r = compute(m, f, prices.get(m['ticker']), e)
        sector = (gics.get(m['ticker']) if m['sp500'] and gics.get(m['ticker'])
                  else SECTOR_OVERRIDE.get(m['ticker']) or sic_sector(c.get('sic'), m['name']))
        r.update({'티커': m['ticker'], '회사': short_name(m['name']), '섹터': sector,
                  '섹터 기준': 'GICS' if m['sp500'] and gics.get(m['ticker']) else ('수동' if m['ticker'] in SECTOR_OVERRIDE else 'SIC 추정'),
                  'S&P100': 'Y' if m['ticker'] in sp100 else '', 'S&P500': 'Y' if m['sp500'] else '',
                  '_subind': wiki_sub.get(m['ticker'], '') if m['sp500'] else ''})
        rows.append(r)
    rows.sort(key=lambda r: -(r['시가총액($십억)'] or 0))
    for i, r in enumerate(rows, 1):
        r['순위'] = i

    # 5) 섹터 중앙값 (S&P 500 기준, 5곳 미만이면 비움)
    sec_rows, med = [], {}
    keys = ['PER', '포워드 PER', 'EV/매출', '매출 성장(분기)', '영업이익률', 'ROE', '현금전환율']
    for sector in sorted({r['섹터'] for r in rows if r['S&P500'] and r['섹터']}):
        grp = [r for r in rows if r['S&P500'] and r['섹터'] == sector]
        line = [sector, len(grp)]
        for k in keys:
            vals = [r[k] for r in grp if r[k] is not None]
            v = median(vals) if len(vals) >= 5 else None
            med[(sector, k)] = v
            line += [fmt(v), len(vals)]
        sec_rows.append(line)
    for r in rows:
        mper = med.get((r['섹터'], 'PER'))
        r['섹터 대비 PER'] = r['PER'] / mper - 1 if r['PER'] and mper else None
        mroe = med.get((r['섹터'], 'ROE'))
        r['섹터 대비 ROE'] = r['ROE'] - mroe if r['ROE'] is not None and mroe is not None else None   # %p 차이

    valuation.apply(rows)
    status['기계적 적정가'] = f"{sum(1 for r in rows if r.get('Base 적정가'))}/{sum(1 for r in rows if r['S&P500'])}개"
    table = lambda rs: [[fmt(r.get(c)) for c in COLS] for r in rs]
    write_csv(OUT / 'top2000.csv', COLS, table(rows))
    write_csv(OUT / 'sp500.csv', COLS, table([r for r in rows if r['S&P500']]))
    write_csv(OUT / 'sp100.csv', COLS, table([r for r in rows if r['S&P100']]))
    sec_head = ['섹터', 'S&P500 종목 수']
    for k in keys:
        sec_head += [k + ' 중앙값', k + ' 계산 수']
    write_csv(OUT / 'sector.csv', sec_head, sec_rows)
    status['표'] = f"top2000 {len(rows)} · S&P500 {sum(1 for r in rows if r['S&P500'])} · S&P100 {sum(1 for r in rows if r['S&P100'])}"
    status['갱신 시각'] = dt.datetime.now(KST).strftime('%Y-%m-%d %H:%M')
    write_csv(OUT / 'meta.csv', ['항목', '값'], list(status.items()))
    log('완료', status)


if __name__ == '__main__':
    main()
