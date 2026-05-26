"""
scrapers/bracket.py

Scrapes the playoff bracket page for each season to get:
  - Playoff team records (GP, W, L, GF, GA — from the 'teams' table)
  - Series results (round, teams, winner, series length)
  - Game-by-game log (date, home/away, scores, OT flag)

URL pattern:  https://www.hockey-reference.com/playoffs/NHL_{YEAR}.html

Tables used:
  'all_playoffs'  — directly in page — series headers + game rows
  'teams'         — directly in page — team records
  'ots'           — directly in page — overtime game details (bonus data)

What this file teaches:
  - Stateful parsing: tracking "current series" context while looping rows
  - String splitting on dynamic separators ("WinneroverLoser")
  - Date parsing without a year (we supply the year from context)
  - Deriving computed values (round_reached, champion) from parsed data
"""

import re
import logging
import pandas as pd
from bs4 import BeautifulSoup
from pathlib import Path
from datetime import datetime
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from scrapers.hockey_reference import TEAM_NAME_TO_ABBREV, NO_PLAYOFF_YEARS
from utils.helpers import make_session, polite_get

logger = logging.getLogger(__name__)


# ── Round name → round number ──────────────────────────────────────────────
# Hockey-Reference has used different names across eras.  All variants mapped.
ROUND_NAME_MAP = {
    # Modern naming (2004–present)
    "First Round":              1,
    "Second Round":             2,
    "Conference Finals":        3,
    "Conference Final":         3,
    "Stanley Cup Final":        4,
    "Stanley Cup Finals":       4,
    "Final":                    4,
    # Pre-2004 naming
    "Conference Quarterfinals": 1,
    "Conference Semifinals":    2,
    # 2020 bubble — qualifying round treated as round 1
    "Qualifying Round":         1,
    "Quarterfinals":            1,
    "Semifinals":               2,
}

MONTH_MAP = {
    "April": 4, "May": 5, "June": 6, "July": 7,
}


def _team_abbrev(name: str) -> str | None:
    """Look up a team's HR abbreviation from its full name.  Returns None if unknown."""
    name = name.strip()
    abbrev = TEAM_NAME_TO_ABBREV.get(name)
    if not abbrev:
        logger.warning(f"Unknown team name in bracket: '{name}'")
    return abbrev


def _parse_date(date_raw: str, year: int) -> str | None:
    """
    Convert 'June\xa08' or 'May 23' → '2024-06-08'.

    \xa0 is a non-breaking space — common in HR HTML.
    The year isn't in the date string, we add it from context.
    """
    clean = date_raw.replace("\xa0", " ").strip()
    parts = clean.split()
    if len(parts) == 2:
        month = MONTH_MAP.get(parts[0])
        if month:
            try:
                return f"{year}-{month:02d}-{int(parts[1]):02d}"
            except ValueError:
                pass
    return None


def _parse_ot_flag(ot_raw: str) -> tuple[int, int]:
    """
    Parse the OT indicator cell.
    Returns (went_to_ot, went_to_so) as 0/1 integers.

    Examples:
      ''       → (0, 0)
      '(OT)'   → (1, 0)
      '(2OT)'  → (1, 0)
      '(3OT)'  → (1, 0)
      '(SO)'   → (1, 1)
    """
    raw = ot_raw.strip().upper()
    if not raw:
        return 0, 0
    if "SO" in raw:
        return 1, 1
    if "OT" in raw:
        return 1, 0
    return 0, 0


# ── Main parsers ───────────────────────────────────────────────────────────

def _parse_teams_table(soup: BeautifulSoup, year: int) -> list[dict]:
    """
    Parse the 'teams' table → list of playoff team records.

    Columns: Rk, Team, GP, W, L, T, OW, OL, W-L%, G, GA, DIFF
    We want: team_abbrev, GP, W, L, G (goals for), GA, DIFF
    """
    table = soup.find("table", id="teams")
    if not table:
        logger.warning(f"  {year}: no 'teams' table found")
        return []

    records = []
    tbody = table.find("tbody")
    for tr in tbody.find_all("tr"):
        classes = tr.attrs.get("class", [])
        if "thead" in classes:
            continue
        cells = [td.get_text(strip=True) for td in tr.find_all(["th", "td"])]
        if len(cells) < 12 or not cells[1]:
            continue

        team_name = cells[1]
        abbrev = _team_abbrev(team_name)
        if not abbrev:
            continue

        records.append({
            "season":       year,
            "team_abbrev":  abbrev,
            "gp":           cells[2],
            "wins":         cells[3],
            "losses":       cells[4],
            "goals_for":    cells[9],
            "goals_against":cells[10],
            "goal_diff":    cells[11],
        })

    return records


