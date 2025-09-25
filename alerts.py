# rotation_hedges_scan.py
# Core + Hedges with Sector Rotation / Relative-Strength overlay.
# Horizons: Short (1–2m), Long (6–9m), Weekly (5d), 0DTE (today).

import os, csv, time, math, requests
from datetime import datetime, timezone, timedelta

# ================== CONFIG ==================
ALPACA_API_KEY    = "PKW2ZDYV1F0P090ZRB4D"
ALPACA_SECRET_KEY = "SyaGGbu3avLwopFwi7wgDrwIbXi8eXfaVUgt3VbL"
BASE_DATA_URL     = "https://data.alpaca.markets/v2"  # Market data endpoint
TRADING_URL       = "https://paper-api.alpaca.markets/v2"  # Trading endpoint
HEADERS = {"APCA-API-KEY-ID": ALPACA_API_KEY, "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY}

# Core equities (growth/large-cap)
CORE_TICKERS  = ["QQQ","SPY","TSLA","AAPL","META","PLTR","UNH","IREN"]

# (Hedge/inverse/defensive lists removed per user request)

# Behavior toggles
WARN_DIVERGENCE     = True      # warn when inverse doesn't oppose underlying
MIRROR_INVERSES     = False     # force inverse stance to oppose underlying if True
APPLY_CONF_TO_KELLY = True      # scale Kelly by confidence

# Risk/valuation
RISK_FREE_RATE  = 0.05
VOL_FLOOR       = 0.15          # floor on hist vol for BS model
MAX_FRACTION    = 0.20          # Kelly cap (20%)

# Journal & cadence
LOG_FILE        = "options_simulation_journal.csv"
START_BALANCE   = 1000.0
DAYS_TO_CLOSE   = 7

# Auto-refresh (good for 0DTE) — 15 minutes
RUN_HOURLY      = True
HOUR_INTERVAL_S = 900

# Aggressiveness knob (1..5)
AGGRESSIVE_LEVEL = 3
# ============================================

# ---------- helpers ----------
def f2(x): return f"{x:.2f}"
def f4(x): return f"{x:.4f}"
def clamp(x, lo, hi): return max(lo, min(hi, x))
def last(lst): return lst[-1] if lst else None
def mean(lst): return sum(lst)/float(len(lst)) if lst else 0.0
def stdev(lst):
    if not lst: return 0.0
    m = mean(lst); return math.sqrt(sum((x-m)**2 for x in lst)/float(len(lst)))
def to_float(x, d=0.0):
    try: return float(x)
    except: return d
def ema(values, span):
    if not values: return None
    a = 2.0/(span+1.0); e = values[0]
    for v in values[1:]: e = a*v + (1-a)*e
    return e
def rsi(values, period=14):
    if len(values) < period+1: return None
    gains=0.0; losses=0.0
    for i in range(1, period+1):
        d = values[-i]-values[-i-1]
        if d>=0: gains+=d
        else: losses+=-d
    ag=gains/period; al=losses/period if losses!=0 else 1e-9
    rs=ag/al; return 100.0 - (100.0/(1.0+rs))
def true_range(highs, lows, closes):
    trs=[]; 
    for i in range(1,len(closes)):
        trs.append(max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1])))
    return trs
def atr(highs, lows, closes, period=14):
    trs = true_range(highs, lows, closes)
    if len(trs) < period: return None
    return sum(trs[-period:]) / float(period)
def bollinger(values, period=20, num_std=2.0):
    if len(values) < period: return None, None, None
    w=values[-period:]; m=mean(w); sd=stdev(w); return m-num_std*sd, m, m+num_std*sd

# strikes
def round_strike(x):
    if x<25: step=0.5
    elif x<200: step=1.0
    else: step=5.0
    return round(x/step)*step
