"""
scrapers/hockey_reference.py

Scrapes NHL playoff player stats from hockey-reference.com.

Strategy discovered during exploration:
  - Playoff bracket page  (/playoffs/NHL_YYYY.html)
      → 'teams' table:  which teams played that year (for record-keeping)
  - Team season page  (/teams/ABBREV/YYYY.html)
      → 'player_stats_post' table:  skater playoff stats (DIRECT, not hidden)
      → 'goalie_stats_post' table:  goalie playoff stats (DIRECT)

WHY team pages instead of a single "all players" page?
  Hockey-Reference does not publish a single aggregate table with all playoff
  skaters across all teams for a given year.  The per-team season page is the
  only free, unpaywalled source that has individual player playoff stats AND
  the player_id we need to cross-reference draft data.
"""

import re
import logging
import pandas as pd
from bs4 import BeautifulSoup
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from utils.helpers import make_session, polite_get

logger = logging.getLogger(__name__)


# ── Team name → HR abbreviation mapping ───────────────────────────────────
# Full names appear in the bracket page's 'teams' table.
# Abbreviations are needed to build team page URLs.
# Historical names included (e.g. "Mighty Ducks", "Phoenix Coyotes").
TEAM_NAME_TO_ABBREV = {
    # A
    "Anaheim Ducks":              "ANA",   # 2007-present
    "Mighty Ducks of Anaheim":    "MDA",   # HR abbreviation through 2006
    "Arizona Coyotes":            "ARI",
    "Atlanta Thrashers":          "ATL",
    # B
    "Boston Bruins":              "BOS",
    "Buffalo Sabres":             "BUF",
    # C
    "Calgary Flames":             "CGY",
    "Carolina Hurricanes":        "CAR",
    "Chicago Blackhawks":         "CHI",
    "Colorado Avalanche":         "COL",
    "Columbus Blue Jackets":      "CBJ",
    # D
    "Dallas Stars":               "DAL",
    "Detroit Red Wings":          "DET",
    # E
    "Edmonton Oilers":            "EDM",
    # F
    "Florida Panthers":           "FLA",
    # L
    "Los Angeles Kings":          "LAK",
    # M
    "Minnesota Wild":             "MIN",
    "Montreal Canadiens":         "MTL",
    # N
    "Nashville Predators":        "NSH",
    "New Jersey Devils":          "NJD",
    "New York Islanders":         "NYI",
    "New York Rangers":           "NYR",
    # O
    "Ottawa Senators":            "OTT",
    # P
    "Philadelphia Flyers":        "PHI",
    "Phoenix Coyotes":            "PHX",
    "Pittsburgh Penguins":        "PIT",
    # S
    "San Jose Sharks":            "SJS",
    "Seattle Kraken":             "SEA",
    "St. Louis Blues":            "STL",
    # T
    "Tampa Bay Lightning":        "TBL",
    "Toronto Maple Leafs":        "TOR",
    # U
    "Utah Hockey Club":           "UTA",   # 2024-25 season name
    "Utah Mammoth":               "UTA",   # 2025-26 rebrand
    # V
    "Vancouver Canucks":          "VAN",
    "Vegas Golden Knights":       "VEG",
    # W
    "Washington Capitals":        "WSH",
    "Winnipeg Jets":              "WPG",
}

# Years with no playoffs (do not attempt to scrape)
NO_PLAYOFF_YEARS = {2005}  # NHL lockout


# ── Internal helpers ───────────────────────────────────────────────────────

def _make_unique_headers(headers: list[str]) -> list[str]:
    """
    Handle duplicate column names in HR tables.

    The skater stats table has EV/PP/SH appearing twice:
      first time  → EV goals, PP goals, SH goals
      second time → EV assists, PP assists, SH assists

    We append '_2', '_3', etc. to duplicates so every column has a unique name.
    """
    seen = {}
    result = []
    for h in headers:
        if h not in seen:
            seen[h] = 0
            result.append(h)
        else:
            seen[h] += 1
            result.append(f"{h}_{seen[h]}")
    return result


