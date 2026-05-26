"""
scrapers/draft.py

Scrapes every NHL Entry Draft class from Hockey-Reference and builds a lookup
table: player_id → { draft_year, round, overall_pick, drafting_team }

Players who appear in our playoff data but are NOT found here are labeled
"Undrafted" later when we join the datasets together.

URL pattern discovered during exploration:
  https://www.hockey-reference.com/draft/NHL_{YEAR}_entry.html

Table ID: 'stats' (directly in page, not hidden in comments)

Round tracking:
  The tbody contains separator rows with class 'over_header' and 'thead'.
  These rows contain text like 'Round 2', 'Round 3', etc.
  We start at round=1 (no separator for the first round) and increment
  whenever we see one of these separator rows.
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

# Draft years to scrape.
# A player in the 2000 playoffs could theoretically have been drafted in the
# 1980s (if they were in their late 30s).  Going back to 1969 covers everyone.
DRAFT_START_YEAR = 1969
DRAFT_END_YEAR   = 2025  # most recent completed draft


def _parse_draft_page(html: str, draft_year: int) -> pd.DataFrame:
    """
    Parse one draft year's page and return a DataFrame with one row per pick.

    Columns returned:
      draft_year, round, overall_pick, player_id, player_name,
      position, nationality, drafting_team, amateur_team
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", id="stats")

    if table is None:
        logger.warning(f"  {draft_year}: no 'stats' table found — page may have different format")
        return pd.DataFrame()

    tbody = table.find("tbody")
    if not tbody:
        return pd.DataFrame()

    rows = []
    current_round = 1  # Round 1 picks come before any separator row

    for tr in tbody.find_all("tr"):
        classes = tr.attrs.get("class", [])

        # ── Separator rows — detect round change ─────────────────────────
        # over_header rows look like: ['', 'Round 2', '', '', 'NHL Scoring Stats', ...]
        if "over_header" in classes:
            text = tr.get_text(" ", strip=True)
            m = re.search(r"Round\s+(\d+)", text)
            if m:
                current_round = int(m.group(1))
            continue  # Not a data row

        # Skip repeated column header rows
        if "thead" in classes:
            continue

        cells = tr.find_all(["th", "td"])
        if not cells:
            continue

        # ── Extract fields ───────────────────────────────────────────────
        # Column order (confirmed from exploration):
        #   0=Overall, 1=Team, 2=Player, 3=Nat., 4=Pos, 5=Age, 6=To,
        #   7=AmateurTeam, 8=GP(skater), ...
        player_id   = None
        player_name = ""
        overall_pick = ""
        drafting_team = ""
        nationality  = ""
        position     = ""
        amateur_team = ""

        for i, cell in enumerate(cells):
            text = cell.get_text(strip=True)
            # Extract player_id from the <a> tag in the Player cell (col 2)
            if i == 2:
                player_name = text
                anchor = cell.find("a", href=True)
                if anchor and "/players/" in anchor["href"]:
                    m = re.search(r"/players/\w/(\w+)\.html", anchor["href"])
                    player_id = m.group(1) if m else None
            elif i == 0:
                overall_pick = text
            elif i == 1:
                drafting_team = text
            elif i == 3:
                nationality = text
            elif i == 4:
                position = text
            elif i == 7:
                amateur_team = text

        # Skip completely empty rows or rows without a pick number
        if not overall_pick or not player_name:
            continue

        rows.append({
            "draft_year":    draft_year,
            "round":         current_round,
            "overall_pick":  overall_pick,
            "player_id":     player_id,   # None = drafted but never played in NHL
            "player_name":   player_name,
            "position":      position,
            "nationality":   nationality,
            "drafting_team": drafting_team,
            "amateur_team":  amateur_team,
        })

    return pd.DataFrame(rows)


def scrape_draft_year(session, year: int) -> pd.DataFrame:
    """Fetch and parse one draft class. Returns a DataFrame."""
    url = f"{config.HR_BASE}/draft/NHL_{year}_entry.html"
    logger.info(f"  Fetching {year} draft: {url}")

    try:
        response = polite_get(session, url, delay=config.HR_DELAY_SECONDS)
    except Exception as e:
        logger.error(f"  Failed to fetch {year} draft: {e}")
        return pd.DataFrame()

    df = _parse_draft_page(response.text, year)
    logger.info(f"  {year}: {len(df)} picks, {df['player_id'].notna().sum()} with NHL player IDs")
    return df


def scrape_all_drafts(start: int = DRAFT_START_YEAR, end: int = DRAFT_END_YEAR) -> pd.DataFrame:
    """
    Scrape all draft classes and save a combined CSV.

    Also saves per-year files for resilience (can resume after a crash).
    The combined CSV is the canonical draft lookup used by downstream steps.
    """
    session = make_session()
    all_frames = []

    for year in range(start, end + 1):
        out_path = config.DATA_RAW / f"draft_{year}.csv"

        if out_path.exists():
            logger.info(f"  {year}: already scraped, loading from disk")
            all_frames.append(pd.read_csv(out_path, dtype=str))
            continue

        df = scrape_draft_year(session, year)

        if not df.empty:
            df.to_csv(out_path, index=False, encoding="utf-8")
            all_frames.append(df)

    if not all_frames:
        return pd.DataFrame()

    combined = pd.concat(all_frames, ignore_index=True)
    combined.to_csv(config.DATA_RAW / "draft_all.csv", index=False, encoding="utf-8")
    logger.info(f"\nDraft lookup complete: {len(combined):,} total picks across {end - start + 1} years")
    logger.info(f"  Picks with NHL player IDs: {combined['player_id'].notna().sum():,}")

    return combined


def build_draft_lookup(draft_df: pd.DataFrame = None) -> dict:
    """
    Convert the draft DataFrame into a fast lookup dictionary.

    Returns:
      { player_id: { draft_year, round, overall_pick, drafting_team } }

    Players not in this dict → "Undrafted" when joining to playoff data.

    WHY a dict instead of another DataFrame join?
    Dicts give O(1) lookup.  When we process 5,000+ player-season rows,
    a dict lookup is much faster than a DataFrame merge per row.
    """
    if draft_df is None:
        path = config.DATA_RAW / "draft_all.csv"
        if not path.exists():
            raise FileNotFoundError("Run scrape_all_drafts() first to build draft_all.csv")
        draft_df = pd.read_csv(path, dtype=str)

    # Only keep rows where we have a player_id (drafted players who made the NHL)
    has_id = draft_df[draft_df["player_id"].notna() & (draft_df["player_id"] != "")]

    lookup = {}
    for _, row in has_id.iterrows():
        pid = row["player_id"]
        # If a player appears twice (extremely rare re-entry draft edge case), keep first entry
        if pid not in lookup:
            lookup[pid] = {
                "draft_year":    row.get("draft_year", ""),
                "draft_round":   row.get("round", ""),
                "overall_pick":  row.get("overall_pick", ""),
                "drafting_team": row.get("drafting_team", ""),
            }

    logger.info(f"Draft lookup built: {len(lookup):,} player entries")
    return lookup
