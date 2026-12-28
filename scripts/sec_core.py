import re, time, json, datetime as dt
import requests

HEADERS = ['티커', 'CIK', '최근 분기말', '공시 종류', '공시일',
  'TTM 매출', 'TTM 영업이익', 'TTM 순이익', 'TTM 희석 EPS',
  '최근 분기 매출', '전년 동기 매출', '희석 주식 수(최근 분기)', '희석 주식 수(1년 전)',
  '자기자본', '현금+단기투자', '총차입금', 'TTM 영업현금흐름', 'TTM 설비투자',
  '갱신 시각', '메모', 'TTM 주당 배당', 'SIC', '금융 구분']

# 같은 항목을 회사마다 다른 태그로 공시하므로 후보를 여러 개 둠(가장 최근 기간이 있는 태그 사용)
TAGS = {
  'revenue': ['Revenues', 'RevenueFromContractWithCustomerExcludingAssessedTax',
    'RevenueFromContractWithCustomerIncludingAssessedTax', 'SalesRevenueNet',
    'RevenuesNetOfInterestExpense', 'RegulatedAndUnregulatedOperatingRevenue', 'ElectricUtilityRevenue',
    'RegulatedOperatingRevenue', 'OperatingLeasesIncomeStatementLeaseRevenue', 'RealEstateRevenueNet',
    'RevenueFromContractWithCustomerProductAndServiceExcludingAssessedTax'],
  'opInc': ['OperatingIncomeLoss'],
  'netInc': ['NetIncomeLoss', 'NetIncomeLossAvailableToCommonStockholdersBasic', 'ProfitLoss'],
  'eps': ['EarningsPerShareDiluted', 'EarningsPerShareBasicAndDiluted', 'EarningsPerShareBasic'],
  'dilShares': ['WeightedAverageNumberOfDilutedSharesOutstanding'],
  'equity': ['StockholdersEquity', 'StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest'],
  'cash': ['CashAndCashEquivalentsAtCarryingValue', 'CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents'],
  'stInv': ['ShortTermInvestments', 'MarketableSecuritiesCurrent', 'AvailableForSaleSecuritiesDebtSecuritiesCurrent'],
  'debtTotal': ['LongTermDebt', 'DebtLongtermAndShorttermCombinedAmount', 'DebtAndCapitalLeaseObligations',
    'LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities'],
  'debtNoncur': ['LongTermDebtNoncurrent', 'LongTermDebtAndCapitalLeaseObligations',
    'ConvertibleDebtNoncurrent', 'ConvertibleNotesPayable', 'ConvertibleDebt', 'SeniorNotes', 'LongTermNotesPayable'],
  'debtCur': ['LongTermDebtCurrent', 'LongTermDebtAndCapitalLeaseObligationsCurrent', 'DebtCurrent'],
  'cp': ['CommercialPaper', 'ShortTermBorrowings'],
  'ocf': ['NetCashProvidedByUsedInOperatingActivities',
    'NetCashProvidedByUsedInOperatingActivitiesContinuingOperations'],
  'dps': ['CommonStockDividendsPerShareDeclared', 'CommonStockDividendsPerShareCashPaid'],
  'capex': ['PaymentsToAcquirePropertyPlantAndEquipment', 'PaymentsToAcquireProductiveAssets'],
}
TICKER_ALIAS = {'BRK.B': 'BRK-B'}   # SEC 표기와 시트 표기가 다른 경우
PER_SHARE_DIVISOR = {'BRK.B': 1500, 'BRK-B': 1500}   # 버크셔: A주 1주 = B주 1,500주
# 지주사 전환 등으로 SEC 등록번호가 바뀐 회사: 예전 번호의 공시를 합쳐서 12개월 실적을 계산
PREDECESSOR_CIK = {'XOM': [34088], 'SYY': [96021]}


def days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days

def dur(f):
    return days(f['start'], f['end']) + 1 if f.get('start') else None

def pick_series(facts, tags, unit):
    g = (facts.get('facts') or {}).get('us-gaap') or {}
    best, best_end = [], ''
    for tag in tags:
        u = (g.get(tag) or {}).get('units', {}).get(unit)
        if not u:
            continue
        by_key = {}
        for f in u:
            if not re.match(r'^10-[KQ]', f.get('form') or ''):
                continue
            key = (f.get('start') or '') + '|' + f['end']
            if key not in by_key or f['filed'] > by_key[key]['filed']:
                by_key[key] = f
        lst = list(by_key.values())
        max_end = max((f['end'] for f in lst), default='')
        if max_end > best_end:
            best, best_end = lst, max_end
    return best

def latest_filing(lst):
    if not lst:
        return None
    f = max(lst, key=lambda x: (x['end'], x['filed']))
    return {'end': f['end'], 'form': f['form'], 'filed': f['filed']}