def _parse_stats_table(table, year: int, team_abbrev: str) -> pd.DataFrame:
    """
    Convert a BeautifulSoup table element into a clean DataFrame.

    Also extracts player_id from each row's anchor tag.
    """
    if table is None:
        return pd.DataFrame()

    # ── Headers ─────────────────────────────────────────────────────────
    thead = table.find('thead')
    raw_headers = []
    if thead:
        # Use the LAST header row (some tables have a grouping row above)
        last_row = thead.find_all('tr')[-1]
        raw_headers = [th.get_text(strip=True) for th in last_row.find_all(['th', 'td'])]
    headers = _make_unique_headers(raw_headers)

    # ── Rows ─────────────────────────────────────────────────────────────
    tbody = table.find('tbody')
    if not tbody:
        return pd.DataFrame()

    rows = []
    for tr in tbody.find_all('tr'):
        # Skip separator rows that HR inserts to repeat headers mid-table
        classes = tr.attrs.get('class', [])
        if 'thead' in classes or 'over_header' in classes:
            continue

        cells = tr.find_all(['th', 'td'])
        if not cells:
            continue

        row = {'season': year, 'team': team_abbrev}

        for i, cell in enumerate(cells):
            col = headers[i] if i < len(headers) else f'col_{i}'

            # For the Player column, also pull out the player_id from the href
            if col == 'Player':
                anchor = cell.find('a', href=True)
                if anchor:
                    m = re.search(r'/players/\w/(\w+)\.html', anchor['href'])
                    row['player_id'] = m.group(1) if m else None
                else:
                    row['player_id'] = None

            row[col] = cell.get_text(strip=True)

        # Skip rows that are just rank numbers with no player name
        if row.get('Player', '').strip() in ('', 'Player'):
            continue

        rows.append(row)

    return pd.DataFrame(rows)


