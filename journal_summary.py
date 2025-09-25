"""Improved journal summary:

- Prints an aggregate summary (totals, win rate, avg P/L, final balance).
- Shows top open trades and recent closed trades in a compact table.
- Writes `options_simulation_journal.cleaned.csv` with normalized numeric types.
"""

import csv
from statistics import mean
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Any

JOURNAL = Path('options_simulation_journal.csv')
CLEANED = Path('options_simulation_journal.cleaned.csv')


def read_rows(path: Path = JOURNAL) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open('r', newline='') as f:
        return list(csv.DictReader(f))


def to_float_safe(x: str, default: float = 0.0) -> float:
    try:
        return float(x) if x not in (None, '') else default
    except Exception:
        return default


def normalize_row(r: Dict[str, str]) -> Dict[str, Any]:
    # Convert common fields to numeric types and normalized date
    out = dict(r)
    out['time'] = r.get('time', '')
    try:
        out['time_parsed'] = datetime.strptime(out['time'], '%Y-%m-%d %H:%M:%S') if out['time'] else None
    except Exception:
        out['time_parsed'] = None
    out['spot_price'] = to_float_safe(r.get('spot_price', ''))
    out['fair_value'] = to_float_safe(r.get('fair_value', ''))
    out['delta'] = to_float_safe(r.get('delta', ''))
    out['theta'] = to_float_safe(r.get('theta', ''))
    out['kelly_fraction'] = to_float_safe(r.get('kelly_fraction', ''))
    out['expected_move'] = to_float_safe(r.get('expected_move', ''))
    out['confidence'] = int(to_float_safe(r.get('confidence', '0')))
    out['pl_percent'] = to_float_safe(r.get('pl_percent', ''))
    out['days_held'] = int(to_float_safe(r.get('days_held', '0')))
    return out


