# wheel — cash-secured put screener for small accounts

Finds **cash-secured puts you can actually afford and actually trade**: contracts where the collateral fits a small account, the option chain is liquid enough that the quoted premium is real, and the underlying is something you'd be willing to own if assigned.

It scans a universe of tickers, pulls put chains 21–45 days out, filters on delta, open interest, spread, yield and earnings, picks the best contract per symbol, and sends a ranked shortlist to Telegram.

> **Not financial advice.** This is a research tool. It screens and ranks; it does not place orders. Quotes come from free, delayed data. Check every contract against your broker's live chain before trading.

---

## Why

The wheel looks easy on paper: sell a put, get assigned, sell calls, repeat. On a small account two things break it:

1. **Collateral.** One contract is 100 shares. A $40 strike ties up $4,000. Your budget sets your maximum strike.
2. **Liquidity.** Cheap stocks often have thin chains: wide spreads, little open interest, and premiums you'll never get filled at.

This tool deals with both, and it scores on the **bid** rather than the mid, so the yields it reports are ones you could realistically collect.

---

## How it works

```
universe ──▶ price/volume filter ──▶ put chains (21–45 DTE) ──▶ clean quotes ──▶ filters ──▶ best per symbol ──▶ rank ──▶ CSV / SQLite / Telegram
```

