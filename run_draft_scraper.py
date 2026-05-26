"""
Run the draft data scraper.

Usage:
  python run_draft_scraper.py --test      # scrape 2000 and 2003 as a quick test
  python run_draft_scraper.py --all       # full scrape 1969-2025 (~4 minutes)
  python run_draft_scraper.py --lookup    # just load existing data and show lookup stats
"""

import argparse
import logging
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)

import config
from scrapers.draft import scrape_draft_year, scrape_all_drafts, build_draft_lookup
from utils.helpers import make_session

parser = argparse.ArgumentParser()
parser.add_argument("--test",   action="store_true", help="Scrape 2000 and 2003 only")
parser.add_argument("--all",    action="store_true", help="Scrape all years 1969-2025")
parser.add_argument("--lookup", action="store_true", help="Show lookup stats from existing data")
args = parser.parse_args()

if args.test:
    session = make_session()
    for year in [2000, 2003]:
        df = scrape_draft_year(session, year)
        if not df.empty:
            df.to_csv(config.DATA_RAW / f"draft_{year}.csv", index=False, encoding="utf-8")
            print(f"\n=== {year} Draft — first 10 picks ===")
            print(df[["overall_pick", "round", "player_name", "player_id", "position", "drafting_team"]].head(10).to_string())
            # Show how many are undrafted-traceable (no player_id = never played NHL)
            no_id = df["player_id"].isna().sum()
            print(f"\n  Total picks: {len(df)}, No player_id (never played NHL): {no_id}")

elif args.all:
    scrape_all_drafts()
    print("\nBuilding lookup dictionary...")
    lookup = build_draft_lookup()
    # Show a few example lookups
    examples = ["mcdavco01", "crosbsi01", "ovechal01", "hymanza01"]
    print("\nSample lookups:")
    for pid in examples:
        info = lookup.get(pid, "UNDRAFTED")
        print(f"  {pid}: {info}")

elif args.lookup:
    lookup = build_draft_lookup()
    print(f"\nLookup contains {len(lookup):,} drafted NHL players")
    examples = ["mcdavco01", "crosbsi01", "ovechal01", "hymanza01", "FAKEID99"]
    print("\nSample lookups (FAKEID99 tests the undrafted path):")
    for pid in examples:
        info = lookup.get(pid, "UNDRAFTED")
        print(f"  {pid}: {info}")

else:
    parser.print_help()
    print("\nTip: start with  python run_draft_scraper.py --test")
