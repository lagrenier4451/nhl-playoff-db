"""
database/db.py

Creates and manages the SQLite database.

Key concepts covered here:
  - sqlite3: Python's built-in SQL library (no install needed)
  - Context managers (with statements): auto-commit on success, rollback on error
  - Parameterized queries: safe SQL — never use f-strings to build SQL statements
  - Upsert (INSERT OR REPLACE): safely re-load data without duplicates
"""

import sqlite3
import logging
import pandas as pd
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from scrapers.hockey_reference import TEAM_NAME_TO_ABBREV

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).parent / "schema.sql"


# ── Connection helper ──────────────────────────────────────────────────────

def get_connection() -> sqlite3.Connection:
    """
    Open a connection to the SQLite database.

    sqlite3.Row lets us access columns by name (row["player_name"]) instead
    of by index (row[0]) — much more readable.

    WHY not keep a global connection?
      SQLite connections are not thread-safe.  Better to open/close per
      operation so the daily scheduler can safely call this from any context.
    """
    conn = sqlite3.connect(config.DATABASE_PATH)
    conn.row_factory = sqlite3.Row   # name-based column access
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


# ── Schema creation ────────────────────────────────────────────────────────

def init_db():
    """
    Create all tables, indexes, and views from schema.sql.
    Safe to call multiple times — uses CREATE IF NOT EXISTS everywhere.
    """
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn = get_connection()
    with conn:
        conn.executescript(schema_sql)
    conn.close()
    logger.info(f"Database initialized at {config.DATABASE_PATH}")


# ── Teams table ───────────────────────────────────────────────────────────

# Conference/division lookup for each abbreviation (best-effort historical)
_TEAM_META = {
    "ANA": ("Anaheim",      "Western"), "MDA": ("Anaheim",      "Western"),
    "ARI": ("Arizona",      "Western"), "ATL": ("Atlanta",      "Eastern"),
    "BOS": ("Boston",       "Eastern"), "BUF": ("Buffalo",      "Eastern"),
    "CGY": ("Calgary",      "Western"), "CAR": ("Carolina",     "Eastern"),
    "CHI": ("Chicago",      "Western"), "COL": ("Colorado",     "Western"),
    "CBJ": ("Columbus",     "Eastern"), "DAL": ("Dallas",       "Western"),
    "DET": ("Detroit",      "Eastern"), "EDM": ("Edmonton",     "Western"),
    "FLA": ("Florida",      "Eastern"), "LAK": ("Los Angeles",  "Western"),
    "MIN": ("Minnesota",    "Western"), "MTL": ("Montreal",     "Eastern"),
    "NSH": ("Nashville",    "Western"), "NJD": ("New Jersey",   "Eastern"),
    "NYI": ("New York",     "Eastern"), "NYR": ("New York",     "Eastern"),
    "OTT": ("Ottawa",       "Eastern"), "PHI": ("Philadelphia", "Eastern"),
    "PHX": ("Phoenix",      "Western"), "PIT": ("Pittsburgh",   "Eastern"),
    "SJS": ("San Jose",     "Western"), "SEA": ("Seattle",      "Western"),
    "STL": ("St. Louis",    "Western"), "TBL": ("Tampa Bay",    "Eastern"),
    "TOR": ("Toronto",      "Eastern"), "UTA": ("Utah",         "Western"),
    "VAN": ("Vancouver",    "Western"), "VEG": ("Vegas",        "Western"),
    "WSH": ("Washington",   "Eastern"), "WPG": ("Winnipeg",     "Western"),
}

