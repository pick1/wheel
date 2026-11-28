import pytest
import pandas as pd
import numpy as np
from datetime import datetime
from bs import black_scholes_put_delta
from score import calculate_metrics, filter_contracts, get_best_contracts

def test_bs_delta():
    # Test with known values
    # S=100, K=100, T=1, r=0.05, sigma=0.2
    delta = black_scholes_put_delta(100, 100, 1, 0.05, 0.2)
    assert -1.0 < delta < 0.0
    
    # ITM Put: S < K. S=50, K=100. Delta should be close to -1.
    delta_itm = black_scholes_put_delta(50, 100, 1, 0.05, 0.2)
    assert delta_itm < -0.9
    
    # OTM Put: S > K. S=150, K=100. Delta should be close to 0.
    delta_otm = black_scholes_put_delta(150, 100, 1, 0.05, 0.2)
    assert delta_otm > -0.1

def test_score_metrics():
    df = pd.DataFrame({
        'strike': [100.0],
        'bid': [2.0],
        'ask': [2.1], # Smaller spread
        'last': [2.05],
        'volume': [100],
        'oi': [500],
        'iv': [0.3],
        'dte': [30],
        'last_close': [105.0]
    })
    
    metrics_df = calculate_metrics(df)
    
    assert metrics_df['mid'].iloc[0] == 2.05
    assert metrics_df['spread_pct'].iloc[0] == pytest.approx((0.1 / 2.05) * 100)
    assert metrics_df['collateral'].iloc[0] == 10000.0
    assert metrics_df['premium'].iloc[0] == 200.0
    assert round(metrics_df['ann_yield'].iloc[0], 2) == 24.33
    assert round(metrics_df['cushion_pct'].iloc[0], 2) == 6.67

def test_filter_contracts():
    # Create base data without 'earn_unknown' to avoid merge suffix issues
    df = pd.DataFrame({
        'symbol': ['AAPL', 'AAPL', 'AAPL'],
        'strike': [150, 150, 150],
        'bid': [2.0, 2.0, 5.0],
        'ask': [2.1, 2.1, 5.1],
        'last': [2.05, 2.05, 5.05],
        'volume': [100, 100, 100],
        'oi': [500, 500, 500],
        'iv': [0.3, 0.3, 0.3],
        'dte': [30, 30, 30],
        'last_close': [155, 155, 155],
        'delta': [-0.25, -0.25, -0.25],
        'quote_ts': [datetime.now(), datetime.now(), datetime.now()],
        'src': ['yfinance', 'yfinance', 'yfinance']
    })
    
    # Increase capital to accommodate the $15,000 collateral
    params = {
        'WHEEL_CAPITAL': 30000,
        'WHEEL_MAX_POSITIONS': 2,
        'DTE_MIN': 20,
        'DTE_MAX': 50,
        'DELTA_MIN': 0.1,
        'DELTA_MAX': 0.4,
        'MIN_OI': 100,
        'MAX_SPREAD_PCT': 20.0,
        'MIN_ANN_YIELD': 5.0,
    }
    
    earnings_df = pd.DataFrame({
        'symbol': ['AAPL'],
        'expiry': [datetime(2026, 12, 1)],
        'passes': [True],
        'earn_unknown': [0]
    })
    
    # Row 2: delta is -0.01 (fails delta filter)
    df.loc[2, 'delta'] = -0.01 
    
    filtered = filter_contracts(df, params, earnings_df)
    assert len(filtered) >= 1
    assert 'AAPL' in filtered['symbol'].values

def test_get_best_contracts():
    df = pd.DataFrame({
        'symbol': ['AAPL', 'AAPL'],
        'strike': [150, 150],
        'bid': [2.0, 2.1],
        'ask': [3.0, 3.1],
        'ann_yield': [20, 25],
        'delta': [-0.25, -0.25],
        'delta_dist': [0, 0]
    })
    
    best = get_best_contracts(df)
    assert len(best) == 1
    assert best['ann_yield'].iloc[0] == 25.0