def flow_ttm(lst):
    flows = [f for f in lst if f.get('start')]
    if not flows:
        return None
    end = max(f['end'] for f in flows)
    at_end = [f for f in flows if f['end'] == end and dur(f) <= 380]
    if not at_end:
        return None
    ytd = max(at_end, key=dur)
    d = dur(ytd)
    if d >= 340:
        return {'val': ytd['val'], 'end': end}
    annual = next((f for f in flows if 340 <= dur(f) <= 380 and abs(days(f['end'], ytd['start'])) <= 10), None)
    prior = next((f for f in flows if abs(days(f['end'], end) - 365) <= 14 and abs(dur(f) - d) <= 14), None)
    if not annual or not prior:
        return None
    return {'val': ytd['val'] + annual['val'] - prior['val'], 'end': end}

def quarter_value(lst, end):
    flows = [f for f in lst if f.get('start')]
    q = next((f for f in flows if f['end'] == end and 75 <= dur(f) <= 105), None)
    if q:
        return q['val']
    a = next((f for f in flows if f['end'] == end and 340 <= dur(f) <= 380), None)
    if not a:
        return None
    nine = next((f for f in flows if f['start'] == a['start'] and 255 <= dur(f) <= 285), None)
    return a['val'] - nine['val'] if nine else None

def quarter_growth(lst):
    flows = [f for f in lst if f.get('start')]
    if not flows:
        return None
    end = max(f['end'] for f in flows)
    now = quarter_value(lst, end)
    if now is None:
        return None
    prev = None
    for e in sorted({f['end'] for f in flows}):
        if abs(days(e, end) - 365) <= 14:
            v = quarter_value(lst, e)
            if v is not None:
                prev = v
                break
    return {'now': now, 'prev': prev}

def share_change(lst):
    flows = [f for f in lst if f.get('start')]
    if not flows:
        return None
    def pick(e):
        c = [f for f in flows if f['end'] == e]
        q = next((f for f in c if 75 <= dur(f) <= 105), None)
        if q:
            return q['val']
        a = next((f for f in c if dur(f) >= 340), None)
        return a['val'] if a else None
    end = max(f['end'] for f in flows)
    now = pick(end)
    if now is None:
        return None
    pe = next((e for e in sorted({f['end'] for f in flows}) if abs(days(e, end) - 365) <= 14), None)
    return {'now': now, 'prev': pick(pe) if pe else None}

def dps_ttm(lst, latest_end):
    """주당 배당 12개월 합: 최근 4개 분기 값을 더함(4분기는 연간 − 9개월). 안 되면 누적값 방식.
    최근 공시와 120일 넘게 차이 나면 버림(배당을 끊었거나 태그를 바꾼 경우)."""
    flows = [f for f in lst if f.get('start')]
    t = None
    if flows:
        last = max(f['end'] for f in flows)
        picked = []
        for e in sorted({f['end'] for f in flows}, reverse=True):
            if days(e, last) > 330:
                break
            if all(abs(days(e, p)) >= 60 for p in picked):
                picked.append(e)
        if len(picked) >= 4:
            vals = [quarter_value(lst, e) for e in picked[:4]]
            if all(v is not None for v in vals):
                if min(vals) <= 0:      # 누적 기간에 분기 금액을 그대로 적은 회사(예: V) - 믿을 수 없음
                    return None
                t = {'val': sum(vals), 'end': last}
        if t is None:
            t = flow_ttm(lst)
            q3 = [f['val'] for f in flows if 75 <= dur(f) <= 105]
            if t and q3 and t['val'] < 1.5 * max(q3):   # 12개월 합이 한 분기 수준이면 태그 오류로 봄
                return None
    if not t or abs(days(t['end'], latest_end)) > 120:
        return None
    return t

def cover_shares(facts):
    """보고서 표지(dei)에 적힌 최근 발행주식 수. 주식 종류가 여러 개면 합침."""
    vals = (((facts.get('facts') or {}).get('dei') or {}).get('EntityCommonStockSharesOutstanding') or {}).get('units', {}).get('shares', [])
    if not vals:
        return None
    end = max(v['end'] for v in vals)
    latest = {}
    for v in vals:
        if v['end'] == end:
            latest[(v.get('frame'), v['val'])] = v['val']
    tot = sum(latest.values())
    return tot or None


def instant_latest(lst):
    inst = [f for f in lst if not f.get('start')]
    if not inst:
        return None
    f = max(inst, key=lambda x: x['end'])
    return {'val': f['val'], 'end': f['end']}

def instant_at(lst, end):
    if not end:
        return None
    f = next((x for x in lst if not x.get('start') and x['end'] == end), None)
    return {'val': f['val'], 'end': f['end']} if f else None

