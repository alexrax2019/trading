import sqlite3
from datetime import datetime
import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestClassifier
import joblib

class MLDataStore:
    def __init__(self, db_path):
        self.db_path = db_path
        self.init_db()
        self.model = None
        self.load_model()

    def init_db(self):
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS ml_price_data (
            timestamp TEXT,
            symbol TEXT,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            volume REAL,
            vwap REAL,
            rsi REAL,
            atr REAL,
            trend_direction TEXT,
            outcome INTEGER,
            PRIMARY KEY (timestamp, symbol)
        )""")
        con.commit()
        con.close()

    def store_data(self, data_dict):
        con = sqlite3.connect(self.db_path)
        df = pd.DataFrame(data_dict)
        df.to_sql('ml_price_data', con, if_exists='append', index=False)
        con.close()

    def load_training_data(self, symbol, lookback_days=30):
        con = sqlite3.connect(self.db_path)
        query = f"""
        SELECT * FROM ml_price_data 
        WHERE symbol = ? 
        AND datetime(timestamp) >= datetime('now', '-{lookback_days} days')
        ORDER BY timestamp
        """
        df = pd.read_sql_query(query, con, params=(symbol,))
        con.close()
        return df

    def prepare_features(self, df):
        required_columns = ['open', 'high', 'low', 'close', 'volume', 'vwap']
        if not all(col in df.columns for col in required_columns):
            return None
            
        features = df[required_columns].copy()
        
        # Add technical indicators
        features['returns'] = df['close'].pct_change()
        features['volume_ma'] = df['volume'].rolling(window=20).mean()
        features['price_ma_20'] = df['close'].rolling(window=20).mean()
        features['price_ma_50'] = df['close'].rolling(window=50).mean()
        
        # Calculate RSI if not provided
        if 'rsi' not in df.columns:
            features['rsi'] = self.calculate_rsi(features['returns'])
            
        # Calculate ATR if not provided
        if 'atr' not in df.columns:
            features['atr'] = self.calculate_atr(features)
        else:
            features['atr'] = df['atr']
            
        # Remove NaN values
        features = features.dropna()
        
        return features

    def train_model(self, symbol):
        df = self.load_training_data(symbol)
        if len(df) < 100:  # Need minimum amount of data
            return False
            
        X = self.prepare_features(df)
        y = (df['outcome'] > 0).astype(int)  # 1 for positive outcome, 0 for negative
        
        self.model = RandomForestClassifier(n_estimators=100, random_state=42)
        self.model.fit(X, y)
        joblib.dump(self.model, f"{self.db_path}.model")
        return True

    def predict(self, features_df):
        if self.model is None:
            return None
        return self.model.predict_proba(self.prepare_features(features_df))

    def load_model(self):
        try:
            self.model = joblib.load(f"{self.db_path}.model")
        except:
            self.model = None
            
    def calculate_rsi(self, returns, periods=14):
        gains = returns.copy()
        losses = returns.copy()
        gains[gains < 0] = 0
        losses[losses > 0] = 0
        avg_gain = gains.rolling(window=periods).mean()
        avg_loss = abs(losses.rolling(window=periods).mean())
        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        return rsi
        
    def calculate_atr(self, df, periods=14):
        high = df['high']
        low = df['low']
        close = df['close'].shift()
        
        tr1 = high - low
        tr2 = abs(high - close)
        tr3 = abs(low - close)
        
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=periods).mean()
        return atr
        
    def update_outcomes(self, symbol, lookforward_bars=10):
        """Update the outcome column based on future returns"""
        con = sqlite3.connect(self.db_path)
        df = pd.read_sql_query(f"SELECT * FROM ml_price_data WHERE symbol = ? ORDER BY timestamp", 
                             con, params=(symbol,))
        
        if len(df) > lookforward_bars:
            df['future_return'] = df['close'].shift(-lookforward_bars) / df['close'] - 1
            df['outcome'] = (df['future_return'] > 0).astype(int)
            
            # Update the database
            for idx, row in df.iterrows():
                if pd.notna(row['outcome']):
                    cur = con.cursor()
                    cur.execute("""
                        UPDATE ml_price_data 
                        SET outcome = ? 
                        WHERE timestamp = ? AND symbol = ?
                    """, (int(row['outcome']), row['timestamp'], symbol))
                    
        con.commit()
        con.close()
