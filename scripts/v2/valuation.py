"""기계적 적정가 (S&P 500 종목).

규칙
1) 평가 방법: 은행·보험·리츠 → P/B, 흑자 → 포워드 PER, 적자 → EV/매출,
   흑자이면서 매출 성장 25% 이상 → PER과 EV/매출의 평균
2) 비교 그룹: 같은 GICS 세부 업종(8곳 이상일 때)과 GICS 섹터, 두 그룹으로 각각 계산해 평균
   (세부 업종이 적으면 섹터만). 한 그룹만 쓰면 애플처럼 업종 안에서 혼자 튀는 회사가 극단값이 나와서.
3) Bear/Base/Bull: 비교 그룹 배수 분포에서 회사의 체질(성장·이익률·ROE) 순위에 맞는 위치를 고름.
   체질이 그룹 중간이면 Base = 중앙값, 상위권이면 더 높은 배수(최대 상위 25% 지점)
   Bear = Base 위치 − 25%p(최저 15%), Bull = Base 위치 + 25%p(최고 85%)
4) 안전마진: 방법별 기본값 + 그룹 배수가 넓게 퍼져 있으면(평가가 불확실하면) 더함
5) 시장 기대 성장률: 지금 EV가 맞으려면 잉여현금흐름이 10년간 매년 몇 % 늘어야 하는지
   (할인율 9%, 10년 뒤 영구성장 3%)
이 값은 남과 비교한 '기계적' 적정가라 회사만의 사정(소송, 대형 투자, 일회성 이익)은 반영하지 못한다.
"""
from statistics import median

DISCOUNT, TERMINAL_G, YEARS = 0.09, 0.03, 10
MOS_BASE = {'PER': 0.20, 'P/B': 0.25, 'EV/매출': 0.35, 'PER+EV/매출': 0.30}


