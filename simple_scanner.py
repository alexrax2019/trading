import math
import requests
from datetime import datetime, timezone, timedelta
import numpy as np
import sys

# Fallback data source
try:
    import yfinance as yf
    YFINANCE_AVAILABLE = True
except Exception:
    YFINANCE_AVAILABLE = False

# Configuration
ALPACA_API_KEY = "PKW2ZDYV1F0P090ZRB4D"
ALPACA_SECRET_KEY = "SyaGGbu3avLwopFwi7wgDrwIbXi8eXfaVUgt3VbL"
BASE_DATA_URL = "https://data.alpaca.markets/v2"  # Market data endpoint
TRADING_URL = "https://paper-api.alpaca.markets/v2"  # Paper trading endpoint
HEADERS = {
    "APCA-API-KEY-ID": ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY
}

# Tickers to scan
TICKERS = ["SPY", "QQQ", "AAPL", "MSFT", "GOOGL", "TSLA", "META", "NVDA", "AMD"]

# Time horizons in trading days
HORIZONS = {
    "1_week": 5,
    "1_month": 21,
    "3_months": 63,
    "6_months": 126
}

# Risk-free rate (approximate 1-year Treasury rate)
RISK_FREE_RATE = 0.05

def get_market_data(symbol, limit=252):
    """Fetch daily bars preferring Alpaca market-data; fall back to yfinance if needed.

    Returns list of bars in the shape used elsewhere: dicts with keys 'o','h','l','c','v','t'.
    """
    # First try Alpaca data API
    try:
        end_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        start_date = (datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) - 
                     timedelta(days=limit)).strftime("%Y-%m-%d")
        url = f"{BASE_DATA_URL}/stocks/{symbol}/bars"
        params = {"timeframe": "1Day", "start": start_date, "end": end_date, "limit": limit}
        response = requests.get(url, headers=HEADERS, params=params, timeout=20)
        response.raise_for_status()
        data = response.json()
        bars = data.get("bars", [])
        if bars:
            # Normalize time string to simple date/time and return
            return bars
    except Exception as e:
        # Print short debug message and fall back
        print(f"Alpaca data unavailable for {symbol}: {str(e)}")

    # Fall back to yfinance if available
    if YFINANCE_AVAILABLE:
        try:
            tk = yf.Ticker(symbol)
            df = tk.history(period=f"{limit}d", interval="1d", auto_adjust=False)
            if df is None or df.empty:
                print(f"yfinance returned no data for {symbol}")
                return []
            bars = []
            for idx, row in df.iterrows():
                # row values may be numpy scalars; convert safely
                o = row.get("Open") if "Open" in row.index else row["open"]
                h = row.get("High") if "High" in row.index else row["high"]
                l = row.get("Low") if "Low" in row.index else row["low"]
                c = row.get("Close") if "Close" in row.index else row["close"]
                v = row.get("Volume") if "Volume" in row.index else row["volume"]
                try:
                    o = float(o)
                    h = float(h)
                    l = float(l)
                    c = float(c)
                    v = int(v) if not np.isnan(v) else 0
                except Exception:
                    continue
                bars.append({
                    "t": idx.isoformat(),
                    "o": o,
                    "h": h,
                    "l": l,
                    "c": c,
                    "v": v
                })
            return bars
        except Exception as e:
            print(f"yfinance fallback failed for {symbol}: {str(e)}")

    print(f"No market data available for {symbol}")
    return []

def calculate_volatility(closes):
    """Calculate historical volatility from closing prices"""
    if len(closes) < 2:
        return None
    
    returns = np.log(np.array(closes[1:]) / np.array(closes[:-1]))
    daily_vol = np.std(returns)
    annual_vol = daily_vol * np.sqrt(252)
    return annual_vol

