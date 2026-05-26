"""
Central configuration for the NHL Playoff DB project.
All constants and paths live here so other files import from one place.
"""

from pathlib import Path

# ── Paths ──────────────────────────────────────────────────────────────────
BASE_DIR       = Path(__file__).parent
DATA_RAW       = BASE_DIR / "data" / "raw"
DATA_PROCESSED = BASE_DIR / "data" / "processed"
DATABASE_PATH  = BASE_DIR / "database" / "nhl_playoffs.db"
EXPORTS_DIR    = BASE_DIR / "exports"

# ── Scraping scope ─────────────────────────────────────────────────────────
START_YEAR = 2000   # first playoff year to collect
END_YEAR   = 2026   # inclusive

MIN_PLAYOFF_GAMES = 4  # players must appear in at least this many games

# ── Rate limiting (be polite to servers) ──────────────────────────────────
#   Hockey-Reference asks for ~1 req / 3-4 sec; we use 4 to be safe.
HR_DELAY_SECONDS   = 4.0   # hockey-reference.com
NHL_DELAY_SECONDS  = 1.0   # api-web.nhle.com  (official API, more lenient)
PP_DELAY_SECONDS   = 3.0   # puckpedia.com

# ── Base URLs ──────────────────────────────────────────────────────────────
HR_BASE  = "https://www.hockey-reference.com"
NHL_API  = "https://api-web.nhle.com/v1"
PP_BASE  = "https://puckpedia.com"
