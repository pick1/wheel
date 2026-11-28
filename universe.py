import pandas as pd
from pathlib import Path
import os

def load_universe(
    screen_csv_path: str,
    dilution_csv_path: str,
    etf_txt_path: str,
    extra_txt_path: str
) -> set[str]:
    """
    Returns the union of tickers from screen (with filters), etf, and extra.
    """
    tickers = set()

    # 1. Screen
    try:
        screen_df = pd.read_csv(screen_csv_path)
        dilution_df = pd.read_csv(dilution_csv_path)
        
        # Merge to check dilution_score
        merged = pd.merge(screen_df, dilution_df[['ticker', 'dilution_score']], on='ticker', how='left')
        
        # Filters: runway_ok, leverage_ok, dilution_score <= 1
        # Note: dilution_score might be NaN if not in dilution_df
        mask = (
            (merged['runway_ok'] == True) & 
            (merged['leverage_ok'] == True) & 
            (merged['dilution_score'].fillna(float('inf')) <= 1)
        )
        screen_tickers = merged.loc[mask, 'ticker'].astype(str).tolist()
        tickers.update(screen_tickers)
    except Exception as e:
        print(f"Warning: Failed to load screen universe: {e}")

    # 2. ETF
    if os.path.exists(etf_txt_path):
        with open(etf_txt_path, 'r') as f:
            for line in f:
                t = line.strip()
                if t and not t.startswith('#'):
                    tickers.add(t)

    # 3. Extra
    if os.path.exists(extra_txt_path):
        with open(extra_txt_path, 'r') as f:
            for line in f:
                t = line.strip()
                if t and not t.startswith('#'):
                    tickers.add(t)

    return tickers
