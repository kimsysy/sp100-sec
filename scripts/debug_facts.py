import json, os, sys, requests
s = requests.Session(); s.headers['User-Agent'] = 'Student valuation research ' + (os.environ.get('SEC_EMAIL') or 'contact@example.com')
for cik, tags in [(1403161, ['CommonStockDividendsPerShareDeclared', 'CommonStockDividendsPerShareCashPaid', 'EarningsPerShareDiluted', 'WeightedAverageNumberOfDilutedSharesOutstanding']),
                  (63908, ['WeightedAverageNumberOfDilutedSharesOutstanding'])]:
    g = s.get(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json').json()['facts']['us-gaap']
    print('====', cik, [k for k in g if 'PerShare' in k][:30])
    for t in tags:
        for unit, vals in (g.get(t) or {}).get('units', {}).items():
            vals = [v for v in vals if v.get('form', '').startswith('10-')]
            vals.sort(key=lambda v: (v['end'], v['filed']))
            print('--', t, unit, len(vals))
            for v in vals[-14:]:
                print('  ', v.get('start'), v['end'], v['val'], v['form'], v['filed'], v.get('fp'))
