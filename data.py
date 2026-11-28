import os
import time
import hashlib
import logging
from datetime import datetime, timezone
from typing import Protocol, List, Optional
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from bs import black_scholes_put_delta

log = logging.getLogger("wheel.data")

COLS = ['symbol', 'contract', 'expiry', 'dte', 'strike', 'bid', 'ask', 'last',
        'volume', 'oi', 'iv', 'delta', 'quote_ts', 'last_trade_ts', 'last_close', 'src']

MIN_VALID_IV = 0.01          # yfinance reports ~0 IV on bad quotes
MAX_QUOTE_AGE_HOURS = 30     # ~1 trading day; weekends are handled by the caller's schedule
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache")
CACHE_TTL_S = 3600


class ChainSource(Protocol):
    def puts(self, symbol: str, dte_min: int, dte_max: int) -> pd.DataFrame: ...


class AlpacaSource:
    """Not implemented yet. Raises instead of returning an empty frame,
    so a scan with DATA_SOURCE=alpaca fails loudly rather than reporting 'no contracts'."""

    def __init__(self, api_key: str, secret_key: str):
        self.api_key, self.secret_key = api_key, secret_key

    def puts(self, symbol: str, dte_min: int, dte_max: int) -> pd.DataFrame:
        raise NotImplementedError("AlpacaSource not implemented; use DATA_SOURCE=yfinance")


def _retry(fn, *args, tries: int = 3, base: float = 1.5, **kw):
    for i in range(tries):
        try:
            return fn(*args, **kw)
        except Exception as e:  # yfinance raises assorted errors (401 crumb, timeouts)
            if i == tries - 1:
                raise
            wait = base * (2 ** i)
            log.warning("retry %s/%s after %s: %s", i + 1, tries, type(e).__name__, e)
            time.sleep(wait)


def _cache_path(symbol: str, dte_min: int, dte_max: int) -> str:
    key = hashlib.sha1(f"{symbol}|{dte_min}|{dte_max}".encode()).hexdigest()[:16]
    return os.path.join(CACHE_DIR, f"puts_{symbol}_{key}.pkl")


def _risk_free_rate(default: float = 0.04) -> float:
    """13-week T-bill yield from ^IRX (quoted in percent). Falls back to default."""
    try:
        import yfinance as yf
        h = _retry(yf.Ticker("^IRX").history, period="5d")
        v = float(h["Close"].dropna().iloc[-1]) / 100.0
        if 0 <= v < 0.2:
            return v
    except Exception as e:
        log.warning("^IRX fetch failed (%s); using r=%.3f", e, default)
    return default


class YFinanceSource:
    def __init__(self, risk_free_rate: Optional[float] = None, use_cache: bool = True):
        self.r = _risk_free_rate() if risk_free_rate is None else risk_free_rate
        self.use_cache = use_cache
        self.errors: dict = {}   # symbol -> error string, for the run summary

    def puts(self, symbol: str, dte_min: int, dte_max: int) -> pd.DataFrame:
        path = _cache_path(symbol, dte_min, dte_max)
        if self.use_cache and os.path.exists(path) and time.time() - os.path.getmtime(path) < CACHE_TTL_S:
            return pd.read_pickle(path)
        try:
            df = self._fetch(symbol, dte_min, dte_max)
        except Exception as e:
            self.errors[symbol] = f"{type(e).__name__}: {e}"
            log.error("fetch failed %s: %s", symbol, e)
            return pd.DataFrame(columns=COLS)
        if self.use_cache:
            os.makedirs(CACHE_DIR, exist_ok=True)
            df.to_pickle(path)
        return df

    def _fetch(self, symbol: str, dte_min: int, dte_max: int) -> pd.DataFrame:
        import yfinance as yf
        t = yf.Ticker(symbol)
        expirations = _retry(lambda: t.options)
        if not expirations:
            return pd.DataFrame(columns=COLS)

        hist = _retry(t.history, period="5d")
        if hist.empty:
            raise ValueError("no price history")
        S = float(hist["Close"].dropna().iloc[-1])

        now = datetime.now(timezone.utc)
        today = now.date()
        frames = []
        for exp_str in expirations:
            expiry = datetime.strptime(exp_str, "%Y-%m-%d").date()
            dte = (expiry - today).days          # calendar days, date-based (no time-of-day floor)
            if not (dte_min <= dte <= dte_max):
                continue
            puts = _retry(t.option_chain, exp_str).puts.copy()
            if puts.empty:
                continue
            puts = puts.rename(columns={'contractSymbol': 'contract', 'lastPrice': 'last',
                                        'openInterest': 'oi', 'impliedVolatility': 'iv',
                                        'lastTradeDate': 'last_trade_ts'})
            puts['symbol'], puts['expiry'], puts['dte'] = symbol, pd.Timestamp(expiry), dte
            puts['quote_ts'], puts['last_close'], puts['src'] = now, S, 'yfinance'
            for c in COLS:
                if c not in puts.columns:
                    puts[c] = np.nan
            frames.append(puts[COLS])

        if not frames:
            return pd.DataFrame(columns=COLS)
        df = pd.concat(frames, ignore_index=True)
        return clean_quotes(df, self.r, now)


def clean_quotes(df: pd.DataFrame, r: float, now: datetime) -> pd.DataFrame:
    """Drop unusable quotes, invalidate bad IV, compute BS delta. Logs counts."""
    n0 = len(df)
    df = df.dropna(subset=['strike', 'bid', 'ask']).copy()
    df = df[(df['bid'] > 0) & (df['ask'] >= df['bid'])]
    n_bid = len(df)

    if 'last_trade_ts' in df and df['last_trade_ts'].notna().any():
        ts = pd.to_datetime(df['last_trade_ts'], utc=True, errors='coerce')
        age_h = (pd.Timestamp(now) - ts).dt.total_seconds() / 3600
        df = df[age_h.notna() & (age_h <= MAX_QUOTE_AGE_HOURS)]
    n_fresh = len(df)

    df['iv'] = pd.to_numeric(df['iv'], errors='coerce')
    df.loc[df['iv'] < MIN_VALID_IV, 'iv'] = np.nan
    df['delta'] = [
        black_scholes_put_delta(s, k, d / 365.0, r, v) if pd.notna(v) else np.nan
        for s, k, d, v in zip(df['last_close'], df['strike'], df['dte'], df['iv'])
    ]
    sym = df['symbol'].iloc[0] if len(df) else '?'
    log.info("%s quotes: %d raw, %d with bid>0, %d fresh, %d missing IV, %d missing OI",
             sym, n0, n_bid, n_fresh, int(df['iv'].isna().sum()), int(df['oi'].isna().sum()))
    return df


def fetch_all_puts(symbols: List[str], source: ChainSource, dte_min: int, dte_max: int,
                   max_workers: int = 4) -> pd.DataFrame:
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        results = list(ex.map(lambda s: source.puts(s, dte_min, dte_max), symbols))
    results = [r for r in results if r is not None and not r.empty]
    return pd.concat(results, ignore_index=True) if results else pd.DataFrame(columns=COLS)