def load_teams():
    """
    Populate the teams table from the TEAM_NAME_TO_ABBREV mapping.

    WHY load this first?
      skater_stats and goalie_stats have a FOREIGN KEY on team_abbrev.
      SQLite enforces FK constraints (when PRAGMA foreign_keys=ON), so the
      teams table must be populated before any stats rows can be inserted.

    INSERT OR IGNORE so re-running is safe — teams never change after insert.
    """
    conn = get_connection()
    inserted = 0
    with conn:
        for team_name, abbrev in TEAM_NAME_TO_ABBREV.items():
            city, conference = _TEAM_META.get(abbrev, ("", ""))
            conn.execute("""
                INSERT OR IGNORE INTO teams (team_abbrev, team_name, city, conference)
                VALUES (?, ?, ?, ?)
            """, (abbrev, team_name, city, conference))
            inserted += 1
    conn.close()
    logger.info(f"Teams loaded: {inserted} name mappings → {len(_TEAM_META)} unique abbreviations")


# ── Data loading helpers ───────────────────────────────────────────────────

def _safe_int(val) -> int | None:
    """Convert a value to int, returning None for blanks/errors."""
    if pd.isna(val) or str(val).strip() == "":
        return None
    try:
        return int(float(str(val).replace(",", "")))
    except (ValueError, TypeError):
        return None


def _safe_float(val) -> float | None:
    """Convert a value to float, returning None for blanks/errors."""
    if pd.isna(val) or str(val).strip() == "":
        return None
    try:
        return float(str(val).replace(",", "").replace("%", ""))
    except (ValueError, TypeError):
        return None


def _safe_text(val) -> str | None:
    """Convert a value to cleaned string, returning None for blanks."""
    if pd.isna(val):
        return None
    s = str(val).strip()
    return s if s else None


# ── Players table ──────────────────────────────────────────────────────────

