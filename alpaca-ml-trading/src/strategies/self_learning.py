class SelfLearningStrategy:
    def __init__(self, model, data_fetcher):
        self.model = model
        self.data_fetcher = data_fetcher
        self.current_strategy = None

    def decide_trade(self, market_data):
        prediction = self.model.predict(market_data)
        if prediction > 0.5:
            return "buy"
        elif prediction < 0.5:
            return "sell"
        else:
            return "hold"

    def update_strategy(self, new_data):
        self.model.train(new_data)
        self.current_strategy = self.model.get_current_strategy()