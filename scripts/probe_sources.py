import os, requests, io
UA = {'User-Agent': 'Student valuation research ' + (os.environ.get('SEC_EMAIL') or 'contact@example.com')}
BR = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'}
tests = [
 ('SPY xlsx', 'https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spy.xlsx', BR),
 ('IVV csv', 'https://www.ishares.com/us/products/239726/ishares-core-sp-500-etf/1467271812596.ajax?fileType=csv&fileName=IVV_holdings&dataType=fund', BR),
 ('OEF csv', 'https://www.ishares.com/us/products/239723/ishares-sp-100-etf/1467271812596.ajax?fileType=csv&fileName=OEF_holdings&dataType=fund', BR),
 ('SEC tickers_exchange', 'https://www.sec.gov/files/company_tickers_exchange.json', UA),
 ('SEC frames dil shares', 'https://data.sec.gov/api/xbrl/frames/us-gaap/WeightedAverageNumberOfDilutedSharesOutstanding/shares/CY2026Q3.json', UA),
 ('SEC frames dei shares', 'https://data.sec.gov/api/xbrl/frames/dei/EntityCommonStockSharesOutstanding/shares/CY2026Q3I.json', UA),
]
for name, url, h in tests:
    try:
        r = requests.get(url, headers=h, timeout=60)
        c = r.content
        print('====', name, r.status_code, len(c), r.headers.get('content-type'))
        if name.endswith('csv'):
            print(c[:1500].decode('utf-8', 'replace'))
        elif name.endswith('xlsx') and r.status_code == 200:
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(c), read_only=True)
            ws = wb.active
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i < 8 or i > ws.max_row - 6: print(row)
            print('rows', ws.max_row)
        elif 'frames' in name and r.status_code == 200:
            j = r.json(); print(j.get('label'), len(j['data']), j['data'][:2])
        elif r.status_code == 200:
            j = r.json(); print(j['fields'], len(j['data']), j['data'][:3])
            from collections import Counter; print(Counter(d[3] for d in j['data']))
    except Exception as e:
        print('====', name, 'ERR', e)
