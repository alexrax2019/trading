#!/usr/bin/env python3
"""Simple trading bot (simulation mode by default).

Reads `options_simulation_journal.csv` and `hf_scanner_candidates.csv` and generates simple BUY/SELL actions:
- If latest journal open recommendation for a ticker is CALL -> BUY
- If latest journal open recommendation is PUT -> SELL (short)
- Also scans `hf_scanner_candidates.csv` and treats entries with pricing_score > threshold as CALL signals.

Position sizing:
- Default fixed fraction: 10% of available balance per signal
- Optional: use Kelly formula (simple heuristic) by setting USE_KELLY=True

Outputs a CSV `trading_bot_trades.csv` with simulated trades.
"""

import argparse
import csv
import os
import sys
from datetime import datetime
from math import floor
from pathlib import Path
import requests

# Config
SIMULATE = True
USE_KELLY = False
FIXED_FRACTION = 0.10
KELLY_CAP = 0.20
PRICING_SCORE_THRESHOLD = 5.0
START_BALANCE = 10000.0

JOURNAL = Path('options_simulation_journal.csv')
HF_CSV = Path('hf_scanner_candidates.csv')
OUT_CSV = Path('trading_bot_trades.csv')


def read_csv_rows(path):
    if not path.exists():
        return []
    with path.open('r', newline='') as f:
        return list(csv.DictReader(f))


def kelly_fraction(p, b, cap=KELLY_CAP):
    # p = probability of win (0..1), b = payoff ratio (win/loss)
    try:
        p = float(p)
        b = float(b)
    except Exception:
        return 0.0
    if b == 0:
        return 0.0
    q = 1.0 - p
    f = (b * p - q) / b
    if f <= 0:
        return 0.0
    return max(0.0, min(f, float(cap)))


def get_balance_from_journal(rows):
    # find last closed trade with balance, else return START_BALANCE
    for r in reversed(rows):
        b = r.get('balance')
        if b:
            try:
                return float(b)
            except:
                continue
    return START_BALANCE


def build_signals_from_journal(jrows):
    # Latest open recommendation per ticker
    sig = {}
    for r in jrows:
        if r.get('status') == 'CLOSED':
            continue
        t = r.get('ticker')
        if not t:
            continue
        # overwrite so last occurrence stays (journal is time-ordered)
        sig[t] = {
            'source': 'journal',
            'recommendation': r.get('recommendation'),
            'spot': float(r.get('spot_price') or 0.0),
            'confidence': float(r.get('confidence') or 0.0),
            'expected_move': float(r.get('expected_move') or 0.0)
        }
    return sig


def build_signals_from_hf(hf_rows):
    # For each ticker take max pricing_score across horizons
    scores = {}
    for r in hf_rows:
        t = r.get('ticker')
        if not t: continue
        try:
            ps = float(r.get('pricing_score') or 0.0)
            spot = float(r.get('spot') or 0.0)
            exp_move = float(r.get('exp_move') or 0.0)
        except:
            continue
        if t not in scores or ps > scores[t]['pricing_score']:
            scores[t] = {'pricing_score': ps, 'spot': spot, 'expected_move': exp_move}
    # Interpret positive pricing_score above threshold as BUY/CALL signal
    sig = {}
    for t, info in scores.items():
        if info['pricing_score'] >= PRICING_SCORE_THRESHOLD:
            sig[t] = {
                'source': 'hf',
                'recommendation': 'CALL',
                'spot': info['spot'],
                'confidence': 50.0,  # default confidence for HF signals
                'expected_move': info['expected_move']
            }
    return sig


def merge_signals(j_sigs, hf_sigs):
    # journal signals take precedence; otherwise use hf
    out = dict(hf_sigs)
    out.update(j_sigs)
    return out


