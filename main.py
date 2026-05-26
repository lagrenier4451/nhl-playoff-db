"""
main.py — Full pipeline orchestrator.

Run this manually when you want a complete rebuild from scratch:
  python main.py

What it does:
  1. Scrape all playoff player stats (2000-2026)
  2. Scrape all draft classes (1979-2025)
  3. Scrape all bracket pages (team records, series, game log)
  4. Initialize and populate the SQLite database
  5. Generate both XLSX workbooks

Use daily_update.py for routine daily automation instead.
"""

import sys
import io
import logging
from datetime import datetime
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# ── Logging: write to both console and a log file ─────────────────────────
LOG_PATH = Path(__file__).parent / "logs" / f"full_build_{datetime.now():%Y%m%d_%H%M%S}.log"
LOG_PATH.parent.mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_PATH, encoding="utf-8"),
    ]
)
logger = logging.getLogger(__name__)


def run():
    start = datetime.now()
    logger.info("=" * 60)
    logger.info("NHL Playoff DB — Full Pipeline Build")
    logger.info(f"Started: {start:%Y-%m-%d %H:%M:%S}")
    logger.info("=" * 60)

    import config
    from scrapers.hockey_reference import scrape_all_years
    from scrapers.draft import scrape_all_drafts
    from scrapers.bracket import scrape_all_brackets
    from database.db import (
        init_db, load_teams, load_players, load_skater_stats,
        load_goalie_stats, load_playoff_teams, load_playoff_series, load_playoff_games,
    )
    from exports.build_xlsx import build_players_workbook, build_teams_workbook
    import pandas as pd

    # ── Step 1: Player stats ───────────────────────────────────────────────
    logger.info("\n[1/7] Scraping playoff player stats (2000-2026)...")
    scrape_all_years()

    # ── Step 2: Draft data ─────────────────────────────────────────────────
    logger.info("\n[2/7] Scraping draft classes (1979-2025)...")
    scrape_all_drafts()

    # ── Step 3: Bracket data ───────────────────────────────────────────────
    logger.info("\n[3/7] Scraping bracket pages (teams, series, games)...")
    scrape_all_brackets()

    # ── Step 4: Initialize database ────────────────────────────────────────
    logger.info("\n[4/7] Initializing database schema...")
    init_db()
    load_teams()

    # ── Step 5: Load CSVs into database ───────────────────────────────────
    logger.info("\n[5/7] Loading data into SQLite...")
    skaters = pd.read_csv(config.DATA_RAW / "skaters_all.csv", dtype={"player_id": str})
    goalies = pd.read_csv(config.DATA_RAW / "goalies_all.csv",  dtype={"player_id": str})
    draft   = pd.read_csv(config.DATA_RAW / "draft_all.csv",    dtype={"player_id": str})

    load_players(draft, skaters, goalies)
    load_skater_stats(skaters)
    load_goalie_stats(goalies)

    df_teams  = pd.read_csv(config.DATA_RAW / "bracket_teams_all.csv",  dtype=str)
    df_series = pd.read_csv(config.DATA_RAW / "bracket_series_all.csv", dtype=str)
    df_games  = pd.read_csv(config.DATA_RAW / "bracket_games_all.csv",  dtype=str)

    load_playoff_teams(df_teams)
    load_playoff_series(df_series)
    load_playoff_games(df_games)

    # ── Step 6: Generate XLSX workbooks ───────────────────────────────────
    logger.info("\n[6/7] Building XLSX workbooks...")
    config.EXPORTS_DIR.mkdir(exist_ok=True)
    build_players_workbook(config.EXPORTS_DIR / "players.xlsx")
    build_teams_workbook(config.EXPORTS_DIR   / "teams.xlsx")

    # ── Step 7: Summary ───────────────────────────────────────────────────
    elapsed = datetime.now() - start
    logger.info(f"\n[7/7] Done in {elapsed.seconds // 60}m {elapsed.seconds % 60}s")
    logger.info(f"  Database:  {config.DATABASE_PATH}")
    logger.info(f"  players.xlsx: {(config.EXPORTS_DIR / 'players.xlsx').stat().st_size:,} bytes")
    logger.info(f"  teams.xlsx:   {(config.EXPORTS_DIR / 'teams.xlsx').stat().st_size:,} bytes")
    logger.info(f"  Log: {LOG_PATH}")


if __name__ == "__main__":
    run()
