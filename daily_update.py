"""
daily_update.py — Incremental update for the current playoff season.

This is what Windows Task Scheduler runs every day.

Logic:
  - If today is outside playoff season (August–March), log and exit cleanly.
  - Otherwise, re-scrape the current year's player stats and bracket,
    reload into the database, and regenerate the XLSX workbooks.

Runtime: ~3 minutes during playoff season, ~5 seconds off-season.
"""

import sys
import io
import logging
from datetime import datetime, date
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# ── Logging ────────────────────────────────────────────────────────────────
LOGS_DIR = Path(__file__).parent / "logs"
LOGS_DIR.mkdir(exist_ok=True)
LOG_PATH = LOGS_DIR / f"daily_{datetime.now():%Y%m%d}.log"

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


# ── Playoff season detection ───────────────────────────────────────────────

def get_current_season_year() -> int:
    """
    Return the year for the current playoff season.

    The NHL season spans two calendar years (e.g. 2025-26).
    Playoffs finish in June of the second year.
    Convention: the season year = the year the playoffs END.

      Jan-Jun 2026  → season year 2026  (2025-26 season, playoffs ongoing/recent)
      Jul-Dec 2026  → season year 2027  (2026-27 season hasn't started yet,
                                          but we use 2026 until Aug cutoff)

    Simplified rule used here:
      - Months 1-7 (Jan–Jul): season year = current calendar year
      - Months 8-12 (Aug–Dec): season year = next calendar year
    """
    today = date.today()
    if today.month >= 8:
        return today.year + 1
    return today.year


def is_playoff_season() -> bool:
    """
    Returns True if today falls within the NHL playoff window.

    The playoffs run from mid-April through mid-June.
    We use a generous window (April 1 – July 15) to catch edge cases
    like COVID bubble years or long series.

    WHY check this?
      Running scrapers during the off-season wastes time and hits HR
      unnecessarily.  The data won't have changed since the Cup was awarded.
    """
    today = date.today()
    # April 1 through July 15 = active playoff window
    in_window = (today.month == 4 and today.day >= 1) or \
                (today.month in [5, 6]) or \
                (today.month == 7 and today.day <= 15)
    return in_window