| Stage | Module | What it does |
|---|---|---|
| Universe | `universe.py` | Clean names from the sibling [`screen`](#integration-with-screen) pipeline, plus `universe_etf.txt` and `universe_extra.txt` |
| Chains | `data.py` | Fetches puts with retry, backoff and a 1-hour cache. Drops zero-bid and stale quotes, and treats IV < 1% as missing |
| Delta | `bs.py` | Black-Scholes put delta, using the risk-free rate from `^IRX` (13-week T-bill) |
| Earnings | `earnings.py` | Drops contracts that expire after a known earnings date. An unknown date gets a flag, not a silent pass |
| Score | `score.py` | Computes yield and cushion, then applies each filter in turn and logs how many contracts survive each one |
| CLI | `wheel.py` | Runs `scan` and `report`, and writes the outputs |

### Scoring

For each put:

| Metric | Formula |
|---|---|
| Premium | `bid × 100` |
| Collateral | `strike × 100` |
| Annualized yield | `premium / collateral × 365 / DTE × 100` |
| Breakeven | `strike − bid` |
| Cushion | `(last close − breakeven) / last close × 100` |
| Spread % | `(ask − bid) / mid × 100` |
| Rank score | `ann_yield × (1 − spread% / 100)` |

**Best contract per symbol** (`SELECT_MODE`):
- `yield` (default): highest annualized yield, with delta closest to 0.25 as the tiebreak. This leans toward the highest delta and shortest expiry allowed.
- `delta`: delta closest to 0.25 first, then highest yield. This picks more conservative strikes.

---

## Quick start

```bash
git clone git@github.com:pick1/wheel.git && cd wheel
cp wheel.env.example wheel.env && chmod 600 wheel.env
$EDITOR wheel.env                     # set WHEEL_CAPITAL (required)

python3 -m pytest -q tests            # offline; no network needed
./run_wheel.sh scan --symbols F,SOFI --no-notify --dry
./run_wheel.sh report
```

`run_wheel.sh` sources secrets from `../screen/pipeline.env`, then loads `wheel.env`. It runs under a lock (`.wheel.lock`) and logs to `logs/YYYY-MM-DD.log`.

**Run scans during market hours.** Outside them, yfinance often shows a bid of 0 or stale quotes, which get dropped, so a weekend scan can come back with nothing.

### Requirements

- Python 3.10+
- `pandas`, `numpy`, `scipy`, `yfinance`, `alpaca-py`, `pytest`

---

## Configuration

### `wheel.env` (strategy settings only, no secrets)

| Variable | Default | Meaning |
|---|---|---|
| `WHEEL_CAPITAL` | **required** | Cash set aside for puts (USD). The scan exits with an error if it's unset |
| `WHEEL_MAX_POSITIONS` | `2` | Puts open at once. The per-trade budget is `WHEEL_CAPITAL / WHEEL_MAX_POSITIONS` |
| `DTE_MIN` / `DTE_MAX` | `21` / `45` | Days to expiration |
| `DELTA_MIN` / `DELTA_MAX` | `0.15` / `0.30` | Absolute put delta |
| `MIN_OI` | `200` | Open interest at the strike |
| `MIN_OPT_VOL` | `0` | Option volume for the day |
| `MAX_SPREAD_PCT` | `10` | Maximum bid/ask spread as a % of the mid |
| `MIN_STOCK_ADV` | `1000000` | 60-day average share volume of the underlying |
| `MIN_ANN_YIELD` | `15` | Minimum annualized return on collateral, % |
| `EXCLUDE_EARNINGS` | `1` | Drop contracts that expire after a known earnings date |
| `SELECT_MODE` | `yield` | `yield` or `delta` (see [Scoring](#scoring)) |
| `UNIVERSE` | `screen,etf` | Which ticker sources to combine |
| `DATA_SOURCE` | `yfinance` | `yfinance`. `alpaca` isn't implemented yet |

### Secrets (`../screen/pipeline.env`)

`APCA_API_KEY_ID`, `APCA_API_SECRET_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and optionally `NOTIFY_CMD`. They're never stored in this repo.

---

## Usage

```bash
./run_wheel.sh scan                                  # full universe, Telegram summary
./run_wheel.sh scan --symbols F,SOFI,PLTR --dry      # specific tickers
./run_wheel.sh scan --source yfinance --no-notify
./run_wheel.sh report                                # last scan's table
```

### Output

| File | Contents |
|---|---|
| `out/candidates_YYYY-MM-DD.csv` | Every contract that passed all filters |
| `out/top.csv` | Best contract per symbol, top 15 |
| `wheel.db` → `wheel_scans` | Every scan, kept so quotes can later be compared with real fills |
| Telegram | Top 5, e.g. `SOFI 2026-12-26 9.00P  bid .21  Δ.24  OI 3100  ann 31%  cushion 11%` |

### Reading the log

Each run logs how many contracts survive each step, so an empty result tells you where everything was dropped:

```
SOFI quotes: 412 raw, 388 with bid>0, 371 fresh, 4 missing IV, 0 missing OI
filter: 371 contracts in; NaN delta=4, NaN OI=0, earn_unknown symbols=0
filter: delta in range               -> 58 left
filter: OI >= MIN_OI                 -> 41 left
filter: spread <= MAX_SPREAD_PCT     -> 22 left
...
```

*(The numbers above are illustrative.)*

---

## Integration with `screen`

The project expects to sit next to the sub-$5 [`screen`](../screen) pipeline:

```
~/projects/finance/
├── screen/   # equity screen → paper-trading basket (read-only from here)
└── wheel/    # this repo
```

- It reads `screen/screen.csv` and `screen/dilution.csv`, keeping names with `runway_ok`, `leverage_ok` and `dilution_score ≤ 1`.
- It sends Telegram messages through `screen/notify.py`.
- **It never writes to `screen/`.**

Without `screen`, set `UNIVERSE=etf` and keep your tickers in `universe_etf.txt` and `universe_extra.txt`.

---

## Schedule

Suggested cron (Pacific), weekdays shortly after the open:

```cron
15 10 * * 1-5 ~/projects/finance/wheel/run_wheel.sh scan
```

Only add it once a market-hours scan returns real contracts and you've checked them against your broker.

---

## Tests

```bash
python3 -m pytest -q tests
```

The tests run offline on made-up data. They cover Black-Scholes delta against a known value and its edge cases, dropping zero-bid and stale quotes, invalid IV, missing-OI and missing-earnings handling, the earnings exclusion, both selection modes, and the yield formula.

---

## Limitations

- **Delayed, free data.** Real fills can be worse than the scored bid, especially on small names.
- **No greeks from yfinance.** Delta is calculated with Black-Scholes, ignoring dividends and early exercise. Open interest is sometimes missing; those contracts are dropped and counted in the log.
- **Most sub-$5 names fail the liquidity filters.** That's expected, and liquid ETFs and larger names will tend to rank higher.
- **Only the put side.** It doesn't model assignment, the covered-call leg, taxes, or margin.
- **Calendar-day DTE** using UTC dates, which can be off by about a day near expiration.

## Roadmap

- [ ] `AlpacaSource`: real-time chains with greeks and OI
- [ ] Covered-call leg after assignment
- [ ] Compare logged quotes with actual fills (`wheel_scans` vs broker)
- [ ] Optional paper execution through Alpaca

## License

Not chosen yet. All rights reserved until a license is added.
