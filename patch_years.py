"""
Re-scrape specific years where data was incomplete (e.g., wrong team abbreviation).

Run AFTER the background scrape completes:
  python patch_years.py --years 2003 2006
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
from scrapers.hockey_reference import scrape_year
from utils.helpers import make_session
import pandas as pd

parser = argparse.ArgumentParser()
parser.add_argument("--years", type=int, nargs="+", required=True, help="Years to re-scrape")
args = parser.parse_args()

session = make_session()

for year in args.years:
    # Delete existing CSVs so scrape_year doesn't see them as cached
    sk_path = config.DATA_RAW / f"skaters_{year}.csv"
    gl_path  = config.DATA_RAW / f"goalies_{year}.csv"

    if sk_path.exists():
        sk_path.unlink()
        print(f"Deleted {sk_path.name}")
    if gl_path.exists():
        gl_path.unlink()
        print(f"Deleted {gl_path.name}")

    skaters, goalies = scrape_year(session, year)

    if not skaters.empty:
        skaters.to_csv(sk_path, index=False, encoding="utf-8")
        print(f"Saved {sk_path.name}  ({len(skaters)} skaters)")

    if not goalies.empty:
        goalies.to_csv(gl_path, index=False, encoding="utf-8")
        print(f"Saved {gl_path.name}  ({len(goalies)} goalies)")

print("\nPatch complete. Rebuilding combined CSVs...")

# Rebuild skaters_all.csv and goalies_all.csv from all per-year files
skater_files = sorted(config.DATA_RAW.glob("skaters_[0-9]*.csv"))
goalie_files  = sorted(config.DATA_RAW.glob("goalies_[0-9]*.csv"))

all_sk = pd.concat([pd.read_csv(f, encoding="utf-8") for f in skater_files], ignore_index=True)
all_gl = pd.concat([pd.read_csv(f, encoding="utf-8") for f in goalie_files],  ignore_index=True)

all_sk.to_csv(config.DATA_RAW / "skaters_all.csv", index=False, encoding="utf-8")
all_gl.to_csv(config.DATA_RAW / "goalies_all.csv", index=False, encoding="utf-8")

print(f"skaters_all.csv rebuilt: {len(all_sk):,} rows")
print(f"goalies_all.csv rebuilt:  {len(all_gl):,} rows")