def load_players(draft_df: pd.DataFrame, skater_df: pd.DataFrame, goalie_df: pd.DataFrame):
    """
    Populate the players table from the combined skater/goalie/draft data.

    Strategy:
      1. All player_ids in skater_df or goalie_df go into the table.
      2. We join draft_df to get draft info.  Missing = undrafted.
      3. INSERT OR REPLACE so re-running is safe (idempotent).

    WHY merge here rather than storing draft_df's player_name?
      Skater/goalie CSVs have the cleaned display name.
      The draft CSV has names at draft time (may differ for European names).
      We prefer the HR team-page name as it's what HR uses consistently.
    """
    # Build a draft lookup: player_id → draft info
    draft_map = {}
    if not draft_df.empty:
        has_id = draft_df[draft_df["player_id"].notna() & (draft_df["player_id"] != "")]
        for _, row in has_id.iterrows():
            pid = str(row["player_id"]).strip()
            if pid and pid not in draft_map:
                draft_map[pid] = {
                    "draft_year":    _safe_int(row.get("draft_year")),
                    "draft_round":   _safe_int(row.get("round")),
                    "overall_pick":  _safe_int(row.get("overall_pick")),
                    "drafting_team": _safe_text(row.get("drafting_team")),
                }

    # Collect all unique players from stats tables
    player_records = {}

    for df, pos_default in [(skater_df, None), (goalie_df, "G")]:
        if df.empty:
            continue
        for _, row in df.iterrows():
            pid = _safe_text(row.get("player_id"))
            if not pid:
                continue
            if pid not in player_records:
                pos = _safe_text(row.get("position")) or pos_default
                player_records[pid] = {
                    "player_id":   pid,
                    "player_name": _safe_text(row.get("player_name")),
                    "position":    pos,
                    "nationality": None,   # not on team pages; can enrich later
                }

    conn = get_connection()
    inserted = 0
    with conn:
        for pid, info in player_records.items():
            draft = draft_map.get(pid, {})
            is_undrafted = 0 if draft else 1
            conn.execute("""
                INSERT OR REPLACE INTO players
                    (player_id, player_name, position, nationality,
                     draft_year, draft_round, overall_pick, drafting_team, is_undrafted)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                info["player_id"],
                info["player_name"],
                info["position"],
                info["nationality"],
                draft.get("draft_year"),
                draft.get("draft_round"),
                draft.get("overall_pick"),
                draft.get("drafting_team"),
                is_undrafted,
            ))
            inserted += 1

    conn.close()
    logger.info(f"Players loaded: {inserted} rows")
    undrafted = sum(1 for p in player_records if p not in draft_map)
    logger.info(f"  Undrafted (no draft entry): {undrafted}")


# ── Skater stats table ─────────────────────────────────────────────────────

def load_skater_stats(df: pd.DataFrame):
    """
    Load the combined skater playoff stats into skater_stats table.
    Uses INSERT OR REPLACE so re-running rebuilds cleanly.
    """
    if df.empty:
        logger.warning("No skater data to load")
        return

    conn = get_connection()
    inserted = 0
    skipped = 0

    with conn:
        for _, row in df.iterrows():
            pid = _safe_text(row.get("player_id"))
            season = _safe_int(row.get("season"))
            if not pid or not season:
                skipped += 1
                continue

            conn.execute("""
                INSERT OR REPLACE INTO skater_stats (
                    season, player_id, team,
                    gp, goals, assists, points, plus_minus, pim,
                    ev_goals, pp_goals, sh_goals, gw_goals,
                    ev_assists, pp_assists, sh_assists,
                    shots, shot_pct, toi, atoi,
                    blocks, hits, takeaways, giveaways,
                    fo_wins, fo_losses, fo_pct, awards
                ) VALUES (
                    ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?
                )
            """, (
                season,
                pid,
                _safe_text(row.get("team")),
                _safe_int(row.get("gp")),
                _safe_int(row.get("goals")),
                _safe_int(row.get("assists")),
                _safe_int(row.get("points")),
                _safe_int(row.get("plus_minus")),
                _safe_int(row.get("pim")),
                _safe_int(row.get("ev_goals")),
                _safe_int(row.get("pp_goals")),
                _safe_int(row.get("sh_goals")),
                _safe_int(row.get("gw_goals")),
                _safe_int(row.get("ev_assists")),
                _safe_int(row.get("pp_assists")),
                _safe_int(row.get("sh_assists")),
                _safe_int(row.get("shots")),
                _safe_float(row.get("shot_pct")),
                _safe_text(row.get("toi")),
                _safe_text(row.get("atoi")),
                _safe_int(row.get("blocks")),
                _safe_int(row.get("hits")),
                _safe_int(row.get("takeaways")),
                _safe_int(row.get("giveaways")),
                _safe_int(row.get("fo_wins")),
                _safe_int(row.get("fo_losses")),
                _safe_float(row.get("fo_pct")),
                _safe_text(row.get("awards")),
            ))
            inserted += 1

    conn.close()
    logger.info(f"Skater stats loaded: {inserted} rows  (skipped: {skipped} missing IDs)")


# ── Goalie stats table ─────────────────────────────────────────────────────

def load_goalie_stats(df: pd.DataFrame):
    """Load combined goalie playoff stats."""
    if df.empty:
        logger.warning("No goalie data to load")
        return

    conn = get_connection()
    inserted = 0
    with conn:
        for _, row in df.iterrows():
            pid = _safe_text(row.get("player_id"))
            season = _safe_int(row.get("season"))
            if not pid or not season:
                continue

            conn.execute("""
                INSERT OR REPLACE INTO goalie_stats (
                    season, player_id, team,
                    gp, games_started, wins, losses, ties_ot,
                    goals_against, shots_against, saves, save_pct, gaa,
                    shutouts, minutes, quality_starts, qs_pct, gsaa
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                season,
                pid,
                _safe_text(row.get("team")),
                _safe_int(row.get("gp")),
                _safe_int(row.get("games_started")),
                _safe_int(row.get("wins")),
                _safe_int(row.get("losses")),
                _safe_int(row.get("ties_ot")),
                _safe_int(row.get("goals_against")),
                _safe_int(row.get("shots_against")),
                _safe_int(row.get("saves")),
                _safe_float(row.get("save_pct")),
                _safe_float(row.get("gaa")),
                _safe_int(row.get("shutouts")),
                _safe_text(row.get("minutes")),
                _safe_int(row.get("quality_starts")),
                _safe_float(row.get("qs_pct")),
                _safe_float(row.get("gsaa")),
            ))
            inserted += 1

    conn.close()
    logger.info(f"Goalie stats loaded: {inserted} rows")


