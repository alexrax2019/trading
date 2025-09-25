# Alpaca ML Trading

## Overview
This project implements an automated trading system using the Alpaca API, enhanced with self-learning capabilities through machine learning. The system fetches market data, analyzes it, and makes trading decisions based on a self-learning strategy.

## Project Structure
```
alpaca-ml-trading
├── src
│   ├── main.py            # Entry point of the application
│   ├── alpaca_api
│   │   └── client.py      # Alpaca API client for trading operations
│   ├── data
│   │   └── fetcher.py     # Fetches historical and real-time market data
│   ├── models
│   │   └── trainer.py     # Trains and evaluates the machine learning model
│   ├── strategies
│   │   └── self_learning.py # Implements self-learning trading strategy
│   └── utils
│       └── helpers.py     # Utility functions for data processing and logging
├── requirements.txt        # Project dependencies
├── .env.example            # Template for environment variables
└── README.md               # Project documentation
```

## Setup Instructions
1. Clone the repository:
   ```
   git clone <repository-url>
   cd alpaca-ml-trading
   ```

2. Create a virtual environment:
   ```
   python -m venv venv
   source venv/bin/activate  # On Windows use `venv\Scripts\activate`
   ```

3. Install the required dependencies:
   ```
   pip install -r requirements.txt
   ```

4. Configure your environment variables:
   - Copy `.env.example` to `.env` and fill in your Alpaca API keys and other necessary configurations.

## Usage
To run the trading application, execute the following command:
```
python src/main.py
```

## Functionality
- **Data Fetching**: The application fetches both historical and real-time market data using the `DataFetcher` class.
- **Trading Strategy**: The `SelfLearningStrategy` class implements a self-learning approach to decide when to trade based on model predictions.
- **Model Training**: The `ModelTrainer` class is responsible for training the machine learning model and evaluating its performance.

## Contributing
Contributions are welcome! Please submit a pull request or open an issue for any suggestions or improvements.

## License
This project is licensed under the MIT License. See the LICENSE file for more details.