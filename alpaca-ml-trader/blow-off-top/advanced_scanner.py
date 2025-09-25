# scanner_daemon.py
# 24/7 scanner: Stocks (Alpaca, optionable & >=$1B mkt cap) + Crypto (Coinbase)
# - Signals: Likely DOWN (fade) / Likely UP (reclaim)
# - Persists to SQLite; optional Telegram alerts
# - Lightweight (no pandas) — good on iMac 8GB

import os, time, math, sqlite3, json, requests
import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv

# ========

load_dotenv()
ALPACA_KEY_ID     = os.getenv("ALPACA_KEY_ID","PKSTNXKKPU5OHTD6GAIN")
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY","BK3iHItnViruVyNeCv3OoNO3EyhAdjei7MsfTm2C")
API_BASE  = "https://paper-api.alpaca.markets/v2"   # assets, accounts (paper ok)
DATA_BASE = "https://data.alpaca.markets/v2"        # market data v2
CB_BASE   = "https://api.exchange.coinbase.com"     # crypto candles (no key)
REFRESH_SEC = int(os.getenv("REFRESH_SEC", "900"))  # scan interval (15 mins)

HEADERS = {"APCA-API-KEY-ID": ALPACA_KEY_ID, "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY}
MKT_EXCH = {"NYSE","NASDAQ","ARCA","AMEX"}
DB_PATH = os.path.join(os.path.dirname(__file__), "signals.db")

CONFIG = {
    "stocks": {
        "opA": {"CUM_RET_MIN": 0.60, "GAP_MIN": 0.08},  # strict
        "opB": {"CUM_RET_MIN": 0.40, "GAP_MIN": 0.05},  # looser fallback
        "top_k": 150                                     # daily prefilter cap
    },
    "crypto": {
        "products": ["SOL-USD","DOGE-USD","SHIB-USD","PEPE-USD","BONK-USD","FLOKI-USD"],
        "A": {"PARABOLIC_RET": 0.18, "TR_Z_MIN": 1.8, "LOOKBACK_HRS": 48},
        "B": {"PARABOLIC_RET": 0.12, "TR_Z_MIN": 1.2, "LOOKBACK_HRS": 72}
    },
    "levels": {
        "TP_PCT": 0.08,
        "STOP_ATR_MULT": 0.8,
        "SLIPPAGE_BPS": 20
    }
}

# Optional Telegram
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN","").strip()
CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID","").strip()

# ========= UTILS =========
def iso(dt): return dt.isoformat().replace("+00:00","Z")

def vwap_from_ohlcv(o,h,l,c,v):
    num=0.0; den=0.0; out=[]
    for H,L,C,V in zip(h,l,c,v):
        tp=(H+L+C)/3.0
        VV = V if V and V>0 else 1.0
        num += tp*VV; den += VV
        out.append(num/den if den else tp)
    return out

def true_range(h,l,c):
    out=[]; prev=None
    for H,L,C in zip(h,l,c):
        tr1=H-L; tr2=abs(H-(prev if prev is not None else C)); tr3=abs(L-(prev if prev is not None else C))
        out.append(max(tr1,tr2,tr3)); prev=C
    return out

def rolling_mean(vals,n,minp=1):
    out=[]; s=0.0
    from collections import deque
    dq=deque()
    for v in vals:
        dq.append(v); s+=v
        if len(dq)>n: s-=dq.popleft()
        out.append(s/len(dq) if len(dq)>=minp else float("nan"))
    return out

def rolling_min(vals,n):
    out=[]; from collections import deque; dq=deque()
    for v in vals:
        dq.append(v)
        if len(dq)>n: dq.popleft()
        out.append(min(dq))
    return out

def zscore(vals, win=100):
    out=[]; from collections import deque; dq=deque()
    s=0.0; ss=0.0
    for v in vals:
        dq.append(v); s+=v; ss+=v*v
        if len(dq)>win:
            old=dq.popleft(); s-=old; ss-=old*old
        m=s/len(dq); var=max(0.0, ss/len(dq)-m*m); sd=var**0.5 or 1.0
        out.append((v-m)/sd)
    return out

def slip(px,bps,side):
    mult = 1.0 + (bps/10000.0)*(1 if side=="buy" else -1)
    return px*mult

def tg_send(text: str):
    if not BOT_TOKEN or not CHAT_ID: return
    try:
        requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                      json={"chat_id": CHAT_ID, "text": text, "disable_web_page_preview": True},
                      timeout=10)
    except Exception:
        pass

