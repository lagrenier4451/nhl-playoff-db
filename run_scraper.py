"""
Run the Hockey-Reference scraper.

Usage:
  # Test a single year first (recommended before the full run):
  python run_scraper.py --year 2024

  # Scrape everything (2000-2026, ~30 minutes):
  python run_scraper.py --all

  # Scrape a specific range:
  python run_scraper.py --start 2010 --end 2015
"""

import argparse
import logging
import sys
import io

# Fix Windows console encoding for player names with accented characters
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)

import config
from scrapers.hockey_reference import scrape_year, scrape_all_years
from utils.helpers import make_session

parser = argparse.ArgumentParser(description="NHL Playoff scraper")
parser.add_argument("--year",  type=int, help="Scrape a single year (e.g. 2024)")
parser.add_argument("--start", type=int, default=config.START_YEAR)
parser.add_argument("--end",   type=int, default=config.END_YEAR)
parser.add_argument("--all",   action="store_true", help="Scrape all years")
args = parser.parse_args()

if args.year:
    session = make_session()
    skaters, goalies = scrape_year(session, args.year)

    # Save CSVs even in single-year mode
    if not skaters.empty:
        path = config.DATA_RAW / f"skaters_{args.year}.csv"
        skaters.to_csv(path, index=False, encoding='utf-8')
        print(f"\nSkaters ({len(skaters)} rows) saved to {path}")
        cols = [c for c in ['player_name','team','position','gp','goals','assists','points','player_id'] if c in skaters.columns]
        print(skaters[cols].to_string())

    if not goalies.empty:
        path = config.DATA_RAW / f"goalies_{args.year}.csv"
        goalies.to_csv(path, index=False, encoding='utf-8')
        print(f"\nGoalies ({len(goalies)} rows) saved to {path}")
        cols = [c for c in ['player_name','team','gp','wins','losses','gaa','save_pct','shutouts'] if c in goalies.columns]
        print(goalies[cols].to_string())
elif args.all or (args.start and args.end):
    scrape_all_years(start=args.start, end=args.end)
else:
    parser.print_help()
    print("\nTip: start with  python run_scraper.py --year 2024  to test one year.")