def write_trade_row(row, path=OUT_CSV):
    exists = path.exists()
    with path.open('a', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not exists:
            w.writeheader()
        w.writerow(row)


def place_alpaca_order(ticker, side, qty):
    """Place a simple market order to Alpaca (paper/live depending on ALPACA_BASE_URL).
    This function returns the parsed JSON response on success or None on failure.
    It does not bypass the ALLOW_LIVE safety — the caller must ensure live mode is allowed.
    """
    api_key = os.environ.get('ALPACA_API_KEY') or os.environ.get('API_KEY')
    api_secret = os.environ.get('ALPACA_API_SECRET') or os.environ.get('API_SECRET')
    base_url = os.environ.get('ALPACA_BASE_URL') or os.environ.get('BASE_URL') or 'https://paper-api.alpaca.markets'
    if not api_key or not api_secret:
        print('Alpaca keys not found in environment (ALPACA_API_KEY / ALPACA_API_SECRET).')
        return None

    url = base_url.rstrip('/') + '/v2/orders'
    headers = {
        'APCA-API-KEY-ID': api_key,
        'APCA-API-SECRET-KEY': api_secret,
        'Content-Type': 'application/json'
    }
    payload = {
        'symbol': ticker,
        'qty': int(qty),
        'side': 'buy' if side == 'BUY' else 'sell',
        'type': 'market',
        'time_in_force': 'day'
    }
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f'Error placing Alpaca order for {ticker}: {e}')
        try:
            print('Response:', r.text)
        except Exception:
            pass
        return None


def alpaca_keys_present():
    return bool((os.environ.get('ALPACA_API_KEY') or os.environ.get('API_KEY')) and (os.environ.get('ALPACA_API_SECRET') or os.environ.get('API_SECRET')))


def simulate(live=False):
    jrows = read_csv_rows(JOURNAL)
    hfrows = read_csv_rows(HF_CSV)
    balance = get_balance_from_journal(jrows)
    print(f"Starting balance (from journal or default): ${balance:.2f}")

    j_sigs = build_signals_from_journal(jrows)
    hf_sigs = build_signals_from_hf(hfrows)
    signals = merge_signals(j_sigs, hf_sigs)

    trades = []
    for ticker, s in signals.items():
        rec = (s.get('recommendation') or '').upper()
        if rec not in ('CALL', 'PUT'):
            continue
        spot = float(s.get('spot') or 0.0)
        if spot <= 0: continue

        # determine fraction
        if USE_KELLY:
            p = min(max(s.get('confidence', 50.0) / 100.0, 0.01), 0.99)
            # choose b as expected payoff ratio = expected_move / spot
            b = (float(s.get('expected_move') or 0.0) / spot) if spot>0 else 0.0
            frac = kelly_fraction(p, b, cap=KELLY_CAP)
            if frac <= 0:
                frac = FIXED_FRACTION
        else:
            frac = FIXED_FRACTION

        allocation = balance * frac
        shares = int(allocation // spot)
        if shares <= 0:
            print(f"Skipping {ticker}: allocation ${allocation:.2f} too small to buy 1 share at ${spot:.2f}")
            continue

        action = 'BUY' if rec == 'CALL' else 'SELL_SHORT'
        trade = {
            'time': datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'),
            'ticker': ticker,
            'action': action,
            'price': f"{spot:.2f}",
            'shares': shares,
            'allocation': f"{allocation:.2f}",
            'fraction': f"{frac:.4f}",
            'source': s.get('source')
        }
        # If live mode requested, require ALLOW_LIVE=1 to actually submit
        if live:
            if os.environ.get('ALLOW_LIVE') != '1':
                print('Live mode requested but ALLOW_LIVE!=1 — refusing to place orders. Use ALLOW_LIVE=1 to enable.')
                sys.exit(1)
            print(f'Placing LIVE Alpaca order: {action} {shares} {ticker} ...')
            resp = place_alpaca_order(ticker, action, shares)
            if resp:
                trade['order_id'] = resp.get('id')
                trade['order_status'] = resp.get('status')
                # attempt to record filled average price if available
                trade['filled_avg_price'] = resp.get('filled_avg_price') or resp.get('filled_avg_price')
                print(f"Placed order, id={trade.get('order_id')} status={trade.get('order_status')}")
            else:
                trade['order_id'] = ''
                trade['order_status'] = 'failed'
        else:
            print(f"Simulated {action} {shares} {ticker} @ ${spot:.2f} (alloc ${allocation:.2f}, frac {frac:.3f})")

        trades.append(trade)
        # reduce balance for simulation (simple: assume full allocation reserved)
        balance -= shares * spot
        write_trade_row(trade)

    print(f"Ending simulated balance: ${balance:.2f}")
    return trades


if __name__ == '__main__':
    p = argparse.ArgumentParser(description='Trading bot (simulation by default).')
    p.add_argument('--live', action='store_true', help='Enable live paper trading via Alpaca (requires ALLOW_LIVE=1).')
    args = p.parse_args()

    if args.live:
        print('LIVE mode requested. Will attempt to place orders if ALLOW_LIVE=1 and Alpaca creds present.')
        simulate(live=True)
    else:
        simulate(live=False)
