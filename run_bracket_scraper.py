"""
Run the playoff bracket scraper (team records, series, game log).

Usage:
  python run_bracket_scraper.py --test     # scrape 2024 only
  python run_bracket_scraper.py --all      # full scrape 2000-2026
"""
import argparse, logging, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%H:%M:%S")

import pandas as pd
import config
from scrapers.bracket import scrape_bracket_year, scrape_all_brackets
from database.db import load_playoff_teams, load_playoff_series, load_playoff_games
from utils.helpers import make_session

parser = argparse.ArgumentParser()
parser.add_argument("--test", action="store_true")
parser.add_argument("--all",  action="store_true")
args = parser.parse_args()

if args.test:
    session = make_session()
    teams, series, games = scrape_bracket_year(session, 2024)

    print(f"\n=== 2024 Bracket ===")
    print(f"Teams:  {len(teams)}")
    print(f"Series: {len(series)}")
    print(f"Games:  {len(games)}")

    print("\n-- Team records (top 5) --")
    for r in sorted(teams, key=lambda x: -int(x.get("wins",0)))[:5]:
        print(f"  {r['team_abbrev']}  W={r['wins']} L={r['losses']} "
              f"GF={r['goals_for']} GA={r['goals_against']} "
              f"Rd={r['round_reached']} Champion={r['champion']}")

    print("\n-- Series results --")
    for s in series:
        print(f"  R{s['round']}  {s['team_high']} vs {s['team_low']}  "
              f"-> Winner: {s['winner']}  ({s['wins_high']}-{s['wins_low']})")

    print("\n-- First 10 games --")
    for g in games[:10]:
        ot = " OT" if g["went_to_ot"] else ""
        print(f"  {g['game_date']}  {g['away_team']} {g['away_score']} @ "
              f"{g['home_team']} {g['home_score']}{ot}  [{g['game_id']}]")

elif args.all:
    df_teams, df_series, df_games = scrape_all_brackets()

    print("\nLoading into database...")
    load_playoff_teams(df_teams)
    load_playoff_series(df_series)
    load_playoff_games(df_games)

    print("\nRebuilding XLSX workbooks...")
    from exports.build_xlsx import build_teams_workbook
    import config
    build_teams_workbook(config.EXPORTS_DIR / "teams.xlsx")
    print("Done.")

else:
    parser.print_help()
    print("\nTip: start with  python run_bracket_scraper.py --test")