def force_update_year(year: int):
    """
    Delete and re-scrape everything for a single year, then reload the DB
    and regenerate workbooks.

    Called by the daily scheduler during playoff season.
    Also useful for manually patching a single year:
      from daily_update import force_update_year
      force_update_year(2026)
    """
    import config
    import pandas as pd
    from utils.helpers import make_session
    from scrapers.hockey_reference import scrape_year
    from scrapers.bracket import scrape_bracket_year
    from database.db import (
        load_skater_stats, load_goalie_stats, load_players,
        load_playoff_teams, load_playoff_series, load_playoff_games,
    )
    from exports.build_xlsx import build_players_workbook, build_teams_workbook

    session = make_session()

    # ── 1. Re-scrape player stats ──────────────────────────────────────────
    logger.info(f"  Re-scraping {year} player stats...")
    sk_path = config.DATA_RAW / f"skaters_{year}.csv"
    gl_path = config.DATA_RAW / f"goalies_{year}.csv"
    if sk_path.exists(): sk_path.unlink()
    if gl_path.exists(): gl_path.unlink()

    skaters_yr, goalies_yr = scrape_year(session, year)

    if not skaters_yr.empty:
        skaters_yr.to_csv(sk_path, index=False, encoding="utf-8")
    if not goalies_yr.empty:
        goalies_yr.to_csv(gl_path, index=False, encoding="utf-8")

    # ── 2. Re-scrape bracket ───────────────────────────────────────────────
    logger.info(f"  Re-scraping {year} bracket...")
    for f in [f"bracket_teams_{year}.csv", f"bracket_series_{year}.csv", f"bracket_games_{year}.csv"]:
        p = config.DATA_RAW / f
        if p.exists(): p.unlink()

    teams_yr, series_yr, games_yr = scrape_bracket_year(session, year)

    if teams_yr:
        pd.DataFrame(teams_yr).to_csv(config.DATA_RAW / f"bracket_teams_{year}.csv",  index=False)
    if series_yr:
        pd.DataFrame(series_yr).to_csv(config.DATA_RAW / f"bracket_series_{year}.csv", index=False)
    if games_yr:
        pd.DataFrame(games_yr).to_csv(config.DATA_RAW / f"bracket_games_{year}.csv",  index=False)

    # ── 3. Rebuild combined CSVs ───────────────────────────────────────────
    logger.info("  Rebuilding combined CSVs...")

    sk_files = sorted(config.DATA_RAW.glob("skaters_[0-9]*.csv"))
    gl_files = sorted(config.DATA_RAW.glob("goalies_[0-9]*.csv"))
    bt_files = sorted(config.DATA_RAW.glob("bracket_teams_[0-9]*.csv"))
    bs_files = sorted(config.DATA_RAW.glob("bracket_series_[0-9]*.csv"))
    bg_files = sorted(config.DATA_RAW.glob("bracket_games_[0-9]*.csv"))

    all_skaters = pd.concat([pd.read_csv(f, dtype={"player_id": str}) for f in sk_files], ignore_index=True)
    all_goalies = pd.concat([pd.read_csv(f, dtype={"player_id": str}) for f in gl_files], ignore_index=True)

    all_skaters.to_csv(config.DATA_RAW / "skaters_all.csv", index=False, encoding="utf-8")
    all_goalies.to_csv(config.DATA_RAW / "goalies_all.csv", index=False, encoding="utf-8")

    # ── 4. Reload into database ────────────────────────────────────────────
    logger.info("  Reloading into database...")
    draft = pd.read_csv(config.DATA_RAW / "draft_all.csv", dtype={"player_id": str}) \
            if (config.DATA_RAW / "draft_all.csv").exists() else pd.DataFrame()

    # Players: only update new players (load_players uses INSERT OR REPLACE)
    load_players(draft, skaters_yr, goalies_yr)
    load_skater_stats(skaters_yr)
    load_goalie_stats(goalies_yr)

    if teams_yr:
        load_playoff_teams(pd.DataFrame(teams_yr))
    if series_yr:
        load_playoff_series(pd.DataFrame(series_yr))
    if games_yr:
        load_playoff_games(pd.DataFrame(games_yr))

    # ── 5. Recompute value scores ──────────────────────────────────────────
    #
    # WHY recompute scores here?
    #   New games change ERA factors (goals/game ratio shifts as more games
    #   are played).  New players change the ranking distributions.
    #   Recomputing ensures the CVS Rankings sheet in players.xlsx is always
    #   up-to-date with the latest playoff data.
    #
    logger.info("  Recomputing value scores...")
    from scorer.value_scorer import compute_all_scores, save_scores
    scores = compute_all_scores()
    if not scores.empty:
        save_scores(scores)
        logger.info(f"  Saved {len(scores):,} value scores")
    else:
        logger.warning("  No value scores computed (scorer returned empty DataFrame)")

    # ── 6. Regenerate workbooks ────────────────────────────────────────────
    logger.info("  Regenerating XLSX workbooks...")
    config.EXPORTS_DIR.mkdir(exist_ok=True)
    build_players_workbook(config.EXPORTS_DIR / "players.xlsx")
    build_teams_workbook(config.EXPORTS_DIR   / "teams.xlsx")

    logger.info(f"  Update complete for {year}")


# ── Main entry point ───────────────────────────────────────────────────────

def run():
    start = datetime.now()
    logger.info("=" * 60)
    logger.info("NHL Playoff DB — Daily Update")
    logger.info(f"Run time: {start:%Y-%m-%d %H:%M:%S}")
    logger.info("=" * 60)

    year = get_current_season_year()
    logger.info(f"Current season year: {year}")

    if not is_playoff_season():
        logger.info("Off-season (August–March). Nothing to update.")
        logger.info("Workbooks and database are current. Exiting.")
        return

    logger.info(f"Playoff window active. Updating {year} data...")
    try:
        force_update_year(year)
        elapsed = datetime.now() - start
        logger.info(f"\nDaily update finished in {elapsed.seconds // 60}m {elapsed.seconds % 60}s")
        logger.info(f"Log: {LOG_PATH}")
    except Exception as e:
        logger.error(f"Daily update FAILED: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    run()
