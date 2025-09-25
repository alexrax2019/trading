import csv
from simple_scanner import get_market_data, calculate_volatility, black_scholes, norm_cdf
from datetime import datetime

TICKERS = ["AAPL","MSFT","GOOGL","NVDA","TSLA","SPY","QQQ"]
HORIZONS_DAYS = {"1_month":21, "3_months":63, "6_months":126}
OUT_CSV = 'hf_scanner_candidates.csv'

CSV_FIELDS = ["time","ticker","horizon","spot","vol","exp_move","bs_fair_call","bs_fair_put","pricing_score"]

def compute_bs_fair(spot, strike, days, vol, r=0.01):
    T = days / 252.0
    call = black_scholes(spot, strike, T, r, vol, option_type='call')
    put = black_scholes(spot, strike, T, r, vol, option_type='put')
    return call['price'], put['price']

def score_ticker(ticker):
    bars = get_market_data(ticker, limit=90)
    if not bars or len(bars) < 10:
        return None
    closes = [b['c'] for b in bars]
    spot = closes[-1]
    vol = calculate_volatility(closes)
    if not vol:
        return None
    rows = []
    for name, days in HORIZONS_DAYS.items():
        exp_move = spot * vol * (days/252.0)**0.5
        strike = round(spot)
        bs_call, bs_put = compute_bs_fair(spot, strike, days, vol)
        # naive pricing score: difference between mid-market (spot) and BS fair for ATM
        # normalize by expected move
        pricing_score = (spot - bs_call) / max(exp_move, 1e-6)
        rows.append({
            'time': datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'),
            'ticker': ticker,
            'horizon': name,
            'spot': spot,
            'vol': vol,
            'exp_move': exp_move,
            'bs_fair_call': bs_call,
            'bs_fair_put': bs_put,
            'pricing_score': pricing_score
        })
    return rows

if __name__ == '__main__':
    out = []
    for t in TICKERS:
        try:
            r = score_ticker(t)
            if r:
                out.extend(r)
        except Exception as e:
            print('Error', t, e)
    # write CSV
    with open(OUT_CSV, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for r in out:
            w.writerow(r)
    print('Wrote', OUT_CSV)