def _rename_skater_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    Rename HR's cryptic column names to readable ones.
    The '_2' suffix columns are the assist subcategories.
    """
    rename_map = {
        'Rk':      'rank',
        'Player':  'player_name',
        'Age':     'age',
        'Pos':     'position',
        'GP':      'gp',
        'G':       'goals',
        'A':       'assists',
        'PTS':     'points',
        '+/-':     'plus_minus',
        'PIM':     'pim',
        'EVG':     'ev_goals',
        'PPG':     'pp_goals',
        'SHG':     'sh_goals',
        'GWG':     'gw_goals',
        'EV':      'ev_assists',    # first EV col = goal assists by type
        'PP':      'pp_assists',
        'SH':      'sh_assists',
        'SOG':     'shots',
        'SPCT':    'shot_pct',
        'TSA':     'total_shot_attempts',
        'TOI':     'toi',
        'ATOI':    'atoi',
        'FOW':     'fo_wins',
        'FOL':     'fo_losses',
        'FO%':     'fo_pct',
        'BLK':     'blocks',
        'HIT':     'hits',
        'TAKE':    'takeaways',
        'GIVE':    'giveaways',
        'Awards':  'awards',
    }
    # Also handle older column names some years use
    rename_map.update({
        'EV_1':  'ev_assists',
        'PP_1':  'pp_assists',
        'SH_1':  'sh_assists',
    })
    return df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})


def _rename_goalie_columns(df: pd.DataFrame) -> pd.DataFrame:
    rename_map = {
        'Rk':    'rank',
        'Player':'player_name',
        'Age':   'age',
        'GP':    'gp',
        'GS':    'games_started',
        'W':     'wins',
        'L':     'losses',
        'T/O':   'ties_ot',
        'GA':    'goals_against',
        'SA':    'shots_against',
        'SV':    'saves',
        'SV%':   'save_pct',
        'GAA':   'gaa',
        'SO':    'shutouts',
        'MIN':   'minutes',
        'QS':    'quality_starts',
        'QS%':   'qs_pct',
        'RBS':   'really_bad_starts',
        'GA%-':  'ga_pct_minus',
        'GSAA':  'gsaa',
    }
    return df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})


# ── Public functions ───────────────────────────────────────────────────────

def get_playoff_teams(session, year: int) -> list[dict]:
    """
    Fetch the bracket page for a given year and return the list of
    teams that participated, including their record and abbreviation.

    Returns a list of dicts: [{team_name, abbrev, gp, w, l, ...}, ...]
    """
    url = f"{config.HR_BASE}/playoffs/NHL_{year}.html"
    response = polite_get(session, url, delay=config.HR_DELAY_SECONDS)
    soup = BeautifulSoup(response.text, 'lxml')

    teams_table = soup.find('table', id='teams')
    if not teams_table:
        logger.warning(f"  No 'teams' table found for {year}")
        return []

    results = []
    tbody = teams_table.find('tbody')
    for tr in tbody.find_all('tr'):
        classes = tr.attrs.get('class', [])
        if 'thead' in classes:
            continue
        cells = tr.find_all(['th', 'td'])
        if len(cells) < 4:
            continue

        team_name = cells[1].get_text(strip=True)
        if team_name in ('', 'League Average'):
            continue

        abbrev = TEAM_NAME_TO_ABBREV.get(team_name)
        if not abbrev:
            logger.warning(f"  Unknown team name: '{team_name}' (year {year}) — add to TEAM_NAME_TO_ABBREV")
            continue

        results.append({
            'season':    year,
            'team_name': team_name,
            'abbrev':    abbrev,
            'gp':        cells[2].get_text(strip=True),
            'wins':      cells[3].get_text(strip=True),
            'losses':    cells[4].get_text(strip=True),
        })

    logger.info(f"  {year}: found {len(results)} playoff teams")
    return results


def scrape_team_playoff_stats(session, team_abbrev: str, year: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Fetch one team's season page and extract skater and goalie playoff stats.

    Returns (skaters_df, goalies_df).
    Columns are renamed to readable names.
    Rows with GP < MIN_PLAYOFF_GAMES are kept — caller filters if needed.
    """
    url = f"{config.HR_BASE}/teams/{team_abbrev}/{year}.html"
    logger.info(f"    Fetching {team_abbrev} {year}: {url}")

    try:
        response = polite_get(session, url, delay=config.HR_DELAY_SECONDS)
    except Exception as e:
        logger.error(f"    Failed to fetch {url}: {e}")
        return pd.DataFrame(), pd.DataFrame()

    soup = BeautifulSoup(response.text, 'lxml')

    skater_table = soup.find('table', id='player_stats_post')
    goalie_table = soup.find('table', id='goalie_stats_post')

    skaters = _parse_stats_table(skater_table, year, team_abbrev)
    goalies = _parse_stats_table(goalie_table, year, team_abbrev)

    if not skaters.empty:
        skaters = _rename_skater_columns(skaters)
        # Convert GP to numeric so we can filter
        skaters['gp'] = pd.to_numeric(skaters['gp'], errors='coerce')

    if not goalies.empty:
        goalies = _rename_goalie_columns(goalies)
        goalies['gp'] = pd.to_numeric(goalies['gp'], errors='coerce')

    return skaters, goalies


