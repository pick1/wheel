import math
from scipy.stats import norm


def black_scholes_put_delta(S: float, K: float, T: float, r: float, sigma: float) -> float:
    """Black-Scholes delta of a European put, no dividends.

    S spot, K strike, T years to expiry, r annual risk-free rate, sigma annual vol.
    Returns NaN for invalid inputs instead of guessing.
    """
    if not all(map(math.isfinite, (S, K, T, r, sigma))) or S <= 0 or K <= 0:
        return float("nan")
    if T <= 0 or sigma <= 0:
        # Degenerate: put is worth intrinsic value. ITM (S < K) -> -1, OTM -> 0.
        return -1.0 if S < K else 0.0
    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    return float(norm.cdf(d1) - 1.0)