# ── Team / bracket tables ─────────────────────────────────────────────────

def load_playoff_teams(df: pd.DataFrame):
    """Load team playoff records (from bracket 'teams' table)."""
    if df.empty:
        return
    conn = get_connection()
    inserted = 0
    with conn:
        for _, row in df.iterrows():
            conn.execute("""
                INSERT OR REPLACE INTO playoff_teams
                    (season, team_abbrev, wins, losses, gp,
                     goals_for, goals_against, goal_diff, round_reached, champion)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                _safe_int(row.get("season")),
                _safe_text(row.get("team_abbrev")),
                _safe_int(row.get("wins")),
                _safe_int(row.get("losses")),
                _safe_int(row.get("gp")),
                _safe_int(row.get("goals_for")),
                _safe_int(row.get("goals_against")),
                _safe_int(row.get("goal_diff")),
                _safe_int(row.get("round_reached")),
                _safe_int(row.get("champion")),
            ))
            inserted += 1
    conn.close()
    logger.info(f"Playoff teams loaded: {inserted} rows")


def load_playoff_series(df: pd.DataFrame):
    """Load series results."""
    if df.empty:
        return
    conn = get_connection()
    inserted = 0
    with conn:
        for _, row in df.iterrows():
            conn.execute("""
                INSERT OR REPLACE INTO playoff_series
                    (series_id, season, round, team_high, team_low,
                     winner, series_length, wins_high, wins_low)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                _safe_text(row.get("series_id")),
                _safe_int(row.get("season")),
                _safe_int(row.get("round")),
                _safe_text(row.get("team_high")),
                _safe_text(row.get("team_low")),
                _safe_text(row.get("winner")),
                _safe_int(row.get("series_length")),
                _safe_int(row.get("wins_high")),
                _safe_int(row.get("wins_low")),
            ))
            inserted += 1
    conn.close()
    logger.info(f"Playoff series loaded: {inserted} rows")


def load_playoff_games(df: pd.DataFrame):
    """Load game-by-game log."""
    if df.empty:
        return
    conn = get_connection()
    inserted = 0
    with conn:
        for _, row in df.iterrows():
            conn.execute("""
                INSERT OR REPLACE INTO playoff_games
                    (game_id, series_id, season, game_number, game_date,
                     home_team, away_team, home_score, away_score,
                     went_to_ot, went_to_so)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                _safe_text(row.get("game_id")),
                _safe_text(row.get("series_id")),
                _safe_int(row.get("season")),
                _safe_int(row.get("game_number")),
                _safe_text(row.get("game_date")),
                _safe_text(row.get("home_team")),
                _safe_text(row.get("away_team")),
                _safe_int(row.get("home_score")),
                _safe_int(row.get("away_score")),
                _safe_int(row.get("went_to_ot")),
                _safe_int(row.get("went_to_so")),
            ))
            inserted += 1
    conn.close()
    logger.info(f"Playoff games loaded: {inserted} rows")


# ── Quick query helpers ────────────────────────────────────────────────────

def query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    """
    Run a SELECT query and return all rows.

    IMPORTANT: always use parameterized queries.
    NEVER do:  f"SELECT * FROM players WHERE name = '{name}'"
    ALWAYS do: query("SELECT * FROM players WHERE name = ?", (name,))

    WHY? SQL injection.  Even for personal projects, building good habits
    matters — and f-string SQL is how production databases get compromised.
    """
    conn = get_connection()
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return rows


def query_df(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Run a SELECT and return results as a pandas DataFrame."""
    conn = get_connection()
    df = pd.read_sql_query(sql, conn, params=params)
    conn.close()
    return df
