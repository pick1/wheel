import math
from datetime import datetime, timezone, timedelta

import numpy as np
import pandas as pd
import pytest

from bs import black_scholes_put_delta
from data import clean_quotes
from score import filter_contracts, get_best_contracts, calculate_metrics

PARAMS = dict(WHEEL_CAPITAL=2000, WHEEL_MAX_POSITIONS=2, DELTA_MIN=0.15, DELTA_MAX=0.30,
              MIN_OI=200, MIN_OPT_VOL=0, MAX_SPREAD_PCT=10, MIN_ANN_YIELD=15, EXCLUDE_EARNINGS=1)


def test_put_delta_atm_and_known_value():
    # S=K=100, T=1, r=0, sigma=0.2: d1=0.1, N(0.1)=0.539828 -> -0.460172
    assert black_scholes_put_delta(100, 100, 1, 0, 0.2) == pytest.approx(-0.460172, abs=1e-5)


def test_put_delta_degenerate_cases():
    assert black_scholes_put_delta(90, 100, 0, 0.04, 0.3) == -1.0   # ITM
    assert black_scholes_put_delta(110, 100, 0, 0.04, 0.3) == 0.0   # OTM
    assert black_scholes_put_delta(110, 100, 0.1, 0.04, 0.0) == 0.0
    assert math.isnan(black_scholes_put_delta(float('nan'), 100, 0.1, 0.04, 0.3))


def _chain(now):
    return pd.DataFrame({
        'symbol': 'F', 'contract': ['A', 'B', 'C', 'D'], 'expiry': pd.Timestamp('2026-12-26'),
        'dte': 30, 'strike': [9.0, 9.0, 9.0, 9.0], 'bid': [0.15, 0.0, 0.15, 0.15],
        'ask': [0.16, 0.05, 0.16, 0.16], 'last': 0.15, 'volume': 10, 'oi': [500, 500, 500, 500],
        'iv': [0.35, 0.35, 0.0001, 0.35],
        'last_trade_ts': [now - timedelta(hours=1)] * 3 + [now - timedelta(days=5)],
        'quote_ts': now, 'last_close': 10.0, 'src': 'test'})


def test_clean_quotes_drops_zero_bid_stale_and_invalidates_bad_iv():
    now = datetime(2026, 11, 30, 18, tzinfo=timezone.utc)
    out = clean_quotes(_chain(now), 0.04, now)
    assert list(out['contract']) == ['A', 'C']
    assert math.isnan(out.loc[out.contract == 'C', 'delta'].iloc[0])
    expected = black_scholes_put_delta(10.0, 9.0, 30 / 365, 0.04, 0.35)
    assert out.loc[out.contract == 'A', 'delta'].iloc[0] == pytest.approx(expected)


def _scored_rows():
    return pd.DataFrame({
        'symbol': ['F', 'F', 'G', 'H'], 'contract': ['F1', 'F2', 'G1', 'H1'],
        'dte': [30, 30, 30, 30], 'strike': [9.0, 9.5, 9.0, 9.0],
        'bid': [0.15, 0.25, 0.15, 0.15], 'ask': [0.16, 0.26, 0.16, 0.16],
        'volume': [10, 10, 10, 10], 'oi': [500, 500, np.nan, 500],
        'delta': [-0.22, -0.29, -0.22, -0.22], 'last_close': [10.0] * 4})


def test_filter_nan_oi_dropped_and_missing_earnings_flagged():
    earn = pd.DataFrame({'symbol': ['F'], 'passes': [True], 'earn_unknown': [0]})
    out = filter_contracts(_scored_rows(), PARAMS, earn)
    assert set(out['symbol']) == {'F', 'H'}           # G dropped: NaN OI
    assert out.loc[out.symbol == 'H', 'earn_unknown'].iloc[0] == 1   # absent -> flagged


def test_filter_drops_known_earnings():
    earn = pd.DataFrame({'symbol': ['F', 'H'], 'passes': [False, True], 'earn_unknown': [0, 0]})
    out = filter_contracts(_scored_rows(), PARAMS, earn)
    assert set(out['symbol']) == {'H'}


def test_select_modes_differ():
    df = calculate_metrics(_scored_rows().query("symbol == 'F'"))
    assert get_best_contracts(df, 'yield')['contract'].iloc[0] == 'F2'   # higher yield, delta .29
    assert get_best_contracts(df, 'delta')['contract'].iloc[0] == 'F1'   # nearer .25


def test_ann_yield_math():
    df = calculate_metrics(_scored_rows().iloc[[0]])
    assert df['ann_yield'].iloc[0] == pytest.approx(0.15 / 9.0 * 365 / 30 * 100)