def _parse_all_playoffs_table(soup: BeautifulSoup, year: int) -> tuple[list[dict], list[dict]]:
    """
    Parse the 'all_playoffs' table → (series_list, game_list).

    The table mixes three row types that we distinguish by content:

    1. SERIES HEADER rows  — col[0] is a round name, col[2] is "WinneroverLoser"
    2. TOGGLEABLE rows     — class='toggleable', duplicate data → SKIP
    3. GAME rows           — col[0] starts with 'Game ', col[1] is a date

    We parse the table top-to-bottom maintaining a `current_series` pointer.
    Each game row inherits the current series context.
    """
    table = soup.find("table", id="all_playoffs")
    if not table:
        logger.warning(f"  {year}: no 'all_playoffs' table found")
        return [], []

    tbody = table.find("tbody")
    if not tbody:
        return [], []

    series_list = []
    game_list   = []
    current_series = None  # updated when we hit a series header row
    series_counter = 0     # used to build unique series_id values

    for tr in tbody.find_all("tr"):
        classes = tr.attrs.get("class", [])

        # Skip the duplicate toggleable summary rows
        if "toggleable" in classes:
            continue

        cells = [td.get_text(strip=True).replace("\xa0", " ")
                 for td in tr.find_all(["th", "td"])]

        if len(cells) < 3 or not cells[0].strip():
            continue

        col0 = cells[0].strip()

        # ── SERIES HEADER ROW ───────────────────────────────────────────
        if col0 in ROUND_NAME_MAP:
            round_num = ROUND_NAME_MAP[col0]
            series_result = cells[1].strip()   # e.g. "4-3"
            over_text     = cells[2].strip()   # e.g. "Edmonton OilersoverFlorida Panthers"

            # Split "WinneroverLoser" on literal "over"
            # Safe because no NHL team name contains the word "over"
            if "over" in over_text:
                winner_name, loser_name = over_text.split("over", 1)
            else:
                logger.warning(f"  {year}: can't parse 'over' string: {over_text!r}")
                current_series = None
                continue

            winner_abbrev = _team_abbrev(winner_name)
            loser_abbrev  = _team_abbrev(loser_name)

            # Parse series win totals from "4-3"
            wins_winner, wins_loser = 0, 0
            m = re.match(r"(\d+)-(\d+)", series_result)
            if m:
                wins_winner = int(m.group(1))
                wins_loser  = int(m.group(2))

            series_length = wins_winner + wins_loser
            series_counter += 1

            # Build a readable series_id (sorted team names for consistency)
            pair = sorted([winner_abbrev or "UNK", loser_abbrev or "UNK"])
            series_id = f"{year}_R{round_num}_{pair[0]}_{pair[1]}"

            current_series = {
                "series_id":     series_id,
                "season":        year,
                "round":         round_num,
                "team_high":     winner_abbrev,   # winner gets "high" slot
                "team_low":      loser_abbrev,
                "winner":        winner_abbrev,
                "series_length": series_length,
                "wins_high":     wins_winner,
                "wins_low":      wins_loser,
            }
            series_list.append(current_series)

        # ── GAME ROW ────────────────────────────────────────────────────
        elif col0.startswith("Game ") and current_series is not None:
            if len(cells) < 6:
                continue

            # Extract game number ("Game 7" → 7)
            m = re.match(r"Game\s+(\d+)", col0)
            game_num = int(m.group(1)) if m else 0

            date_str   = cells[1]
            away_team  = cells[2].strip()
            away_score = cells[3].strip()
            home_team  = cells[4].strip()
            home_score = cells[5].strip()
            ot_raw     = cells[6].strip() if len(cells) > 6 else ""

            went_to_ot, went_to_so = _parse_ot_flag(ot_raw)
            game_date = _parse_date(date_str, year)

            away_abbrev = _team_abbrev(away_team)
            home_abbrev = _team_abbrev(home_team)

            game_id = f"{current_series['series_id']}_G{game_num}"

            game_list.append({
                "game_id":     game_id,
                "series_id":   current_series["series_id"],
                "season":      year,
                "game_number": game_num,
                "game_date":   game_date,
                "home_team":   home_abbrev,
                "away_team":   away_abbrev,
                "home_score":  home_score,
                "away_score":  away_score,
                "went_to_ot":  went_to_ot,
                "went_to_so":  went_to_so,
            })

    return series_list, game_list