def now_str():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%d %H:%M')

def blank_row(t, memo):
    r = [''] * len(HEADERS)
    r[0], r[18], r[19] = t, now_str(), memo
    return r

def classify(sic, facts):
    """SEC 산업분류(SIC)와 예금 계정으로 은행·보험 판별. 이 회사들은 순현금·EV·P/FCF가 의미 없음.
    60xx 예금기관 → 은행, 63xx 보험사 → 보험(6324 건강보험사 제외), 61xx·62xx(카드·증권)는 예금 계정이 있으면 은행형."""
    try:
        code = int(sic)
    except (TypeError, ValueError):
        return ''
    if 6000 <= code <= 6099:
        return '은행'
    if 6300 <= code <= 6399 and code != 6324:   # 6324(건강보험·의료관리, 예: UNH)는 일반 기업처럼 봄
        return '보험'
    if 6100 <= code <= 6299:
        dep = instant_latest(pick_series(facts, ['Deposits'], 'USD'))
        if dep and dep['val'] > 0:
            return '은행'
    return '일반'


def build_row(ticker, cik, facts, sic='', recent_split=False):
    div = PER_SHARE_DIVISOR.get(ticker, 1)
    notes = []
    ps = lambda k, unit='USD': pick_series(facts, TAGS[k], unit)
    rev = ps('revenue')
    lr, ln = latest_filing(rev), latest_filing(ps('netInc'))
    if lr and ln and days(lr['end'], ln['end']) > 100:
        # 매출 태그만 몇 년 전에 멈춘 회사(유틸리티·리츠·일부 은행). 오래된 매출로 계산하지 않음
        notes.append(f"매출 태그가 오래됨({lr['end']}까지)")
        rev = []
    latest = latest_filing(rev if rev else ps('netInc'))
    if not latest:
        return blank_row(ticker, '매출·순이익 공시를 찾지 못함')
    rev_t = flow_ttm(rev)
    op_t = flow_ttm(ps('opInc'))
    ni_t = flow_ttm(ps('netInc'))
    eps_t = flow_ttm(ps('eps', 'USD/shares'))
    ocf_t = flow_ttm(ps('ocf'))
    cap_t = flow_ttm(ps('capex'))
    dps_t = dps_ttm(ps('dps', 'USD/shares'), latest['end'])
    q = quarter_growth(rev)
    sh = share_change(ps('dilShares', 'shares'))
    if sh and sh['now'] and sh['now'] < 1e7:
        # 주식 수를 천 주·백만 주 단위로 잘못 적은 회사(예: MCD 708.3, NTNX 294,602)가 있음.
        # 순이익 ÷ 주식 수가 공시 EPS와 가장 가까워지는 배수를 고름. 원래 주식 수가 적은 회사(예: SEB)는 그대로.
        raw, f = sh['now'], 1
        cover = cover_shares(facts)
        if eps_t and ni_t and eps_t['val']:
            f = min((1, 1e3, 1e6), key=lambda k: abs(ni_t['val'] / (raw * k) / eps_t['val'] - 1))
        elif cover:      # EPS가 없으면 표지(dei)의 발행주식 수와 비교
            f = min((1, 1e3, 1e6), key=lambda k: abs(raw * k / cover - 1))
        elif raw < 1e4:
            f = 1e6
        if f != 1:
            sh = {'now': raw * f, 'prev': sh['prev'] * f if sh['prev'] else None}
            notes.append('주식 수 단위 보정(×' + ('1,000' if f == 1e3 else '1,000,000') + ')')
    cover = cover_shares(facts)
    if sh and sh['now'] and cover and ticker not in PER_SHARE_DIVISOR and not 0.2 <= sh['now'] / cover <= 5:
        # 분기 가중평균 주식 수가 표지의 최근 발행주식 수와 5배 넘게 다르면(대규모 주식 병합 등) 표지 값을 씀.
        # 2~5배 차이는 주식 종류가 여러 개인 회사(예: MA, CME)에서 흔해서 그대로 둠
        sh = {'now': cover, 'prev': None}
        notes.append('주식 수는 표지 값(최근 병합·분할·증자 반영)')
    eq = instant_latest(ps('equity'))
    cash = instant_latest(ps('cash'))
    st = instant_at(ps('stInv'), cash and cash['end'])
    debt = instant_latest(ps('debtTotal'))
    if not debt:
        nc = instant_latest(ps('debtNoncur'))
        cu = nc and instant_at(ps('debtCur'), nc['end'])
        if nc:
            debt = {'val': nc['val'] + (cu['val'] if cu else 0), 'end': nc['end']}
    cp = debt and instant_at(ps('cp'), debt['end'])

    if rev_t and rev_t['end'] != latest['end']:
        notes.append('매출 TTM 기준일 ' + rev_t['end'])
    if not eps_t:
        notes.append('EPS 태그 없음')
    if not op_t:
        notes.append('영업이익 태그 없음')
    if not debt:
        notes.append('차입금 태그 없음')
    split = False
    if eps_t and ni_t and sh and sh['now']:
        ni_ps = ni_t['val'] / sh['now']
        r = eps_t['val'] / ni_ps if ni_ps else 1
        # 분할 전후 주당 값이 섞이면 EPS가 순이익÷주식 수의 몇 배로 벌어짐(예: BKNG 25:1).
        # 최근 1년 안에 분할이 확인된 회사(주가 자료 기준)도 같은 방식으로 계산.
        # 합병·우선주·소수지분 때문에 생기는 차이는 분할로 보지 않음.
        if ni_ps > 0 and (recent_split or r >= 3 or r <= 1 / 3):
            split = True
            eps_t = {'val': ni_ps, 'end': eps_t['end']}
            notes.append('주식 분할 의심: EPS=순이익÷주식 수, 배당은 야후 값 사용')
    if split:
        dps_t = None
    if eps_t and div != 1:
        eps_t = {'val': eps_t['val'] / div, 'end': eps_t['end']}
    shares = {'now': sh['now'] * div, 'prev': sh['prev'] * div if sh['prev'] else ''} if sh else None
    v = lambda x: x['val'] if x else ''
    return [
        ticker, cik, latest['end'], latest['form'], latest['filed'],
        v(rev_t), v(op_t), v(ni_t), v(eps_t),
        q['now'] if q else '', q['prev'] if q and q['prev'] is not None else '',
        shares['now'] if shares else '', shares['prev'] if shares else '',
        v(eq), cash['val'] + (st['val'] if st else 0) if cash else '',
        debt['val'] + (cp['val'] if cp else 0) if debt else '',
        v(ocf_t), v(cap_t), now_str(), '; '.join(notes),
        dps_t['val'] / div if dps_t else '',
        sic, classify(sic, facts),
    ]