# ========= SQLITE =========
def init_db():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS signals (
        ts TEXT, kind TEXT, symbol TEXT, direction TEXT, score REAL, price REAL,
        tp REAL, sl REAL, notes TEXT,
        PRIMARY KEY (ts, kind, symbol, direction)
    )""")
    con.commit(); con.close()

def insert_signals(rows):
    if not rows: return 0
    con=sqlite3.connect(DB_PATH); cur=con.cursor(); n=0
    for r in rows:
        try:
            cur.execute("INSERT OR IGNORE INTO signals VALUES (?,?,?,?,?,?,?,?,?)", (
                datetime.utcnow().isoformat(timespec='seconds')+"Z",
                r["kind"], r["symbol"], r["direction"], r["score"], r["px"], r["tp"], r["sl"], r.get("notes","")
            ))
            n += cur.rowcount
        except Exception:
            pass
    con.commit(); con.close()
    return n

# ========= MARKET CAP (Yahoo cache) =========
MC_CACHE_PATH = os.path.join(os.path.dirname(__file__), "market_caps.cache.json")
MC_CACHE_TTL_DAYS = 7

def _load_mc_cache():
    try:
        with open(MC_CACHE_PATH, "r") as f:
            return json.load(f)
    except Exception:
        return {"asof":"", "caps":{}}

def _save_mc_cache(cache):
    try:
        with open(MC_CACHE_PATH, "w") as f:
            json.dump(cache, f)
    except Exception:
        pass

def fetch_market_caps_yahoo(symbols):
    """Free Yahoo quotes API (no key). Returns {symbol: market_cap_int}."""
    caps = {}
    CHUNK = 50
    base = "https://query1.finance.yahoo.com/v7/finance/quote"
    for i in range(0, len(symbols), CHUNK):
        batch = symbols[i:i+CHUNK]
        try:
            r = requests.get(base, params={"symbols": ",".join(batch)}, timeout=12)
            if r.status_code != 200:
                continue
            arr = r.json().get("quoteResponse", {}).get("result", [])
            for row in arr:
                sym = row.get("symbol")
                mc  = row.get("marketCap")
                if sym and mc:
                    caps[sym] = int(mc)
        except Exception:
            pass
        time.sleep(0.12)
    return caps

def get_market_caps(symbols):
    """Cached market caps; refresh if cache is older than TTL or symbol missing."""
    cache = _load_mc_cache()
    fresh = False
    try:
        asof = datetime.fromisoformat(cache.get("asof","").replace("Z",""))
        fresh = (datetime.utcnow() - asof) < timedelta(days=MC_CACHE_TTL_DAYS)
    except Exception:
        fresh = False
    caps = cache.get("caps", {}) if fresh else {}
    missing = [s for s in symbols if s not in caps]
    if missing:
        fetched = fetch_market_caps_yahoo(missing)
        caps.update(fetched)
        cache = {"asof": datetime.utcnow().isoformat(timespec="seconds")+"Z", "caps": caps}
        _save_mc_cache(cache)
    return {s: caps.get(s) for s in symbols}

# ========= ALPACA: STOCKS (optionable & >=$1B) =========
def list_optionable_assets():
    """
    Use Alpaca assets with attributes=options_enabled.
    Fallback to all tradable if attributes missing (paper quirk).
    """
    url = f"{API_BASE}/assets"
    # try server-side filter
    r = requests.get(url, headers=HEADERS, params={"status":"active", "attributes":"options_enabled"}, timeout=40)
    if r.status_code == 200:
        assets = r.json()
        syms = [a["symbol"] for a in assets if a.get("tradable") and a.get("exchange") in MKT_EXCH]
        if syms:
            return syms
    # fallback: all tradable
    r = requests.get(url, headers=HEADERS, params={"status":"active"}, timeout=40)
    r.raise_for_status()
    assets = r.json()
    return [a["symbol"] for a in assets if a.get("tradable") and a.get("exchange") in MKT_EXCH]

def build_universe_optionable_billion():
    """
    1) Pull optionable underlyings from Alpaca (or all tradable as fallback)
    2) Filter to market cap >= $1B (Yahoo)
    """
    syms = list_optionable_assets()
    if not syms:
        print("Universe warning: no symbols from Alpaca assets.")
        return []
    caps = get_market_caps(syms)
    keep = [s for s, mc in caps.items() if (mc is not None and mc >= 1_000_000_000)]
    print(f"Universe (optionable & >= $1B): {len(keep)} / {len(syms)}")
    return keep

def get_bars_daily(symbols, days=8):
    start = datetime.now(timezone.utc) - timedelta(days=days+7)
    url = f"{DATA_BASE}/stocks/bars"
    out={}; CHUNK=50
    for i in range(0, len(symbols), CHUNK):
        batch = symbols[i:i+CHUNK]
        params = {"symbols": ",".join(batch), "timeframe":"1Day", "start": iso(start), "limit": days+7}
        r = requests.get(url, headers=HEADERS, params=params, timeout=40)
        if r.status_code!=200: continue
        data = r.json().get("bars", {})
        for sym,bars in data.items():
            out.setdefault(sym, []).extend(bars)
        time.sleep(0.12)
    for sym in out:
        out[sym].sort(key=lambda b: b["t"])
    return out

def get_bars_15m(symbol, hours=24):
    start = datetime.now(timezone.utc) - timedelta(hours=hours)
    url = f"{DATA_BASE}/stocks/bars"
    params = {"symbols": symbol, "timeframe": "15Min", "start": iso(start), "limit": 10000}
    r = requests.get(url, headers=HEADERS, params=params, timeout=40)
    if r.status_code != 200: return []
    bars = r.json().get("bars", {}).get(symbol, [])
    bars.sort(key=lambda b: b["t"])
    return bars

def stage_a_stocks(symbols, thresholds):
    daily = get_bars_daily(symbols, days=8)
    CUM_RET_MIN = thresholds["CUM_RET_MIN"]; GAP_MIN=thresholds["GAP_MIN"]
    cands=[]
    for sym,bars in daily.items():
        if len(bars)<7: continue
        o=[b["o"] for b in bars]; h=[b["h"] for b in bars]; l=[b["l"] for b in bars]; c=[b["c"] for b in bars]
        start_close=c[-7]; prior_close=c[-2]
        cum_ret = (prior_close/start_close) - 1.0
        gap     = (o[-1]/prior_close) - 1.0
        if cum_ret >= CUM_RET_MIN and gap >= GAP_MIN:
            tr = true_range(h,l,c)
            mean_tr=sum(tr[:-1])/len(tr[:-1])
            sd_tr = ((sum((x-mean_tr)**2 for x in tr[:-1])/(len(tr[:-1])-1))**0.5) if len(tr)>2 else 1.0
            trz = (tr[-1]-mean_tr)/(sd_tr if sd_tr else 1.0)
            cands.append({"symbol":sym,"cum_ret":cum_ret,"gap":gap,"trz_daily":trz,"prior_close":prior_close})
    cands.sort(key=lambda r: (r["cum_ret"], r["gap"], r["trz_daily"]), reverse=True)
    return cands[:CONFIG["stocks"]["top_k"]]

def stage_b_stock(symbol):
    bars = get_bars_15m(symbol)
    if len(bars)<30: return []
    o=[b["o"] for b in bars]; h=[b["h"] for b in bars]; l=[b["l"] for b in bars]; c=[b["c"] for b in bars]; v=[b.get("v",0) for b in bars]
    vwap = vwap_from_ohlcv(o,h,l,c,v)

    # DOWN (fade): above VWAP earlier -> below now + structure break
    rl5 = rolling_min(l,5)
    was_above = any(c[-i] > vwap[-i] for i in range(2,7) if i<=len(c))
    vwap_loss = c[-1] < vwap[-1]
    struct_br = (len(rl5)>=2) and (c[-1] < rl5[-2])
    down_ready = bool(was_above and vwap_loss and struct_br)

    # UP trigger (reclaim)
    from collections import deque
    rh5=[]; dq=deque()
    for H in h:
        dq.append(H)
        if len(dq)>5: dq.popleft()
        rh5.append(max(dq))
    was_below = any(c[-i] < vwap[-i] for i in range(2,7) if i<=len(c))
    vwap_reclaim = c[-1] > vwap[-1]
    up_break = (len(rh5)>=2) and (c[-1] > rh5[-2])
    up_ready = bool(was_below and vwap_reclaim and up_break)

    tr = true_range(h,l,c)
    mean_tr=sum(tr[:-1])/len(tr[:-1])
    sd_tr = ((sum((x-mean_tr)**2 for x in tr[:-1])/(len(tr[:-1])-1))**0.5) if len(tr)>2 else 1.0
    intr_trz = (tr[-1]-mean_tr)/(sd_tr if sd_tr else 1.0)

    # Store data for ML
    ml_data = prepare_ml_data(bars, [{'symbol': symbol}])
    up_probability = None
    
    if ml_data:
        try:
            ml_store.store_data(ml_data)
            ml_store.update_outcomes(symbol)  # Update historical outcomes
            if ml_store.train_model(symbol):  # Only if we have enough data
                
                # Get prediction if model exists
                current_features = pd.DataFrame([ml_data[-1]])
                pred_proba = ml_store.predict(current_features)
                if pred_proba is not None:
                    up_probability = pred_proba[0][1]  # Probability of upward movement
        except Exception as e:
            print(f"ML error for {symbol}: {str(e)}")
    
    atr30 = rolling_mean(tr, 30, minp=10)[-1]
    atrv = atr30 if not math.isnan(atr30) else (c[-1]*0.01)
    px = c[-1]
    TP_PCT=CONFIG["levels"]["TP_PCT"]
    STOP_ATR_MULT=CONFIG["levels"]["STOP_ATR_MULT"]
    SLIP=CONFIG["levels"]["SLIPPAGE_BPS"]
    
    # ML boost calculations
    ml_down_boost = 0
    ml_up_boost = 0
    if 'up_probability' in locals():
        ml_down_boost = int((1 - up_probability) * 20)
        ml_up_boost = int(up_probability * 20)

    signals = []
    base_score = min(100.0, round(100.0*(0.75*max(0.0, min(1.0, (intr_trz-1.5)/2.0))) + 10, 1))
    
    if down_ready and base_score >= 50:
        final_score = min(100, base_score + ml_down_boost)
        signals.append(dict(
            kind="STOCK", symbol=symbol, direction="DOWN",
            score=final_score, px=round(px,6),
            tp=round(slip(px*(1.0-TP_PCT), SLIP, "buy"),6),
            sl=round(slip(px + STOP_ATR_MULT*atrv, SLIP, "buy"),6),
            notes=f"TRz={round(intr_trz,2)} ML={ml_down_boost:+d}"
        ))
    
    if up_ready and base_score >= 50:
        final_score = min(100, base_score + ml_up_boost)
        signals.append(dict(
            kind="STOCK", symbol=symbol, direction="UP",
            score=final_score, px=round(px,6),
            tp=round(slip(px*(1.0+TP_PCT), SLIP, "sell"),6),
            sl=round(slip(px - STOP_ATR_MULT*atrv, SLIP, "sell"),6),
            notes=f"TRz={round(intr_trz,2)} ML={ml_up_boost:+d}"
        ))
    
    return signals

def stock_scan():
    try:
        syms = build_universe_optionable_billion()
    except Exception as e:
        print("Universe build error:", e); return []
    if not syms:
        return []
    # A then B (daily prefilter)
    cands = stage_a_stocks(syms, CONFIG["stocks"]["opA"])
    if not cands:
        cands = stage_a_stocks(syms, CONFIG["stocks"]["opB"])
        if not cands: return []
    rows=[]
    for r in cands:
        rows.extend(stage_b_stock(r["symbol"]))
    return rows

# ========= COINBASE: CRYPTO =========
def fetch_candles(product_id, granularity, minutes):
    need = minutes*60//granularity
    out=[]; end=datetime.now(timezone.utc); remaining=need
    while remaining>0:
        batch=min(remaining,300)
        start=end - timedelta(seconds=batch*granularity)
        url=(f"{CB_BASE}/products/{product_id}/candles"
             f"?granularity={granularity}&start={start.isoformat()}&end={end.isoformat()}")
        r=requests.get(url, timeout=10)
        if r.status_code!=200: return []
        data=r.json(); data.sort(key=lambda x:x[0])
        for t,lo,hi,op,cl,vol in data:
            out.append({"time":t,"open":op,"high":hi,"low":lo,"close":cl,"volume":vol})
        end=start; remaining-=batch; time.sleep(0.1)
    # dedup
    ded={c["time"]:c for c in out}
    return [ded[k] for k in sorted(ded)]

def crypto_analyze_one(pid, cfg):
    minutes=cfg["LOOKBACK_HRS"]*60
    c = fetch_candles(pid, 300, minutes)  # 5m
    if not c or len(c)<60: return []
    close=[x["close"] for x in c]; high=[x["high"] for x in c]; low=[x["low"] for x in c]
    vwap_series=vwap_from_ohlcv([x["open"] for x in c], high, low, close, [x["volume"] for x in c])
    tr=true_range(high,low,close)
    atr30=rolling_mean(tr,30,minp=10)
    trz=zscore(tr,100)

    # DOWN trigger (fade)
    rl5 = rolling_min(low,5)
    was_above = any(close[-i] > vwap_series[-i] for i in range(2,7) if i<=len(close))
    vwap_loss = close[-1] < vwap_series[-1]
    struct_br = (len(rl5)>=2) and (close[-1] < rl5[-2])
    down_ready = bool(was_above and vwap_loss and struct_br)

    # UP trigger (reclaim)
    from collections import deque
    rh5=[]; dq=deque()
    for H in high:
        dq.append(H)
        if len(dq)>5: dq.popleft()
        rh5.append(max(dq))
    was_below = any(close[-i] < vwap_series[-i] for i in range(2,7) if i<=len(close))
    vwap_reclaim = close[-1] > vwap_series[-1]
    up_break = (len(rh5)>=2) and (close[-1] > rh5[-2])
    up_ready = bool(was_below and vwap_reclaim and up_break)

    # score (parabolic-ness + trigger boost)
    ret1h = (close[-1]/close[-12]-1.0) if len(close)>12 and close[-12]!=0 else 0.0
    ret24 = (close[-1]/close[-288]-1.0) if len(close)>288 and close[-288]!=0 else 0.0
    ret_comp = max(0.0, min(1.0, (max(ret1h,0.0)+max(ret24,0.0))/(0.18*1.5)))
    trz_comp = max(0.0, min(1.0, ((trz[-1]-1.8)/2.0)))
    base_score = 100.0*(0.65*ret_comp + 0.35*trz_comp)
    if (down_ready or up_ready):
        base_score = min(100.0, base_score + 10.0)
    score = round(base_score, 1)

    TP_PCT=CONFIG["levels"]["TP_PCT"]; STOP_ATR_MULT=CONFIG["levels"]["STOP_ATR_MULT"]; SLIP=CONFIG["levels"]["SLIPPAGE_BPS"]
    px = close[-1]; atrv=atr30[-1] if not math.isnan(atr30[-1]) else px*0.01

    out=[]
    if down_ready and score>=50:
        out.append(dict(kind="CRYPTO", symbol=pid, direction="DOWN",
                        score=score, px=round(px,6),
                        tp=round(slip(px*(1.0-TP_PCT), SLIP, "buy"),6),
                        sl=round(slip(px + STOP_ATR_MULT*atrv, SLIP, "buy"),6),
                        notes=f"TRz={round(trz[-1],2)}"))
    if up_ready and score>=50:
        out.append(dict(kind="CRYPTO", symbol=pid, direction="UP",
                        score=score, px=round(px,6),
                        tp=round(slip(px*(1.0+TP_PCT), SLIP, "sell"),6),
                        sl=round(slip(px - STOP_ATR_MULT*atrv, SLIP, "sell"),6),
                        notes=f"TRz={round(trz[-1],2)}"))
    return out

def crypto_scan():
    prods = CONFIG["crypto"]["products"]
    hits=[]
    # A then B fallback
    for pid in prods:
        hits.extend(crypto_analyze_one(pid, CONFIG["crypto"]["A"]))
    if hits: return hits
    for pid in prods:
        hits.extend(crypto_analyze_one(pid, CONFIG["crypto"]["B"]))
    return hits

# ========= ML Integration =========
from ml_data_store import MLDataStore
import pandas as pd
import numpy as np

# Initialize ML data store
ml_store = MLDataStore(DB_PATH)

def prepare_ml_data(bars, signals):
    if not bars:
        return None
    
    data = []
    for bar in bars:
        row = {
            'timestamp': bar['t'],
            'symbol': signals[0]['symbol'] if signals else None,
            'open': bar['o'],
            'high': bar['h'],
            'low': bar['l'],
            'close': bar['c'],
            'volume': bar.get('v', 0),
            'vwap': sum([bar['h'], bar['l'], bar['c']]) / 3,  # Simple VWAP approximation
            'rsi': None,  # Will be calculated in bulk
            'atr': None,  # Will be calculated in bulk
            'trend_direction': None,
            'outcome': None
        }
        data.append(row)
    
    # Calculate indicators in bulk
    df = pd.DataFrame(data)
    df['returns'] = df['close'].pct_change()
    df['rsi'] = calculate_rsi(df['returns'])
    df['atr'] = calculate_atr(df)
    
    return df.to_dict('records')

def calculate_rsi(returns, periods=14):
    gains = returns.copy()
    losses = returns.copy()
    gains[gains < 0] = 0
    losses[losses > 0] = 0
    avg_gain = gains.rolling(window=periods).mean()
    avg_loss = abs(losses.rolling(window=periods).mean())
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    return rsi

def calculate_atr(df, periods=14):
    high = df['high']
    low = df['low']
    close = df['close']
    
    tr1 = high - low
    tr2 = abs(high - close.shift())
    tr3 = abs(low - close.shift())
    
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(window=periods).mean()
    return atr

# ========= MAIN LOOP =========
def main():
    init_db()
    if not ALPACA_KEY_ID or not ALPACA_SECRET_KEY:
        print("Warning: No Alpaca keys set; stocks scan will be skipped.")
    while True:
        print("="*72); print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Scanning…")
        rows=[]
        # crypto always
        try:
            rows.extend(crypto_scan())
        except Exception as e:
            print("Crypto error:", e)
        # stocks if keys present
        if ALPACA_KEY_ID and ALPACA_SECRET_KEY:
            try:
                rows.extend(stock_scan())
            except Exception as e:
                print("Stock error:", e)

        if rows:
            # dedupe keep highest score per (kind,symbol,direction)
            final={}
            for r in rows:
                k=(r["kind"], r["symbol"], r["direction"])
                if k not in final or r["score"]>final[k]["score"]:
                    final[k]=r
            final_rows=sorted(final.values(), key=lambda x:x["score"], reverse=True)
            for fr in final_rows:
                line = f"{fr['kind']:6s} | {fr['symbol']:10s} | {fr['direction']:4s} | score {fr['score']:5.1f} | px {fr['px']:<10} | TP {fr['tp']:<10} | SL {fr['sl']:<10} | {fr['notes']}"
                print(line)
                tg_send(f"{fr['kind']} {fr['symbol']} {fr['direction']} | score {fr['score']} | px {fr['px']}")
            insert_signals(final_rows)
        else:
            print("No signals.")
        time.sleep(REFRESH_SEC)

if __name__ == "__main__":
    main()
# ========= END OF FILE =========