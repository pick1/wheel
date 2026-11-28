import yfinance as yf
from datetime import datetime

def check_earnings(symbol: str, expiry_date: datetime) -> tuple[bool, int]:
    """
    Returns (passes_earnings_check, earn_unknown)
    passes_earnings_check: True if no earnings between now and expiry.
    earn_unknown: 1 if earnings date is unknown.
    """
    try:
        ticker = yf.Ticker(symbol)
        # Try to get earnings dates
        # Note: Ticker.calendar returns a dict with 'Earnings Date'
        # or Ticker.get_earnings_dates()
        
        # Attempt 1: calendar
        calendar = ticker.calendar
        if not calendar or 'Earnings Date' not in calendar:
            # Attempt 2: get_earnings_dates
            # Note: yfinance API changes often. 
            # Some versions use ticker.earnings_dates
            try:
                dates = ticker.earnings_dates
                if dates is None or len(dates) == 0:
                    return True, 1
                # dates is a Series with index as datetime
                # Check if any date is between now and expiry
                for earn_date in dates.index:
                    if datetime.now().date() <= earn_date.date() <= expiry_date.date():
                        return False, 0
                return True, 0
            except:
                return True, 1

        # Calendar version
        earn_dates = calendar.get('Earnings Date', [])
        # calendar['Earnings Date'] might be a list or a single value
        if isinstance(earn_dates, str):
            earn_dates = [datetime.fromisoformat(earn_dates)]
        elif isinstance(earn_dates, list):
            # Convert strings to datetime if needed
            processed_dates = []
            for d in earn_dates:
                if isinstance(d, str):
                    processed_dates.append(datetime.fromisoformat(d))
                else:
                    processed_dates.append(d)
            earn_dates = processed_dates

        for earn_date in earn_dates:
            if datetime.now().date() <= earn_date.date() <= expiry_date.date():
                return False, 0
        return True, 0

    except Exception:
        # If error occurs, assume unknown
        return True, 1