def quantile(vals, q):
    v = sorted(vals)
    if not v:
        return None
    pos = (len(v) - 1) * min(max(q, 0), 1)
    lo = int(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def pct_rank(vals, x):
    """x가 vals 안에서 몇 % 위치인지(0~1)."""
    if x is None or not vals:
        return None
    below = sum(1 for v in vals if v < x)
    equal = sum(1 for v in vals if v == x)
    return (below + 0.5 * equal) / len(vals)


def implied_growth(ev, fcf):
    """EV = 10년간 FCF×(1+g)^t 할인 합 + 영구가치. g를 이분법으로 찾음."""
    if not ev or not fcf or ev <= 0 or fcf <= 0:
        return None

    def value(g):
        pv, f = 0.0, fcf
        for t in range(1, YEARS + 1):
            f *= 1 + g
            pv += f / (1 + DISCOUNT) ** t
        tv = f * (1 + TERMINAL_G) / (DISCOUNT - TERMINAL_G)
        return pv + tv / (1 + DISCOUNT) ** YEARS

    lo, hi = -0.5, 1.5
    if value(lo) > ev:
        return lo
    if value(hi) < ev:
        return None          # 150%로도 설명 안 됨
    for _ in range(60):
        mid = (lo + hi) / 2
        if value(mid) < ev:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def method_of(r):
    if r['금융 구분'] in ('은행', '보험') or r['섹터'] == '부동산':
        return 'P/B' if r['_eq'] and r['_eq'] > 0 else None
    eps_ok = r['_fwd'] and r['_fwd'] > 0 and r['_eps'] and r['_eps'] > 0
    rev_ok = r['_rev'] and r['_rev'] > 0
    if eps_ok and rev_ok and (r['매출 성장(분기)'] or 0) >= 0.25:
        return 'PER+EV/매출'
    if eps_ok:
        return 'PER'
    if rev_ok:
        return 'EV/매출'
    return None


MULT_KEY = {'PER': '포워드 PER', 'EV/매출': 'EV/매출', 'P/B': 'P/B'}
SCORE_KEYS = {'PER': ['매출 성장(분기)', '영업이익률'], 'EV/매출': ['매출 성장(분기)', '영업이익률'],
              'P/B': ['ROE']}


def peer_groups(rows, r, mkey):
    """세부 업종(8곳 이상)과 섹터(5곳 이상) 두 그룹. 둘 다 있으면 두 결과를 평균."""
    ok = lambda x: x.get(mkey) is not None and 0 < x[mkey] < (150 if mkey == '포워드 PER' else 100)
    out = []
    if r.get('_subind'):
        g = [x for x in rows if x.get('_subind') == r['_subind'] and ok(x)]
        if len(g) >= 8:
            out.append((r['_subind'], g))
    g = [x for x in rows if x['섹터'] == r['섹터'] and ok(x)]
    if len(g) >= 5:
        out.append((r['섹터'], g))
    if not out:
        out.append(('S&P 500 전체', [x for x in rows if ok(x)]))
    return out


def one_group(r, grp, single):
    mkey = MULT_KEY[single]
    mults = [x[mkey] for x in grp]
    ps = [pct_rank([x[k] for x in grp if x.get(k) is not None], r.get(k)) for k in SCORE_KEYS[single]]
    ps = [p for p in ps if p is not None]
    p = sum(ps) / len(ps) if ps else 0.5
    qb = min(max(p, 0.25), 0.75)
    q = {'Bear': max(qb - 0.25, 0.15), 'Base': qb, 'Bull': min(qb + 0.25, 0.85)}
    shares, out = r['_shares'], {}
    for k, qq in q.items():
        m = quantile(mults, qq)
        if single == 'PER':
            out[k] = m * r['_fwd']
        elif single == 'EV/매출':
            out[k] = (m * r['_rev'] + (r['_netcash'] or 0)) / shares if shares else None
        else:
            out[k] = m * r['_eq'] / shares if shares else None
    return out


def fair_prices(rows, r, single):
    """single: 'PER' | 'EV/매출' | 'P/B' 한 가지 방법으로 Bear/Base/Bull 주가."""
    groups = peer_groups(rows, r, MULT_KEY[single])
    res = [one_group(r, g, single) for _, g in groups]
    res = [x for x in res if all(x.get(k) is not None for k in ('Bear', 'Base', 'Bull'))]
    if not res:
        return None
    out = {k: sum(x[k] for x in res) / len(res) for k in ('Bear', 'Base', 'Bull')}
    out['group'] = ' + '.join(lbl for lbl, _ in groups)
    out['n'] = sum(len(g) for _, g in groups)
    return out


def apply(rows):
    sp = [r for r in rows if r['S&P500']]
    for r in sp:
        r['_shares'] = r['_mcap'] / r['전일 종가'] if r.get('_mcap') and r.get('전일 종가') else None
    for r in sp:
        meth = method_of(r)
        if not meth or not r.get('전일 종가'):
            continue
        parts = [fair_prices(sp, r, s) for s in meth.split('+')]
        parts = [x for x in parts if x and all(x.get(k) is not None for k in ('Bear', 'Base', 'Bull'))]
        if not parts:
            continue
        fv = {k: sum(x[k] for x in parts) / len(parts) for k in ('Bear', 'Base', 'Bull')}
        if fv['Base'] <= 0:
            continue
        mos = MOS_BASE[meth]
        spread = fv['Bull'] / fv['Bear'] if fv['Bear'] > 0 else 9
        mos += 0.10 if spread > 2.5 else 0.05 if spread > 1.8 else 0
        mos = min(mos, 0.45)
        buy = fv['Base'] * (1 - mos)
        p = r['전일 종가']
        r.update({'평가 방법': meth, 'Bear 적정가': fv['Bear'], 'Base 적정가': fv['Base'], 'Bull 적정가': fv['Bull'],
                  'Base 대비 상승여력': fv['Base'] / p - 1, '안전마진': mos, '매수 희망가': buy,
                  '희망가까지': p / buy - 1,
                  '비교 그룹': ' / '.join(dict.fromkeys(x['group'] for x in parts)),
                  '비교 수': max(x['n'] for x in parts)})
    for r in sp:
        if r['금융 구분'] in ('은행', '보험'):
            continue
        ev = r['_mcap'] - (r['_netcash'] or 0) if r.get('_mcap') else None
        g = implied_growth(ev, r.get('_fcf'))
        if g is not None:
            r['시장 기대 성장률'] = g
    return rows
