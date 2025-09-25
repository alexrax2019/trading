import os
from alpaca_api.client import AlpacaClient
from data.fetcher import DataFetcher
from models.trainer import ModelTrainer
from strategies.self_learning import SelfLearningStrategy

def main():
    # Load environment variables
    API_KEY = os.getenv("ALPACA_API_KEY")
    API_SECRET = os.getenv("ALPACA_API_SECRET")
    BASE_URL = os.getenv("ALPACA_BASE_URL")

    # Initialize Alpaca API client
    alpaca_client = AlpacaClient(API_KEY, API_SECRET, BASE_URL)

    # Fetch market data
    data_fetcher = DataFetcher(alpaca_client)
    historical_data = data_fetcher.fetch_historical_data()
    real_time_data = data_fetcher.fetch_real_time_data()

    # Train the model
    model_trainer = ModelTrainer()
    model_trainer.train_model(historical_data)

    # Initialize self-learning trading strategy
    trading_strategy = SelfLearningStrategy(model_trainer)

    # Start trading process
    while True:
        decision = trading_strategy.decide_trade(real_time_data)
        if decision:
            alpaca_client.place_trade(decision)

if __name__ == "__main__":
    main()