def aggregate(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    out = {}
    out['total'] = len(rows)
    closed = [r for r in rows if r.get('status') == 'CLOSED']
    out['closed'] = len(closed)
    if closed:
        pl = [r['pl_percent'] for r in closed]
        out['avg_pl'] = mean(pl)
        out['win_rate'] = (len([r for r in closed if r.get('outcome') == 'WIN']) / len(closed)) * 100.0
        out['final_balance'] = closed[-1].get('balance', '')
        out['avg_days_held'] = mean([r.get('days_held', 0) for r in closed])
    else:
        out.update({'avg_pl': 0.0, 'win_rate': 0.0, 'final_balance': '', 'avg_days_held': 0.0})
    open_trades = [r for r in rows if r.get('status') != 'CLOSED']
    out['open_count'] = len(open_trades)
    return out


def print_table(rows: List[Dict[str, Any]], headers: List[str], max_rows: int = 10) -> None:
    # Pretty print a compact table
    to_show = rows[:max_rows]
    col_widths = {h: max(len(h), *(len(str(r.get(h, ''))) for r in to_show)) for h in headers}
    # header
    hdr = '  '.join(h.ljust(col_widths[h]) for h in headers)
    print(hdr)
    print('-' * len(hdr))
    for r in to_show:
        line = '  '.join(str(r.get(h, '')).ljust(col_widths[h]) for h in headers)
        print(line)


def write_clean_csv(rows: List[Dict[str, Any]], path: Path = CLEANED) -> None:
    if not rows:
        return
    # Use original CSV field order where possible
    fieldnames = list(rows[0].keys())
    # remove parsed helper
    if 'time_parsed' in fieldnames:
        fieldnames.remove('time_parsed')
    with path.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            # convert values back to strings for CSV
            out = {k: (v if not isinstance(v, float) else f"{v:.4f}") for k, v in r.items() if k != 'time_parsed'}
            w.writerow(out)


def main():
    raw = read_rows()
    if not raw:
        print('No journal file found at', JOURNAL)
        return
    normalized = [normalize_row(r) for r in raw]
    agg = aggregate(normalized)

    print('\n==== Options Simulation Journal ====')
    print(f"Total rows: {agg['total']}  |  Open: {agg['open_count']}  |  Closed: {agg['closed']}")
    print(f"Win rate (closed): {agg['win_rate']:.1f}%  |  Avg P/L (closed): {agg['avg_pl']:.2f}%  |  Avg days held: {agg['avg_days_held']:.1f}")
    if agg['final_balance']:
        print(f"Final balance (last closed): ${agg['final_balance']}")

    # Top open trades sorted by confidence desc then expected move
    open_trades = [r for r in normalized if r.get('status') != 'CLOSED']
    open_trades_sorted = sorted(open_trades, key=lambda x: (x.get('confidence', 0), x.get('expected_move', 0)), reverse=True)
    if open_trades_sorted:
        print('\nTop open trades:')
        headers = ['time', 'ticker', 'horizon', 'recommendation', 'spot_price', 'strike', 'expected_move', 'confidence', 'confidence_label']
        # convert to simple dicts for printing
        print_table([{h: r.get(h, '') for h in headers} for r in open_trades_sorted], headers, max_rows=10)

    # Recent closed trades
    closed_trades = [r for r in normalized if r.get('status') == 'CLOSED']
    closed_recent = sorted(closed_trades, key=lambda x: x.get('time_parsed') or datetime.min, reverse=True)[:10]
    if closed_recent:
        print('\nRecent closed trades:')
        headers = ['time', 'ticker', 'horizon', 'recommendation', 'pl_percent', 'days_held', 'outcome', 'balance']
        print_table([{h: r.get(h, '') for h in headers} for r in closed_recent], headers, max_rows=10)

    # Write cleaned CSV
    write_clean_csv(raw)
    print(f"\nWrote cleaned CSV: {CLEANED}\n")


def export_html(rows: List[Dict[str, Any]], summary: Dict[str, Any], open_limit: int = 10, closed_limit: int = 10, path: Path = Path('options_simulation_journal.html')) -> None:
    # Build a very small, self-contained HTML report
    open_trades = [r for r in rows if r.get('status') != 'CLOSED']
    open_sorted = sorted(open_trades, key=lambda x: (x.get('confidence', 0), x.get('expected_move', 0)), reverse=True)[:open_limit]
    closed_trades = [r for r in rows if r.get('status') == 'CLOSED']
    closed_sorted = sorted(closed_trades, key=lambda x: x.get('time_parsed') or datetime.min, reverse=True)[:closed_limit]

    def table_html(rows_list: List[Dict[str, Any]], headers: List[str]) -> str:
        s = '<table border="1" cellpadding="4" cellspacing="0">\n'
        s += '<tr>' + ''.join(f'<th>{h}</th>' for h in headers) + '</tr>\n'
        for r in rows_list:
            s += '<tr>' + ''.join(f'<td>{(r.get(h, "") if r.get(h,"") is not None else "")}</td>' for h in headers) + '</tr>\n'
        s += '</table>\n'
        return s

    html = ['<html><head><meta charset="utf-8"><title>Options Journal</title></head><body>']
    html.append(f'<h1>Options Simulation Journal</h1>')
    html.append(f"<p>Total rows: {summary['total']} | Open: {summary.get('open_count',0)} | Closed: {summary.get('closed',0)}</p>")
    html.append(f"<p>Win rate (closed): {summary.get('win_rate',0):.1f}% | Avg P/L (closed): {summary.get('avg_pl',0):.2f}%</p>")
    if summary.get('final_balance'):
        html.append(f"<p>Final balance (last closed): ${summary['final_balance']}</p>")

    if open_sorted:
        html.append('<h2>Top open trades</h2>')
        headers = ['time', 'ticker', 'horizon', 'recommendation', 'spot_price', 'strike', 'expected_move', 'confidence', 'confidence_label']
        html.append(table_html([{h: r.get(h, '') for h in headers} for r in open_sorted], headers))

    if closed_sorted:
        html.append('<h2>Recent closed trades</h2>')
        headers = ['time', 'ticker', 'horizon', 'recommendation', 'pl_percent', 'days_held', 'outcome', 'balance']
        html.append(table_html([{h: r.get(h, '') for h in headers} for r in closed_sorted], headers))

    html.append('</body></html>')
    path.write_text('\n'.join(html), encoding='utf-8')


def replace_original_with_backup(original: Path = JOURNAL, cleaned: Path = CLEANED) -> Path:
    if not original.exists() or not cleaned.exists():
        raise FileNotFoundError('Original or cleaned CSV missing')
    ts = datetime.now().strftime('%Y%m%d%H%M%S')
    backup = original.with_suffix(f'.bak.{ts}')
    original.replace(backup)
    cleaned.replace(original)
    return backup


def parse_args():
    import argparse
    p = argparse.ArgumentParser(description='Journal summary and utilities')
    p.add_argument('--write-clean', action='store_true', help='Write cleaned CSV (options_simulation_journal.cleaned.csv)')
    p.add_argument('--replace-original', action='store_true', help='Replace original CSV with cleaned version (creates a backup)')
    p.add_argument('--export-html', nargs='?', const='options_simulation_journal.html', help='Export an HTML report (optional path)')
    p.add_argument('--limit-open', type=int, default=10, help='Limit open trades shown')
    p.add_argument('--limit-closed', type=int, default=10, help='Limit closed trades shown')
    return p.parse_args()


def cli_main():
    args = parse_args()
    raw = read_rows()
    if not raw:
        print('No journal file found at', JOURNAL)
        return
    normalized = [normalize_row(r) for r in raw]
    agg = aggregate(normalized)

    print('\n==== Options Simulation Journal ====')
    print(f"Total rows: {agg['total']}  |  Open: {agg['open_count']}  |  Closed: {agg['closed']}")
    print(f"Win rate (closed): {agg['win_rate']:.1f}%  |  Avg P/L (closed): {agg['avg_pl']:.2f}%  |  Avg days held: {agg['avg_days_held']:.1f}")
    if agg['final_balance']:
        print(f"Final balance (last closed): ${agg['final_balance']}")

    open_trades_sorted = sorted([r for r in normalized if r.get('status') != 'CLOSED'], key=lambda x: (x.get('confidence', 0), x.get('expected_move', 0)), reverse=True)
    if open_trades_sorted:
        print('\nTop open trades:')
        headers = ['time', 'ticker', 'horizon', 'recommendation', 'spot_price', 'strike', 'expected_move', 'confidence', 'confidence_label']
        print_table([{h: r.get(h, '') for h in headers} for r in open_trades_sorted], headers, max_rows=args.limit_open)

    closed_recent = sorted([r for r in normalized if r.get('status') == 'CLOSED'], key=lambda x: x.get('time_parsed') or datetime.min, reverse=True)[:args.limit_closed]
    if closed_recent:
        print('\nRecent closed trades:')
        headers = ['time', 'ticker', 'horizon', 'recommendation', 'pl_percent', 'days_held', 'outcome', 'balance']
        print_table([{h: r.get(h, '') for h in headers} for r in closed_recent], headers, max_rows=args.limit_closed)

    if args.write_clean:
        write_clean_csv(normalized)
        print(f"Wrote cleaned CSV: {CLEANED}")

    if args.export_html:
        export_html(normalized, agg, open_limit=args.limit_open, closed_limit=args.limit_closed, path=Path(args.export_html))
        print(f"Wrote HTML report: {args.export_html}")

    if args.replace_original:
        backup = replace_original_with_backup()
        print(f"Backed up original to: {backup}")


if __name__ == '__main__':
    cli_main()