def black_scholes(S, K, T, r, sigma, option_type="call"):
    """
    Calculate Black-Scholes option price and greeks
    S: Current stock price
    K: Strike price
    T: Time to expiration (in years)
    r: Risk-free rate
    sigma: Volatility
    """
    T = max(T, 1e-8)  # Prevent division by zero
    sigma = max(sigma, 1e-8)
    
    d1 = (math.log(S/K) + (r + 0.5 * sigma**2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    
    if option_type == "call":
        price = S * norm_cdf(d1) - K * math.exp(-r * T) * norm_cdf(d2)
        delta = norm_cdf(d1)
    else:
        price = K * math.exp(-r * T) * norm_cdf(-d2) - S * norm_cdf(-d1)
        delta = -norm_cdf(-d1)
        
    gamma = norm_pdf(d1) / (S * sigma * math.sqrt(T))
    theta = -(S * norm_pdf(d1) * sigma) / (2 * math.sqrt(T))
    theta -= r * K * math.exp(-r * T) * (norm_cdf(d2) if option_type == "call" else norm_cdf(-d2))
    vega = S * norm_pdf(d1) * math.sqrt(T)
    
    return {
        "price": price,
        "delta": delta,
        "gamma": gamma,
        "theta": theta,
        "vega": vega
    }

def norm_cdf(x):
    """Cumulative distribution function for the standard normal distribution"""
    return (1.0 + math.erf(x / math.sqrt(2.0))) / 2.0

def norm_pdf(x):
    """Probability density function for the standard normal distribution"""
    return math.exp(-x*x/2.0) / math.sqrt(2.0*math.pi)

def suggest_strikes(spot, volatility, days):
    """Suggest strike prices based on expected move"""
    annual_move = spot * volatility
    period_move = annual_move * math.sqrt(days/252)
    
    # Round strikes to appropriate precision
    def round_strike(x):
        if x < 25: return round(x * 2) / 2  # $0.50 increments
        elif x < 200: return round(x)        # $1.00 increments
        else: return round(x/5) * 5          # $5.00 increments
    
    strikes = {
        "conservative": round_strike(spot - 0.5 * period_move),  # ITM
        "neutral": round_strike(spot),                           # ATM
        "aggressive": round_strike(spot + 0.5 * period_move)     # OTM
    }
    return strikes

def analyze_stock(symbol):
    """Analyze a single stock and generate signals"""
    print(f"\nAnalyzing {symbol}...")
    
    # Get market data
    bars = get_market_data(symbol)
    if not bars:
        print(f"No data available for {symbol}")
        return
    
    # Calculate current price and volatility
    closes = [bar["c"] for bar in bars]
    current_price = closes[-1]
    volatility = calculate_volatility(closes)
    
    if volatility is None:
        print(f"Could not calculate volatility for {symbol}")
        return
    
    print(f"\n{symbol} | Current Price: ${current_price:.2f} | Volatility: {volatility*100:.1f}%")
    print("-" * 80)
    
    # Analyze each time horizon
    for horizon_name, days in HORIZONS.items():
        T = days / 252  # Convert to years
        
        # Calculate expected move
        expected_move = current_price * volatility * math.sqrt(T)
        move_percent = (expected_move / current_price) * 100
        
        # Get strike suggestions
        strikes = suggest_strikes(current_price, volatility, days)
        
        # Calculate option prices for suggested strikes
        neutral_call = black_scholes(current_price, strikes["neutral"], T, RISK_FREE_RATE, volatility, "call")
        neutral_put = black_scholes(current_price, strikes["neutral"], T, RISK_FREE_RATE, volatility, "put")
        
        print(f"\n{horizon_name.replace('_', ' ').title()}:")
        print(f"Expected Move: ±${expected_move:.2f} (±{move_percent:.1f}%)")
        print(f"Strikes: Conservative ${strikes['conservative']:.2f} | Neutral ${strikes['neutral']:.2f} | Aggressive ${strikes['aggressive']:.2f}")
        
        # Generate simple signals based on delta
        if neutral_call["delta"] > 0.6:
            print(f"SIGNAL: Consider PUT - Stock may be overbought")
            print(f"  Suggested Strike: ${strikes['aggressive']:.2f} PUT")
        elif neutral_put["delta"] < -0.6:
            print(f"SIGNAL: Consider CALL - Stock may be oversold")
            print(f"  Suggested Strike: ${strikes['conservative']:.2f} CALL")
        else:
            print("No strong directional signal")

def main():
    print("Option Scanner Starting...")
    print("=" * 80)
    
    for ticker in TICKERS:
        try:
            analyze_stock(ticker)
        except Exception as e:
            print(f"Error analyzing {ticker}: {str(e)}")
            continue
        print("\n" + "=" * 80)

if __name__ == "__main__":
    main()