def make_session(email):
    s = requests.Session()
    s.headers.update({'User-Agent': f'Student valuation research {email}',
                      'Accept-Encoding': 'gzip, deflate'})
    return s

def fetch_json(s, url):
    code, body = 0, ''
    for attempt in range(3):
        r = s.get(url, timeout=30)
        code = r.status_code
        if code == 200:
            return r.json()
        if code == 404:
            raise RuntimeError('SEC 자료 없음(404)')
        body = re.sub(r'\s+', ' ', r.text[:150])
        time.sleep(1 + attempt)
    raise RuntimeError(f'SEC 응답 실패 {code} {url.split("/")[2]} {body}')

def load_cik_map(s):
    data = fetch_json(s, 'https://www.sec.gov/files/company_tickers.json')
    return {str(v['ticker']).upper(): v['cik_str'] for v in data.values()}

def merge_facts(base, extra):
    """두 회사 번호의 us-gaap 공시를 합침(같은 기간은 pick_series가 나중 공시를 고름)."""
    g = base.setdefault('facts', {}).setdefault('us-gaap', {})
    for tag, obj in ((extra.get('facts') or {}).get('us-gaap') or {}).items():
        tgt = g.setdefault(tag, {'units': {}}).setdefault('units', {})
        for unit, vals in obj.get('units', {}).items():
            tgt.setdefault(unit, []).extend(vals)
    return base

def collect(tickers, email, log=print):
    s = make_session(email)
    cik_map = load_cik_map(s)
    rows = []
    for i, t in enumerate(tickers, 1):
        try:
            cik = cik_map.get(TICKER_ALIAS.get(t, t).upper())
            if not cik:
                raise RuntimeError('SEC 티커 목록에 없음')
            facts = fetch_json(s, f'https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json')
            try:
                sic = fetch_json(s, f'https://data.sec.gov/submissions/CIK{int(cik):010d}.json').get('sic', '')
            except Exception:
                sic = ''
            for old in PREDECESSOR_CIK.get(t, []):
                merge_facts(facts, fetch_json(s, f'https://data.sec.gov/api/xbrl/companyfacts/CIK{old:010d}.json'))
            row = build_row(t, cik, facts, sic)
            if PREDECESSOR_CIK.get(t):
                row[19] = '; '.join(x for x in [row[19], '이전 CIK ' + ','.join(map(str, PREDECESSOR_CIK[t])) + ' 합산'] if x)
        except Exception as e:
            row = blank_row(t, f'오류: {e}')
        rows.append(row)
        log(f'{i:3d}/{len(tickers)} {t:6s} {row[2] or ""} {row[19]}')
        time.sleep(0.15)  # SEC 한도(초당 10회)보다 천천히
    return rows