def _derive_round_reached(series_list: list[dict]) -> dict[str, int]:
    """
    For each team, determine the furthest round they reached.

    Logic:
      - The LOSER of a series reached that round (then was eliminated)
      - The WINNER of the Final (round 4) also reached round 4 (as champion)

    Returns: { team_abbrev: round_number }
    """
    round_reached = {}

    for s in series_list:
        # Loser: their journey ended at this round
        loser = s.get("team_low")
        if loser:
            round_reached[loser] = max(round_reached.get(loser, 0), s["round"])

        # Winner: at minimum they reached this round (may go further)
        winner = s.get("team_high")
        if winner:
            round_reached[winner] = max(round_reached.get(winner, 0), s["round"])

    return round_reached


def scrape_bracket_year(session, year: int) -> tuple[list, list, list]:
    """
    Fetch and parse one year's bracket page.
    Returns (team_records, series_list, game_list).
    """
    url = f"{config.HR_BASE}/playoffs/NHL_{year}.html"
    logger.info(f"  Fetching {year} bracket: {url}")

    response = polite_get(session, url, delay=config.HR_DELAY_SECONDS)
    soup = BeautifulSoup(response.text, "lxml")

    team_records        = _parse_teams_table(soup, year)
    series_list, games  = _parse_all_playoffs_table(soup, year)
    round_reached       = _derive_round_reached(series_list)

    # Enrich team_records with round_reached + champion flag
    final_series = next((s for s in series_list if s["round"] == 4), None)
    champion_abbrev = final_series["winner"] if final_series else None

    for rec in team_records:
        abbrev = rec["team_abbrev"]
        rec["round_reached"] = round_reached.get(abbrev, 1)
        rec["champion"]      = 1 if abbrev == champion_abbrev else 0

    logger.info(
        f"  {year}: {len(team_records)} teams, "
        f"{len(series_list)} series, {len(games)} games"
    )
    return team_records, series_list, games


def scrape_all_brackets(start: int = config.START_YEAR, end: int = config.END_YEAR) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Scrape all bracket years and save CSVs.

    Output files:
      data/raw/bracket_teams_all.csv
      data/raw/bracket_series_all.csv
      data/raw/bracket_games_all.csv
    """
    session = make_session()

    all_teams  = []
    all_series = []
    all_games  = []

    for year in range(start, end + 1):
        if year in NO_PLAYOFF_YEARS:
            logger.info(f"  Skipping {year} (no playoffs)")
            continue

        # Resume support — skip years already scraped
        games_path = config.DATA_RAW / f"bracket_games_{year}.csv"
        if games_path.exists():
            logger.info(f"  {year}: already scraped, loading from disk")
            all_teams.append(pd.read_csv(config.DATA_RAW / f"bracket_teams_{year}.csv", dtype=str))
            all_series.append(pd.read_csv(config.DATA_RAW / f"bracket_series_{year}.csv", dtype=str))
            all_games.append(pd.read_csv(config.DATA_RAW / f"bracket_games_{year}.csv", dtype=str))
            continue

        try:
            teams, series, games = scrape_bracket_year(session, year)

            if teams:
                df_t = pd.DataFrame(teams)
                df_t.to_csv(config.DATA_RAW / f"bracket_teams_{year}.csv", index=False)
                all_teams.append(df_t)

            if series:
                df_s = pd.DataFrame(series)
                df_s.to_csv(config.DATA_RAW / f"bracket_series_{year}.csv", index=False)
                all_series.append(df_s)

            if games:
                df_g = pd.DataFrame(games)
                df_g.to_csv(config.DATA_RAW / f"bracket_games_{year}.csv", index=False)
                all_games.append(df_g)

        except Exception as e:
            logger.error(f"  Failed to scrape {year} bracket: {e}")
            continue

    # Build combined files
    df_teams  = pd.concat(all_teams,  ignore_index=True) if all_teams  else pd.DataFrame()
    df_series = pd.concat(all_series, ignore_index=True) if all_series else pd.DataFrame()
    df_games  = pd.concat(all_games,  ignore_index=True) if all_games  else pd.DataFrame()

    df_teams.to_csv( config.DATA_RAW / "bracket_teams_all.csv",  index=False)
    df_series.to_csv(config.DATA_RAW / "bracket_series_all.csv", index=False)
    df_games.to_csv( config.DATA_RAW / "bracket_games_all.csv",  index=False)

    logger.info(f"Bracket scrape complete: {len(df_teams)} team-seasons, "
                f"{len(df_series)} series, {len(df_games)} games")

    return df_teams, df_series, df_games