def scrape_year(session, year: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Scrape all playoff skater and goalie stats for one year.

    Steps:
      1. Get list of playoff teams from bracket page.
      2. For each team, fetch player_stats_post and goalie_stats_post.
      3. Combine across all teams, deduplicate (players on multiple teams
         may appear twice — we keep the row with more games played).

    Returns (skaters_df, goalies_df) for this year, filtered to GP >= MIN_PLAYOFF_GAMES.
    """
    if year in NO_PLAYOFF_YEARS:
        logger.info(f"Skipping {year} — no playoffs (lockout)")
        return pd.DataFrame(), pd.DataFrame()

    logger.info(f"\n{'='*50}")
    logger.info(f"Scraping {year} playoffs")
    logger.info(f"{'='*50}")

    teams = get_playoff_teams(session, year)
    if not teams:
        return pd.DataFrame(), pd.DataFrame()

    all_skaters = []
    all_goalies = []

    for team in teams:
        abbrev = team['abbrev']
        skaters, goalies = scrape_team_playoff_stats(session, abbrev, year)
        if not skaters.empty:
            all_skaters.append(skaters)
        if not goalies.empty:
            all_goalies.append(goalies)

    # ── Combine and deduplicate ──────────────────────────────────────────
    def combine_and_dedup(frames: list[pd.DataFrame], id_col='player_id') -> pd.DataFrame:
        if not frames:
            return pd.DataFrame()
        combined = pd.concat(frames, ignore_index=True)
        # A player traded mid-season can appear on two team pages.
        # Keep the row with the highest GP (most complete stats).
        if id_col in combined.columns and 'gp' in combined.columns:
            combined = (combined
                        .sort_values('gp', ascending=False)
                        .drop_duplicates(subset=[id_col], keep='first')
                        .reset_index(drop=True))
        return combined

    skaters_df = combine_and_dedup(all_skaters)
    goalies_df = combine_and_dedup(all_goalies)

    # ── Filter by minimum games ──────────────────────────────────────────
    if not skaters_df.empty:
        skaters_df = skaters_df[skaters_df['gp'] >= config.MIN_PLAYOFF_GAMES].copy()
        skaters_df = skaters_df.reset_index(drop=True)

    if not goalies_df.empty:
        goalies_df = goalies_df[goalies_df['gp'] >= config.MIN_PLAYOFF_GAMES].copy()
        goalies_df = goalies_df.reset_index(drop=True)

    logger.info(f"  {year} result: {len(skaters_df)} skaters, {len(goalies_df)} goalies (GP>={config.MIN_PLAYOFF_GAMES})")
    return skaters_df, goalies_df


def scrape_all_years(start: int = config.START_YEAR, end: int = config.END_YEAR) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Full historical scrape: every year from start to end.

    Saves per-year CSVs as it goes (so a crash doesn't lose all progress).
    Also saves combined files at the end.
    """
    session = make_session()
    all_skater_frames = []
    all_goalie_frames = []

    for year in range(start, end + 1):
        # Skip if we already have this year's data
        skater_path = config.DATA_RAW / f"skaters_{year}.csv"
        goalie_path  = config.DATA_RAW / f"goalies_{year}.csv"

        if skater_path.exists() and goalie_path.exists():
            logger.info(f"  {year}: already scraped, loading from disk")
            all_skater_frames.append(pd.read_csv(skater_path))
            all_goalie_frames.append(pd.read_csv(goalie_path))
            continue

        skaters, goalies = scrape_year(session, year)

        if not skaters.empty:
            skaters.to_csv(skater_path, index=False)
            all_skater_frames.append(skaters)

        if not goalies.empty:
            goalies.to_csv(goalie_path, index=False)
            all_goalie_frames.append(goalies)

    # Save combined files
    combined_skaters = pd.DataFrame()
    combined_goalies = pd.DataFrame()

    if all_skater_frames:
        combined_skaters = pd.concat(all_skater_frames, ignore_index=True)
        combined_skaters.to_csv(config.DATA_RAW / "skaters_all.csv", index=False)
        logger.info(f"\nFinal skater dataset: {len(combined_skaters)} rows")

    if all_goalie_frames:
        combined_goalies = pd.concat(all_goalie_frames, ignore_index=True)
        combined_goalies.to_csv(config.DATA_RAW / "goalies_all.csv", index=False)
        logger.info(f"Final goalie dataset: {len(combined_goalies)} rows")

    return combined_skaters, combined_goalies
