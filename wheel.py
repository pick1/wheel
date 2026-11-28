import os
import argparse
import sqlite3
import pandas as pd
from datetime import datetime
from pathlib import Path
import sys

# Add parent to path so we can import notify
sys.path.append(str(Path(__file__).parent.parent))
try:
    from screen.notify import send as send_telegram_summary
except ImportError:
    print("Warning: Could not import notify.py from ../screen/")
    def send_telegram_summary(*args, **kwargs):
        print("Warning: notify.py not found. Telegram summary skipped.")

from universe import load_universe
from data import fetch_all_puts, YFinanceSource, AlpacaSource
from score import filter_contracts, get_best_contracts, rank_symbols
from earnings import check_earnings

def load_envs():
    # Load pipeline.env
    pipeline_path = Path(__file__).parent.parent / "screen" / "pipeline.env"
    if pipeline_path.exists():
        with open(pipeline_path) as f:
            for line in f:
                if line.strip() and not line.startswith("#") and "=" in line:
                    k, v = line.strip().split("=", 1)
                    os.environ[k] = v
    
    # Load wheel.env
    wheel_path = Path(__file__).parent / "wheel.env"
    if wheel_path.exists():
        with open(wheel_path) as f:
            for line in f:
                if line.strip() and not line.startswith("#") and "=" in line:
                    k, v = line.strip().split("=", 1)
                    os.environ[k] = v

def get_params():
    load_envs()
    capital = os.getenv("WHEEL_CAPITAL")
    if not capital:
        print("Error: WHEEL_CAPITAL must be set in wheel.env or pipeline.env")
        sys.exit(1)
    
    return {
        "WHEEL_CAPITAL": float(capital),
        "WHEEL_MAX_POSITIONS": int(os.getenv("WHEEL_MAX_POSITIONS", 2)),
        "DTE_MIN": int(os.getenv("DTE_MIN", 21)),
        "DTE_MAX": int(os.getenv("DTE_MAX", 45)),
        "DELTA_MIN": float(os.getenv("DELTA_MIN", 0.15)),
        "DELTA_MAX": float(os.getenv("DELTA_MAX", 0.30)),
        "MIN_OI": int(os.getenv("MIN_OI", 200)),
        "MAX_SPREAD_PCT": float(os.getenv("MAX_SPREAD_PCT", 10.0)),
        "MIN_ANN_YIELD": float(os.getenv("MIN_ANN_YIELD", 15.0)),
    }

def run_scan(args):
    params = get_params()
    
    # 1. Universe
    universe_path = Path(__file__).parent
    etf_file = universe_path / "universe_etf.txt"
    extra_file = universe_path / "universe_extra.txt"
    screen_csv = Path(__file__).parent.parent / "screen" / "screen.csv"
    dilution_csv = Path(__file__).parent.parent / "screen" / "dilution.csv"
    
    symbols_set = load_universe(str(screen_csv), str(dilution_csv), str(etf_file), str(extra_file))
    if args.symbols:
        symbols_set = set(args.symbols.split(","))
    
    symbols = list(symbols_set)
    print(f"Scanning {len(symbols)} symbols...")

    # 2. Data Fetching
    source = YFinanceSource() 
    if args.source == "alpaca":
        source = AlpacaSource(os.getenv("ALPACA_API_KEY", ""), os.getenv("ALPACA_SECRET_KEY", ""))
    
    print("Fetching option chains...")
    df = fetch_all_puts(symbols, source, params['DTE_MIN'], params['DTE_MAX'])
    
    if df.empty:
        print("No option contracts found.")
        return

    # 3. Earnings Check
    print("Checking earnings...")
    unique_pairs = df[['symbol', 'expiry']].drop_duplicates()
    earnings_data = []
    for _, row in unique_pairs.iterrows():
        sym = row['symbol']
        exp = row['expiry']
        passes, unknown = check_earnings(sym, exp)
        earnings_data.append({'symbol': sym, 'expiry': exp, 'passes': passes, 'earn_unknown': unknown})
    
    earnings_df = pd.DataFrame(earnings_data)
    
    # 4. Scoring and Filtering
    print("Scoring and filtering...")
    filtered_df = filter_contracts(df, params, earnings_df)
    
    # 5. Best Contracts
    best_df = get_best_contracts(filtered_df)
    ranked_df = rank_symbols(best_df)
    
    # 6. Outputs
    out_dir = Path(__file__).parent / "out"
    out_dir.mkdir(exist_ok=True)
    
    ts = datetime.now().strftime("%Y-%m-%d")
    candidates_file = out_dir / f"candidates_{ts}.csv"
    top_file = out_dir / "top.csv"
    
    filtered_df.to_csv(candidates_file, index=False)
    ranked_df.head(15).to_csv(top_file, index=False)
    
    # SQLite
    db_path = Path(__file__).parent / "wheel.db"
    conn = sqlite3.connect(db_path)
    if not filtered_df.empty:
        db_df = filtered_df.copy()
        db_df['expiry'] = db_df['expiry'].astype(str)
        db_df['quote_ts'] = db_df['quote_ts'].astype(str)
        db_df.to_sql("wheel_scans", conn, if_exists="append", index=False)
    conn.close()
    
    print(f"Scan complete. Results in {candidates_file} and {top_file}")
    
    if args.dry:
        print("\n--- DRY RUN REPORT ---")
        if not ranked_df.empty:
            print(ranked_df[['symbol', 'expiry', 'strike', 'bid', 'ask', 'ann_yield', 'delta']].to_string())
        else:
            print("No qualifying contracts found.")
        return

    if not args.no_notify:
        summary_lines = []
        for _, row in ranked_df.head(5).iterrows():
            exp_str = row['expiry'].strftime("%Y-%m-%d")
            line = (f"{row['symbol']} {exp_str} {row['strike']}{'P' if row['contract'].endswith('P') else 'C'} "
                    f"bid {row['bid']:.2f}  Δ{row['delta']:.2f}  OI {int(row['oi'])}  ann {row['ann_yield']:.0f}%  cushion {row['cushion_pct']:.0f}%")
            summary_lines.append(line)
        
        if summary_lines:
            send_telegram_summary("\n".join(summary_lines))

def run_report(args):
    db_path = Path(__file__).parent / "wheel.db"
    if not db_path.exists():
        print("No database found. Run a scan first.")
        return
    
    conn = sqlite3.connect(db_path)
    try:
        df = pd.read_sql("SELECT * FROM wheel_scans ORDER BY expiry DESC LIMIT 50", conn)
        if df.empty:
            print("Database is empty.")
            return
        print("\n--- LAST SCANS ---")
        print(df[['expiry', 'symbol', 'strike', 'bid', 'ask', 'ann_yield']].to_string())
    except Exception as e:
        print(f"Error reading database: {e}")
    finally:
        conn.close()

def main():
    parser = argparse.ArgumentParser(description="Wheel Screener CLI")
    subparsers = parser.add_subparsers(dest="command")
    
    scan_parser = subparsers.add_parser("scan")
    scan_parser.add_argument("--source", choices=["alpaca", "yfinance"], default="yfinance")
    scan_parser.add_argument("--symbols", help="Comma separated list of symbols")
    scan_parser.add_argument("--no-notify", action="store_true")
    scan_parser.add_argument("--dry", action="store_true")
    
    report_parser = subparsers.add_parser("report")
    
    args = parser.parse_args()
    
    if args.command == "scan":
        run_scan(args)
    elif args.command == "report":
        run_report(args)
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