def suggest_strikes(spot, exp_move, stance, mode="std"):
    if mode == "0dte":
        if stance == "PUT":
            return (
                round_strike(spot + 0.15 * exp_move),
                round_strike(spot),
                round_strike(spot - 0.30 * exp_move)
            )
        else:
            return (
                round_strike(spot - 0.25 * exp_move),
                round_strike(spot + 0.5 * exp_move),
                round_strike(spot + 1.0 * exp_move)
            )
    # Add default behavior for other modes if needed
    # Example:
    return (
        round_strike(spot - 0.10 * exp_move),
        round_strike(spot),
        round_strike(spot + 0.10 * exp_move)
    )

# Alpaca REST
def get_daily_bars(symbol, limit=252):
    """Fetch daily bars from Alpaca; fall back to yfinance if unavailable."""
    # Try Alpaca first
    try:
        end_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        start_date = (datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) - 
                     timedelta(days=limit)).strftime("%Y-%m-%d")
        url = f"{BASE_DATA_URL}/stocks/{symbol}/bars"
        params = {"timeframe": "1Day", "start": start_date, "end": end_date, "limit": limit}
        r = requests.get(url, headers=HEADERS, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        bars = data.get("bars", [])
        return bars
    except Exception as e:
        print(f"Alpaca daily bars unavailable for {symbol}: {e}")

    # Fall back to yfinance if available
    try:
        import yfinance as yf
        df = yf.Ticker(symbol).history(period=f"{limit}d", interval="1d", auto_adjust=False)
        if df is None or df.empty:
            return []
        bars = []
        for idx, row in df.iterrows():
            bars.append({
                't': idx.isoformat(),
                'o': float(row['Open']),
                'h': float(row['High']),
                'l': float(row['Low']),
                'c': float(row['Close']),
                'v': int(row['Volume']) if not (row['Volume'] is None) else 0
            })
        return bars
    except Exception:
        return []
def get_intraday_bars(symbol, timeframe="5Min", limit=78):
    """Fetch intraday bars; fall back to yfinance using 5m/1m where available."""
    try:
        url=f"{BASE_DATA_URL}/stocks/{symbol}/bars"
        params={"timeframe":timeframe,"limit":int(limit)}
        r=requests.get(url,headers=HEADERS,params=params,timeout=30); r.raise_for_status()
        return r.json().get("bars",[])
    except Exception as e:
        print(f"Alpaca intraday unavailable for {symbol}: {e}")
    # yfinance fallback
    try:
        import yfinance as yf
        interval = '5m' if timeframe.lower().startswith('5') else '1m'
        df = yf.Ticker(symbol).history(period='7d', interval=interval, auto_adjust=False)
        bars = []
        for idx, row in df.iterrows():
            bars.append({'t': idx.isoformat(), 'o': float(row['Open']), 'h': float(row['High']), 'l': float(row['Low']), 'c': float(row['Close']), 'v': int(row['Volume']) if not (row['Volume'] is None) else 0})
        return bars
    except Exception:
        return []
def latest_close(symbol):
    b=get_daily_bars(symbol,2)
    if not b:
        return None
    # return the most recent close
    return b[-1]["c"] if isinstance(b, list) and b else None

# Black–Scholes
SQRT2PI=math.sqrt(2.0*math.pi)
def norm_cdf(x): return 0.5*(1.0+math.erf(x/math.sqrt(2.0)))
def norm_pdf(x): return math.exp(-0.5*x*x)/SQRT2PI
def black_scholes_greeks(S,K,T,r,sigma,option_type="call"):
    sigma=max(float(sigma),1e-8); T=max(float(T),1e-8); S=float(S); K=float(K); r=float(r)
    d1=(math.log(S/K)+(r+0.5*sigma*sigma)*T)/(sigma*math.sqrt(T)); d2=d1 - sigma*math.sqrt(T)
    if option_type=="call":
        price=S*norm_cdf(d1)-K*math.exp(-r*T)*norm_cdf(d2); delta=norm_cdf(d1)
    else:
        price=K*math.exp(-r*T)*norm_cdf(-d2)-S*norm_cdf(-d1); delta=-norm_cdf(-d1)
    gamma=norm_pdf(d1)/(S*sigma*math.sqrt(T))
    theta=-(S*norm_pdf(d1)*sigma)/(2*math.sqrt(T)) - r*K*math.exp(-r*T)*(norm_cdf(d2) if option_type=="call" else norm_cdf(-d2))
    vega=S*norm_pdf(d1)*math.sqrt(T)
    return price,delta,gamma,theta,vega

# Kelly
def kelly_fraction(p, b, cap=MAX_FRACTION):
    if b == 0:
        return 0.0
    q = 1.0 - p
    f = (b*p - q)/b if b != 0 else 0.0
    return max(0.0, min(float(f), float(cap)))
# Aggressiveness maps
def aggressiveness_params(level):
    L=max(1,min(5,int(level)))
    rsi2_thr = 98 - (L-1)*3.25
    bb_std   = 2.5 - (L-1)*0.25
    stretch_mult = 3.0 - (L-1)*0.375
    ct_size_mult = 0.3 + (L-1)*0.1
    short_months = 1 if L>=4 else 2
    long_months  = 9 if L<=2 else 6
    return rsi2_thr, bb_std, stretch_mult, ct_size_mult, short_months, long_months

# ===== Relative Strength / Rotation layer =====
def rel_strength_vs_qqq(ticker_bars, qqq_bars, lookback=20):
    if len(ticker_bars)<lookback+1 or len(qqq_bars)<lookback+1: return 0.0, 1.0, 0.0
    t = [b["c"] for b in ticker_bars][-lookback-1:]; q = [b["c"] for b in qqq_bars][-lookback-1:]
    r_t = (t[-1]-t[0])/t[0]; r_q = (q[-1]-q[0])/q[0]
    rs = r_t - r_q  # positive => outperforming QQQ
    # simple beta/corr using returns
    rt=[math.log(t[i]/t[i-1]) for i in range(1,len(t))]
    rq=[math.log(q[i]/q[i-1]) for i in range(1,len(q))]
    m_rt=mean(rt); m_rq=mean(rq)
    cov=sum((rt[i]-m_rt)*(rq[i]-m_rq) for i in range(len(rt)))/len(rt)
    var_q=sum((x-m_rq)**2 for x in rq)/len(rq)
    beta = cov/var_q if var_q>0 else 1.0
    corr = cov/(stdev(rt)*stdev(rq)) if (stdev(rt)>0 and stdev(rq)>0) else 0.0
    return rs, beta, corr

def rotation_tilt(ticker, stance, breadth_majority, rs, beta, corr):
    """Return possibly adjusted stance and a note, based on rotation signals."""
    note = ""
    # baseline: if market is bearish (PUT majority), defensives with +RS and low beta tilt CALL
    if breadth_majority == "PUT":
        # If the ticker is outperforming (positive RS) and has low beta, tilt to CALL.
        # This removes the previous external DEFENSIVE_SET dependency.
        if rs > 0.0 and beta < 0.8:
            stance = "CALL"
            note = "Rotation tilt: Outperformer vs QQQ with low beta, flipping to CALL."
    # You can add more rotation logic here as needed
    return stance, note
# Confidence score (same blend as before)
def confidence_score(stance, used_delta, ema50, ema200, atr14, rsi2, rsi2_thr,
                     bb_mid, bb_upper, stretch_mult, base_trend_bull, hv,
                     breadth_frac, flips_last_3, inv_align_bonus=0.0, rs_bonus=0.0):
    S_delta=clamp(abs(used_delta),0,1)
    if ema50 is not None and ema200 is not None:
        dist=abs(ema50-ema200)
        scale=atr14 if (atr14 and atr14>0) else max(1e-6, abs(ema200)*0.01)
        S_trend=math.tanh((dist/scale)/2.0)
    else:
        S_trend=0.5
    r1=clamp(((rsi2 - rsi2_thr)/10.0), 0, 1) if (rsi2 and rsi2_thr and stance=="PUT" and base_trend_bull) else 0.0

    r2=1.0 if (bb_upper and stance=="PUT" and base_trend_bull) else 0.0
    r3=0.0
    if atr14 and atr14>0 and bb_mid and stance=="PUT" and base_trend_bull:
        stretch=abs((ema50 if ema50 is not None else bb_mid) - bb_mid)
        r3=clamp(stretch/(stretch_mult*atr14),0,1)
    cnt=(1 if r1>0 else 0)+(1 if r2>0 else 0)+(1 if r3>0 else 0)
    S_rev=(r1+r2+r3)/cnt if cnt>0 else 0.0
    S_rev = S_rev if (stance=="PUT" and base_trend_bull) else (1.0-S_rev)
    S_breadth=clamp(breadth_frac,0,1); S_cons=clamp(1.0-(flips_last_3/3.0),0,1)
    S_vol=clamp(hv/(2.0*VOL_FLOOR),0,1) if hv>=VOL_FLOOR else 0.4
    # bonuses: inverse sanity + relative strength
    align = clamp(0.5 + inv_align_bonus + rs_bonus, 0.0, 1.0)
    w_delta=0.24; w_trend=0.20; w_rev=0.14; w_breadth=0.14; w_cons=0.10; w_vol=0.10; w_align=0.08
    raw = (w_delta*S_delta + w_trend*S_trend + w_rev*S_rev + w_breadth*S_breadth +
           w_cons*S_cons + w_vol*S_vol + w_align*align)
    conf = int(round(clamp(raw,0,1)*100))
    label = "Strong" if conf>=80 else ("Medium" if conf>=60 else ("Cautious" if conf>=40 else "Low"))
    return conf,label
# CSV I/O
CSV_FIELDS=["time","ticker","horizon","spot_price","trend","recommendation","strike",
            "fair_value","delta","theta","kelly_fraction","expected_move","eta_days",
            "confidence","confidence_label","narrative","status","pl_percent","days_held","outcome","balance"]
def append_row(row):
    exists=os.path.exists(LOG_FILE)
    with open(LOG_FILE,"a",newline="") as f:
        w=csv.DictWriter(f,fieldnames=CSV_FIELDS); 
        if not exists: w.writeheader()
        w.writerow(row)
def read_all_rows():
    if not os.path.exists(LOG_FILE): return []
    with open(LOG_FILE,"r",newline="") as f: return list(csv.DictReader(f))
def update_performance(days_later=DAYS_TO_CLOSE):
    rows=read_all_rows()
    if not rows: print("No journal yet."); return
    
    # Initialize closed trades and related variables first
    closed=[r for r in rows if r.get("status")=="CLOSED"]
    wins=[r for r in closed if r["outcome"]=="WIN"]
    avg_pl=mean([to_float(r["pl_percent"]) for r in closed])
    wr=(len(wins)/len(closed))*100.0 if closed else 0.0
    
    balances=[to_float(r.get("balance","")) for r in rows if r.get("balance")]
    balance=balances[-1] if balances else START_BALANCE
    any_closed=False
    
    for r in rows:
        if r.get("status")=="CLOSED": continue
        try:
            entry_time=datetime.strptime(r["time"],"%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            cp=float(latest_close(r["ticker"]))  # Get current price
            spot_entry=to_float(r["spot_price"])
            pl=((cp-spot_entry)/spot_entry)*100.0 if r["recommendation"]=="CALL" else ((spot_entry-cp)/spot_entry)*100.0
            days_held=(datetime.now(timezone.utc)-entry_time).days
            if days_held < days_later: continue  # Skip if not enough time passed
            
            fraction=to_float(r.get("kelly_fraction"),0.0)
            trade_size=balance*fraction
            profit_loss=trade_size*(pl/100.0)
            balance+=profit_loss
            
            r["status"]="CLOSED"
            r["pl_percent"]=f2(pl)
            r["days_held"]=str(days_held)
            r["outcome"]="WIN" if pl>0 else "LOSS"
            r["balance"]=f2(balance)
            any_closed=True
        except Exception as e:
            print(f"Error processing trade {r.get('ticker')}: {str(e)}")
            continue
    
    if any_closed:
        with open(LOG_FILE,"w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=CSV_FIELDS)
            w.writeheader()
            for r in rows: w.writerow(r)
        
        # Recalculate stats after closing trades
        closed=[r for r in rows if r.get("status")=="CLOSED"]
        if closed:
            wins=[r for r in closed if r["outcome"]=="WIN"]
            avg_pl=mean([to_float(r["pl_percent"]) for r in closed])
            final_balance=to_float(closed[-1]["balance"])
            wr=(len(wins)/len(closed))*100.0
            print("\nPerformance Summary")
            print(f"Start ${f2(START_BALANCE)} | Current ${f2(final_balance)} | Closed {len(closed)} | Win rate {f2(wr)}% | Avg P/L {f2(avg_pl)}%")
def build_pack(closes, highs, lows, bb_std):
    S = float(last(closes))
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1] > 0]
    hv = stdev(rets) * math.sqrt(252.0) if rets else 0.0001
    if hv < VOL_FLOOR:
        hv = VOL_FLOOR
    ema50 = ema(closes[-60:], 50)
    ema200 = ema(closes[-250:], 200)
    base_trend_bull = (S >= mean(closes[-20:])) if (ema50 is None or ema200 is None) else (ema50 > ema200)
    bb_lower, bb_mid, bb_upper = bollinger(closes, 20, bb_std)
    rsi14 = rsi(closes, 14)
    rsi2 = rsi(closes, 2)
    atr14 = atr(highs, lows, closes, 14)
    return locals()

def horizon_params(aggressive_level):
    rsi2_thr, bb_std, stretch_mult, ct_size_mult, short_months, long_months = aggressiveness_params(aggressive_level)
    return {
        "short": {"months":short_months, "mode":"short", "kelly_trim":1.0, "ct_mult":ct_size_mult},
        "long":  {"months":long_months,  "mode":"long",  "kelly_trim":1.0, "ct_mult":ct_size_mult},
        "weekly":{"days":5,         "mode":"weekly","kelly_trim":0.5,  "ct_mult":ct_size_mult},
        "0dte": {"days":1,         "mode":"0dte",  "kelly_trim":0.25, "ct_mult":ct_size_mult},
        "ind":  {"rsi2_thr":rsi2_thr,"bb_std":bb_std,"stretch_mult":stretch_mult}
    }
    

# (Remove this erroneous function definition entirely)

def bs_prices(S, hv, months=None, days=None):
    T = (months/12.0) if months else (days/252.0)
    exp_move = S*hv*math.sqrt(T)
    strike_ref = int(round(S*1.20,0))
    c = black_scholes_greeks(S, strike_ref, T, RISK_FREE_RATE, hv, "call")
    p = black_scholes_greeks(S, strike_ref, T, RISK_FREE_RATE, hv, "put")
    return T, exp_move, strike_ref, c, p

def decide_stance(ticker, horizon, pack, params, reversion_bear):
    base_trend_bull = pack["base_trend_bull"]
    mode = params["mode"]; note=""
    if mode=="short":
        if reversion_bear and base_trend_bull: stance="PUT"; note=" Mean-reversion fade (overbought)."
        else: stance="CALL" if base_trend_bull else "PUT"; note=" Short-term trend follow."
    elif mode=="long":
        stance="CALL" if base_trend_bull else "PUT"; note=" Long-term trend follow."
    elif mode=="weekly":
        stance="CALL" if base_trend_bull else "PUT"; note=" Weekly follow (5d)."
        if reversion_bear and base_trend_bull: stance="PUT"; note=" Weekly fade setup."
    else:  # 0dte
        # add VWAP flavor
        ibars=get_intraday_bars(ticker,"5Min",78)
        vwap = None
        if ibars:
            num=0.0; den=0.0
            for b in ibars:
                p=(b["h"]+b["l"]+b["c"])/3.0; v=b.get("v",0.0)
                num += p*v; den += v
            vwap = (num/den) if den>0 else None
        if vwap is None:
            stance="CALL" if base_trend_bull else "PUT"; note=" 0DTE (no VWAP), using daily trend."
        else:
            above = pack["S"] >= vwap
            if base_trend_bull and above: stance="CALL"; note=" 0DTE: trend up + above VWAP."
            elif (not base_trend_bull) and (not above): stance="PUT"; note=" 0DTE: trend down + below VWAP."
            else:
                stance="CALL" if base_trend_bull else "PUT"; note=" 0DTE: mixed (trend vs VWAP)."
    return stance, note

def summarize(ticker, stance, pack, strike_ref, c, p, exp_move, months, days, extra_note):
    eta = 1 if days else int(round(((months or 2)*21)/2.0))
    # Greeks text
    (cprice, cdelta, cgamma, ctheta, cvega) = c
    (pprice, pdelta, pgamma, ptheta, pvega) = p
    if stance=="CALL":
        g = f"Fair={f2(cprice)} @ K={int(round(strike_ref))}. Greeks Delta={f2(cdelta)} Gamma={f4(cgamma)} Theta={f4(ctheta)} Vega={f2(cvega)}."
    else:
        g = f"Fair={f2(pprice)} @ K={int(round(strike_ref))}. Greeks Delta={f2(pdelta)} Gamma={f4(pgamma)} Theta={f4(ptheta)} Vega={f2(pvega)}."
    nar = (f"Signal: BUY {stance} on {ticker} | Price ${f2(pack['S'])} | Trend "
           f"{'bullish' if pack['base_trend_bull'] else 'bearish'} "
           f"(EMA50{'>' if pack['base_trend_bull'] else '<'}{f2(pack['ema200']) if pack['ema200'] else 'NA'} vs EMA200). "
           f"RSI14={f2(pack['rsi14']) if pack['rsi14'] else 'NA'} RSI2={f2(pack['rsi2']) if pack['rsi2'] else 'NA'}. "
           f"{g} ExpectedMove(1s)~${f2(exp_move)} in ~{eta}d." + extra_note)
    # strikes
    mode = "0dte" if days==1 else ("weekly" if days==5 else "std")
    s1, s2, s3 = suggest_strikes(pack["S"], exp_move, stance, mode=mode)
    nar += f" Strikes -> Safer:{s1}  Balanced:{s2}  Aggressive:{s3}"
    return nar, eta

# ===== Main per-ticker routine =====
def process_ticker_all(ticker, params, breadth_majority, breadth_frac, qqq_bars):
    bars=get_daily_bars(ticker,252)
    if not bars: 
        print(f"{ticker}: No data."); return
    closes=[b["c"] for b in bars]; highs=[b["h"] for b in bars]; lows=[b["l"] for b in bars]
    ind = params["ind"]
    pack = build_pack(closes, highs, lows, ind["bb_std"])
    # reversion trigger
    reversion_bear=False
    if pack["rsi2"] is not None and pack["rsi2"] >= ind["rsi2_thr"]: reversion_bear=True
    if pack["S"] and pack["S"]> (bollinger(closes,20,ind["bb_std"])[2] or 1e9): reversion_bear=True
    if pack["atr14"] is not None and bollinger(closes,20,ind["bb_std"])[1] is not None:
        if abs(pack["S"]-bollinger(closes,20,ind["bb_std"])[1]) > ind["stretch_mult"]*pack["atr14"]: reversion_bear=True

    # RS / beta vs QQQ
    rs, beta, corr = rel_strength_vs_qqq(bars, qqq_bars, lookback=20)

    # produce signals for all horizons
    for hz in ("short","long","weekly","0dte"):
        hp = params[hz]
        months = hp.get("months"); days = hp.get("days")
        T, exp_move, strike_ref, c, p = bs_prices(pack["S"], pack["hv"], months=months, days=days)
        stance, note = decide_stance(ticker, hz, pack, hp, reversion_bear)
        rs_bonus = 0.0  # Initialize rs_bonus before it's used

        # inverse sanity & rotation tilt
        inv_bonus = 0.0
        conf, label = confidence_score(
            stance,
            c[1] if stance == "CALL" else p[1],
            pack["ema50"],
            pack["ema200"],
            pack["atr14"],
            pack["rsi2"],
            ind["rsi2_thr"],
            pack["bb_mid"],
            pack["bb_upper"],
            ind["stretch_mult"],
            pack["base_trend_bull"],
            pack["hv"],
            breadth_frac,
            flips_in_last_3(ticker, hz, stance),
            inv_bonus,
            rs_bonus
        )
        nar, eta = summarize(ticker, stance, pack, strike_ref, c, p, exp_move, months, days, note)
        # rotation tilt (may flip stance)
        stance_before = stance
        stance, rot_note = rotation_tilt(ticker, stance, breadth_majority, rs, beta, corr)
        note += (" " + rot_note) if rot_note else ""
        rs_bonus = +0.04 if rot_note else 0.0  # small confidence bump when rotation triggers

        nar, eta = summarize(ticker, stance, pack, strike_ref, c, p, exp_move, months, days, note)
        append_row({
            "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "ticker": ticker,
            "horizon": hz,
            "spot_price": f2(pack["S"]),
            "trend": "bullish" if pack["base_trend_bull"] else "bearish",
            "recommendation": stance,
            "strike": str(strike_ref),
            "fair_value": f2(c[0] if stance == "CALL" else p[0]),
            "delta": f2(c[1] if stance == "CALL" else p[1]),
            "theta": f2(c[3] if stance == "CALL" else p[3]),
            "kelly_fraction": f2(kelly_fraction(conf / 100.0, abs(c[1] if stance == "CALL" else p[1])) if APPLY_CONF_TO_KELLY else f2(MAX_FRACTION)),
            "expected_move": f2(exp_move),
            "eta_days": str(eta),
            "confidence": str(conf),
            "confidence_label": label,
            "narrative": nar,
            "status": "OPEN",
            "pl_percent": "",
            "days_held": "",
            "outcome": "",
            "balance": ""
        })

def flips_in_last_3(ticker, horizon, this_stance):
    rows = read_all_rows()
    recs = [r["recommendation"] for r in rows if r.get("ticker")==ticker and r.get("horizon")==horizon]
    recs = recs[-3:]
    flips = 0
    for i in range(1,len(recs)):
        if recs[i] != recs[i-1]: flips += 1
    return flips

# ===== top-level run =====
def run_all_once():
    print("="*78)
    print(" Core + Hedges Option Signals — Rotation & Relative Strength Overlay ")
    print(f" Aggressive:{AGGRESSIVE_LEVEL} | Vol floor:{int(VOL_FLOOR*100)}% | Max Kelly:{int(MAX_FRACTION*100)}% | Conf→Kelly:{APPLY_CONF_TO_KELLY}")
    print("="*78)
    hp = horizon_params(AGGRESSIVE_LEVEL)

    # breadth from core short trend
    short_stances=[]
    for t in CORE_TICKERS:
        b=get_daily_bars(t,252); cl=[x["c"] for x in b]
        if not cl: continue
        S=cl[-1]; e50=ema(cl[-60:],50); e200=ema(cl[-250:],200)
        base_up = (S>=mean(cl[-20:])) if (e50 is None or e200 is None) else (e50>e200)
        short_stances.append("CALL" if base_up else "PUT")
    breadth_majority = "CALL" if short_stances.count("CALL")>=short_stances.count("PUT") else "PUT"
    breadth_frac = max(short_stances.count(breadth_majority),1)/float(max(len(short_stances),1))

    # fetch QQQ bars once for RS
    qqq_bars = get_daily_bars("QQQ", 252)

    # core tickers
    for t in CORE_TICKERS:
        process_ticker_all(t, hp, breadth_majority, breadth_frac, qqq_bars)

    # hedges/inverses/defensives removed per configuration

    update_performance(DAYS_TO_CLOSE)

# ===== entry =====
if __name__ == "__main__":
    if RUN_HOURLY:
        while True:
            run_all_once()
            print(f"\nSleeping {HOUR_INTERVAL_S//60} minutes...\n")
            time.sleep(HOUR_INTERVAL_S)
    else:
        run_all_once()