from trading.alpaca_client import AlpacaClient
from models.ml_model import MLModel
import config
import time

def main():
    print("Initializing Alpaca ML Trader...")
    
    # Initialize the trading client
    client = AlpacaClient()
    model = MLModel()

    # Test connection and print account info
    try:
        account = client.get_account()
        print(f"Successfully connected to Alpaca API")
        print(f"Current account value: ${account.portfolio_value}")
        print(f"Buying power: ${account.buying_power}")
        print(f"Cash: ${account.cash}")
    except Exception as e:
        print(f"Error connecting to Alpaca API: {str(e)}")
        return

    # Test data retrieval
    symbol = "SPY"  # Example symbol
    try:
        bars = client.get_bars(symbol)
        print(f"\nLast {len(bars)} days of {symbol} data retrieved successfully")
        print(bars.tail())
    except Exception as e:
        print(f"Error fetching data: {str(e)}")

if __name__ == "__main__":
    main()