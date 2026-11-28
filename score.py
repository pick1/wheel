import logging
from typing import Dict, Any

import numpy as np
import pandas as pd

log = logging.getLogger("wheel.score")


def calculate_metrics(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.copy()
    df['mid'] = (df['bid'] + df['ask']) / 2
    df['spread_pct'] = np.where(df['mid'] > 0, (df['ask'] - df['bid']) / df['mid'] * 100, np.nan)
    df['collateral'] = df['strike'] * 100
    df['premium'] = df['bid'] * 100                       # score on bid (conservative)
    df['ann_yield'] = np.where(df['dte'] > 0,
                               df['premium'] / df['collateral'] * (365 / df['dte']) * 100, np.nan)
    df['breakeven'] = df['strike'] - df['bid']
    df['cushion_pct'] = (df['last_close'] - df['breakeven']) / df['last_close'] * 100
    return df


def filter_contracts(df: pd.DataFrame, params: Dict[str, Any],
                     earnings_info: pd.DataFrame) -> pd.DataFrame:
    """earnings_info columns: symbol, passes (bool: no earnings before expiry), earn_unknown (0/1).
    Symbols absent from earnings_info are treated as unknown and flagged, not silently passed."""
    if df.empty:
        return df
    df = calculate_metrics(df)

    if earnings_info is None or earnings_info.empty:
        earnings_info = pd.DataFrame(columns=['symbol', 'passes', 'earn_unknown'])
    df = df.merge(earnings_info[['symbol', 'passes', 'earn_unknown']], on='symbol', how='left')
    df['earn_unknown'] = df['earn_unknown'].fillna(1).astype(int)
    df['passes'] = df['passes'].astype('boolean')   # NA stays NA

    budget = params['WHEEL_CAPITAL'] / params['WHEEL_MAX_POSITIONS']
    exclude_earn = int(params.get('EXCLUDE_EARNINGS', 1)) == 1
    abs_delta = df['delta'].abs()

    # Each filter is listed so the log shows where contracts disappear.
    # NaN fails every numeric test; NaN counts are logged separately so they aren't silent.
    steps = [
        ("delta in range", abs_delta.between(params['DELTA_MIN'], params['DELTA_MAX'])),
        ("OI >= MIN_OI", df['oi'] >= params['MIN_OI']),
        ("volume >= MIN_OPT_VOL", df['volume'].fillna(0) >= params.get('MIN_OPT_VOL', 0)),
        ("spread <= MAX_SPREAD_PCT", df['spread_pct'] <= params['MAX_SPREAD_PCT']),
        ("collateral <= budget", df['collateral'] <= budget),
        ("ann_yield >= MIN_ANN_YIELD", df['ann_yield'] >= params['MIN_ANN_YIELD']),
    ]
    if exclude_earn:
        # Known earnings before expiry -> drop. Unknown -> keep, flagged via earn_unknown.
        steps.append(("no earnings before expiry", df['passes'].fillna(True).astype(bool)))

    log.info("filter: %d contracts in; NaN delta=%d, NaN OI=%d, earn_unknown symbols=%d",
             len(df), int(df['delta'].isna().sum()), int(df['oi'].isna().sum()),
             df.loc[df['earn_unknown'] == 1, 'symbol'].nunique())
    mask = pd.Series(True, index=df.index)
    for name, cond in steps:
        mask &= cond.fillna(False).astype(bool)
        log.info("filter: %-28s -> %d left", name, int(mask.sum()))
    return df[mask].copy()


def get_best_contracts(df: pd.DataFrame, mode: str = "yield") -> pd.DataFrame:
    """Best contract per symbol.
    mode='yield' (spec as written): highest ann_yield, delta closest to 0.25 as tiebreak.
        Note: biases toward the highest delta / shortest DTE allowed.
    mode='delta': delta closest to 0.25 first, then highest ann_yield."""
    if df.empty:
        return df
    df = df.copy()
    df['delta_dist'] = (df['delta'].abs() - 0.25).abs()
    if mode == "delta":
        by, asc = ['symbol', 'delta_dist', 'ann_yield'], [True, True, False]
    elif mode == "yield":
        by, asc = ['symbol', 'ann_yield', 'delta_dist'], [True, False, True]
    else:
        raise ValueError(f"unknown SELECT_MODE {mode!r}")
    return df.sort_values(by=by, ascending=asc).drop_duplicates('symbol', keep='first')


def rank_symbols(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.copy()
    df['ranking_score'] = df['ann_yield'] * (1 - df['spread_pct'] / 100)
    return df.sort_values('ranking_score', ascending=False)
