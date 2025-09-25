from dotenv import load_dotenv
import os
from alpaca_trade_api.rest import REST

load_dotenv()

print("Environment variables:")
print(f"API_KEY: {os.getenv('API_KEY')}")
print(f"API_SECRET: {'*' * len(os.getenv('API_SECRET', ''))} (length: {len(os.getenv('API_SECRET', ''))})")
print(f"BASE_URL: {os.getenv('BASE_URL')}")

print("\nTesting Alpaca API connection...")
try:
    api = REST(
        key_id=os.getenv('API_KEY'),
        secret_key=os.getenv('API_SECRET'),
        base_url=os.getenv('BASE_URL')
    )
    account = api.get_account()
    print("\nConnection successful!")
    print(f"Account ID: {account.id}")
    print(f"Cash: ${account.cash}")
    print(f"Portfolio Value: ${account.portfolio_value}")
    print(f"Buying Power: ${account.buying_power}")
except Exception as e:
    print(f"\nError connecting to Alpaca API: {str(e)}")
