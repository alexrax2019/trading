class AlpacaClient:
    def __init__(self, api_key, api_secret, base_url):
        self.api_key = api_key
        self.api_secret = api_secret
        self.base_url = base_url

    def place_trade(self, symbol, qty, side, order_type='market', time_in_force='gtc'):
        # Code to place a trade using the Alpaca API
        pass

    def check_account_status(self):
        # Code to check account status using the Alpaca API
        pass

    def get_market_data(self, symbol):
        # Code to retrieve market data for a specific symbol using the Alpaca API
        pass

    def get_account_info(self):
        # Code to retrieve account information using the Alpaca API
        pass