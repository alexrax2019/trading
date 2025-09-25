from alpaca_trade_api.rest import REST
import os
from dotenv import load_dotenv

load_dotenv()

class AlpacaClient:
    def __init__(self):
        self.api = REST(
            key_id=os.getenv('API_KEY'),
            secret_key=os.getenv('API_SECRET'),
            base_url=os.getenv('BASE_URL')
        )
    
    def get_account(self):
        """Get account information"""
        return self.api.get_account()

    def get_position(self, symbol):
        """Get position for a symbol"""
        try:
            return self.api.get_position(symbol)
        except:
            return None

    def place_order(self, symbol, qty, side, type='market', time_in_force='gtc'):
        """Place an order"""
        return self.api.submit_order(
            symbol=symbol,
            qty=qty,
            side=side,
            type=type,
            time_in_force=time_in_force
        )

    def get_bars(self, symbol, timeframe='1D', limit=100):
        """Get historical bar data"""
        return self.api.get_bars(symbol, timeframe, limit=limit).df
