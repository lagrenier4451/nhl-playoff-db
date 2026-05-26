-- =============================================================================
-- NHL Playoff Database Schema
-- Engine: SQLite 3
-- =============================================================================
--
-- DESIGN PRINCIPLES:
--   1. Each fact is stored once (normalization) — player names live in 'players',
--      not duplicated in every stats row.
--   2. player_id (from Hockey-Reference) is the universal key linking
--      players across all tables.
--   3. season = the calendar year when the playoffs ended (e.g. 2024 = 2023-24).
--   4. Every table that can link to players, teams, or seasons does so with a
--      foreign key so SQLite can warn us about orphaned rows.
--
-- TABLE INVENTORY:
--   players         — master player registry (one row per player, ever)
--   teams           — master team registry (one row per franchise era)
--   skater_stats    — playoff skater stats per player per season
--   goalie_stats    — playoff goalie stats per player per season
--   contracts       — cap hit per player per season
--   playoff_teams   — which teams participated each year, with records
--   playoff_series  — each series (e.g. "EDM vs FLA, 2024 Final")
--   playoff_games   — each game (date, score, OT flag)
--
-- =============================================================================

PRAGMA foreign_keys = ON;   -- SQLite does NOT enforce FKs by default. Always enable.
PRAGMA journal_mode = WAL;  -- Write-Ahead Logging: faster writes, safer on crash.

-- =============================================================================
-- 1. PLAYERS — master player registry
-- =============================================================================
--
-- WHY a separate table for players?
--   If we stored player_name in every stats row, fixing a misspelling would
--   require updating thousands of rows.  Here we fix it once.
--
-- WHY store draft info here?
--   A player's draft position never changes — it's a property of the player,
--   not of a season.  Storing it in skater_stats would repeat the same value
--   for every year the player appeared.
--
CREATE TABLE IF NOT EXISTS players (
    player_id       TEXT PRIMARY KEY,   -- Hockey-Reference ID (e.g. "mcdavco01")
    player_name     TEXT NOT NULL,
    position        TEXT,               -- C, LW, RW, D, G
    nationality     TEXT,               -- 2-letter country code

    -- Draft information (NULL = undrafted)
    draft_year      INTEGER,
    draft_round     INTEGER,
    overall_pick    INTEGER,
    drafting_team   TEXT,               -- team name at time of draft
    is_undrafted    INTEGER NOT NULL DEFAULT 0  -- 1 = never drafted, 0 = was drafted
                    CHECK (is_undrafted IN (0, 1))
);

-- =============================================================================
-- 2. TEAMS — master team registry
-- =============================================================================
--
-- WHY include team_era?
--   The same franchise can have different names and abbreviations over time.
--   "Mighty Ducks of Anaheim" (MDA) and "Anaheim Ducks" (ANA) are the same
--   franchise but different HR abbreviations.  We track them as separate rows
--   linked by the same franchise_id.
--
CREATE TABLE IF NOT EXISTS teams (
    team_abbrev     TEXT PRIMARY KEY,   -- HR abbreviation (e.g. "EDM", "MDA", "VEG")
    team_name       TEXT NOT NULL,      -- Full name (e.g. "Edmonton Oilers")
    city            TEXT,
    conference      TEXT,               -- "Eastern" or "Western"
    franchise_id    TEXT,               -- Groups renamed teams (e.g. "ANA_FRANCHISE")
    active_from     INTEGER,            -- First season year
    active_to       INTEGER             -- Last season year (NULL = still active)
);

-- =============================================================================
-- 3. SKATER_STATS — one row per skater per playoff year
-- =============================================================================
--
-- WHY season + player_id as composite primary key (not a single ID column)?
--   A player can appear in multiple seasons.  The combination is always unique.
--
-- WHY store both TOI (total) and ATOI (per game)?
--   ATOI is more useful for comparing players who played different numbers of
--   games.  TOI is useful for totals.  We keep both rather than recomputing.
--
CREATE TABLE IF NOT EXISTS skater_stats (
    season          INTEGER NOT NULL,
    player_id       TEXT    NOT NULL,
    team            TEXT    NOT NULL,   -- team abbreviation the player played for

    -- Volume
    gp              INTEGER,            -- games played (always >= 4, per our filter)

    -- Scoring
    goals           INTEGER,
    assists         INTEGER,
    points          INTEGER,
    plus_minus      INTEGER,
    pim             INTEGER,            -- penalty minutes

    -- Goal subtypes
    ev_goals        INTEGER,            -- even-strength goals
    pp_goals        INTEGER,            -- power-play goals
    sh_goals        INTEGER,            -- short-handed goals
    gw_goals        INTEGER,            -- game-winning goals

    -- Assist subtypes
    ev_assists      INTEGER,
    pp_assists      INTEGER,
    sh_assists      INTEGER,

    -- Shooting
    shots           INTEGER,
    shot_pct        REAL,               -- shooting percentage

    -- Ice time
    toi             TEXT,               -- total TOI as "HH:MM:SS" (stored as text, convert when needed)
    atoi            TEXT,               -- average TOI per game as "MM:SS"

    -- Defensive / physical
    blocks          INTEGER,
    hits            INTEGER,
    takeaways       INTEGER,
    giveaways       INTEGER,

    -- Faceoffs
    fo_wins         INTEGER,
    fo_losses       INTEGER,
    fo_pct          REAL,

    -- Awards (e.g. "Smythe-1" = Conn Smythe Trophy)
    awards          TEXT,

    PRIMARY KEY (season, player_id),
    FOREIGN KEY (player_id) REFERENCES players(player_id),
    FOREIGN KEY (team)      REFERENCES teams(team_abbrev)
);

-- =============================================================================
-- 4. GOALIE_STATS — one row per goalie per playoff year
-- =============================================================================
CREATE TABLE IF NOT EXISTS goalie_stats (
    season          INTEGER NOT NULL,
    player_id       TEXT    NOT NULL,
    team            TEXT    NOT NULL,

    gp              INTEGER,
    games_started   INTEGER,
    wins            INTEGER,
    losses          INTEGER,
    ties_ot         INTEGER,            -- ties/overtime losses

    goals_against   INTEGER,
    shots_against   INTEGER,
    saves           INTEGER,
    save_pct        REAL,               -- e.g. 0.912
    gaa             REAL,               -- goals against average
    shutouts        INTEGER,
    minutes         TEXT,               -- total minutes as "MM:SS" or integer

    -- Advanced goalie metrics (available for recent years)
    quality_starts  INTEGER,
    qs_pct          REAL,
    gsaa            REAL,               -- goals saved above average

    PRIMARY KEY (season, player_id),
    FOREIGN KEY (player_id) REFERENCES players(player_id),
    FOREIGN KEY (team)      REFERENCES teams(team_abbrev)
);

-- =============================================================================
-- 5. CONTRACTS — cap hit per player per season
-- =============================================================================
--
-- WHY a separate contracts table instead of columns in skater_stats?
--   A player's contract is a separate concept from their performance.
--   One player can have the same contract across multiple seasons.
--   Also, some players are in the playoffs but on an ELC, expiring contract,
--   or on a PTO — the contract type matters for the value scorer.
--
-- WHERE does this data come from?
--   PuckPedia.com — to be scraped in Phase 4.
--
CREATE TABLE IF NOT EXISTS contracts (
    player_id       TEXT    NOT NULL,
    season          INTEGER NOT NULL,   -- season the playoffs took place in
    cap_hit         REAL,               -- annual average value in dollars
    total_value     REAL,               -- full contract value
    contract_years  INTEGER,            -- length of contract in years
    contract_type   TEXT,               -- 'ELC', 'Bridge', 'Long-Term', 'PTO', 'AHL'
    signing_team    TEXT,               -- team that signed the contract

    PRIMARY KEY (player_id, season),
    FOREIGN KEY (player_id) REFERENCES players(player_id)
);

-- =============================================================================
-- 6. PLAYOFF_TEAMS — records for each team in each playoff year
-- =============================================================================
--
-- This answers questions like:
--   "Which teams won the most playoff games between 2000-2026?"
--   "Which teams had the best win% once they reached the playoffs?"
--
CREATE TABLE IF NOT EXISTS playoff_teams (
    season          INTEGER NOT NULL,
    team_abbrev     TEXT    NOT NULL,
    wins            INTEGER,
    losses          INTEGER,
    gp              INTEGER,
    goals_for       INTEGER,
    goals_against   INTEGER,
    goal_diff       INTEGER,
    round_reached   INTEGER,    -- 1=first round, 2=second, 3=conf final, 4=Stanley Cup Final
    champion        INTEGER NOT NULL DEFAULT 0  -- 1 = Stanley Cup winner
                    CHECK (champion IN (0, 1)),

    PRIMARY KEY (season, team_abbrev),
    FOREIGN KEY (team_abbrev) REFERENCES teams(team_abbrev)
);

-- =============================================================================
-- 7. PLAYOFF_SERIES — one row per series
-- =============================================================================
--
-- WHY separate series and games tables?
--   A series has aggregate info (winner, length, which round) while each game
--   has specific info (date, score, OT).  Separating them avoids repeating
--   "round 4, EDM vs FLA" seven times across game rows.
--
CREATE TABLE IF NOT EXISTS playoff_series (
    series_id       TEXT PRIMARY KEY,   -- e.g. "2024_R4_EDM_FLA"
    season          INTEGER NOT NULL,
    round           INTEGER NOT NULL,   -- 1=first round, 2=second, 3=conf final, 4=SCF
    team_high       TEXT    NOT NULL,   -- higher seed (or home team in tiebreaker)
    team_low        TEXT    NOT NULL,   -- lower seed
    winner          TEXT,               -- team_abbrev of series winner
    series_length   INTEGER,            -- 4, 5, 6, or 7 games
    wins_high       INTEGER,            -- wins by team_high
    wins_low        INTEGER,

    FOREIGN KEY (team_high) REFERENCES teams(team_abbrev),
    FOREIGN KEY (team_low)  REFERENCES teams(team_abbrev)
);

-- =============================================================================
-- 8. PLAYOFF_GAMES — one row per game
-- =============================================================================
--
-- WHY store home/away scores separately instead of winner/loser?
--   Raw scores let us compute margins, total goals, pace metrics later.
--   Derived values (like "winner") are better computed in queries.
--
CREATE TABLE IF NOT EXISTS playoff_games (
    game_id         TEXT PRIMARY KEY,   -- e.g. "2024_R4_G7"
    series_id       TEXT NOT NULL,
    season          INTEGER NOT NULL,
    game_number     INTEGER NOT NULL,   -- game 1-7 within the series
    game_date       TEXT,               -- ISO format: "2024-06-24"
    home_team       TEXT NOT NULL,
    away_team       TEXT NOT NULL,
    home_score      INTEGER,
    away_score      INTEGER,
    went_to_ot      INTEGER NOT NULL DEFAULT 0  CHECK (went_to_ot IN (0, 1)),
    went_to_so      INTEGER NOT NULL DEFAULT 0  CHECK (went_to_so IN (0, 1)),

    FOREIGN KEY (series_id)  REFERENCES playoff_series(series_id),
    FOREIGN KEY (home_team)  REFERENCES teams(team_abbrev),
    FOREIGN KEY (away_team)  REFERENCES teams(team_abbrev)
);

-- =============================================================================
-- 9. PLAYOFF_VALUE_SCORES — computed CVS per player per season
-- =============================================================================
--
-- Populated by scorer/value_scorer.py.  Re-run any time you change weights.
--
CREATE TABLE IF NOT EXISTS playoff_value_scores (
    season              INTEGER NOT NULL,
    player_id           TEXT    NOT NULL,
    pps                 REAL,   -- Playoff Performance Score (weighted pts/game)
    era_factor          REAL,   -- Era normalisation multiplier
    round_depth_bonus   REAL,   -- Round depth multiplier
    draft_scarcity      REAL,   -- Draft position multiplier
    cvs                 REAL,   -- Composite Value Score (product of above)
    points_per_million  REAL,   -- Contract efficiency (NULL if no cap data)
    cvs_rank            INTEGER,-- Rank within this season (1 = highest CVS)

    PRIMARY KEY (season, player_id),
    FOREIGN KEY (player_id) REFERENCES players(player_id)
);

CREATE INDEX IF NOT EXISTS idx_cvs_season ON playoff_value_scores(season);
CREATE INDEX IF NOT EXISTS idx_cvs_score  ON playoff_value_scores(cvs DESC);

-- =============================================================================
-- INDEXES — speed up the most common query patterns
-- =============================================================================
--
-- HOW indexes work:
--   An index is a pre-sorted lookup structure (like a book's index).
--   Without it, every query scans every row.  With it, SQLite jumps
--   directly to matching rows.  The cost: slightly slower writes.
--   We index columns we'll frequently filter or JOIN on.
--
CREATE INDEX IF NOT EXISTS idx_skater_season    ON skater_stats(season);
CREATE INDEX IF NOT EXISTS idx_skater_player    ON skater_stats(player_id);
CREATE INDEX IF NOT EXISTS idx_skater_team      ON skater_stats(team);
CREATE INDEX IF NOT EXISTS idx_goalie_season    ON goalie_stats(season);
CREATE INDEX IF NOT EXISTS idx_goalie_player    ON goalie_stats(player_id);
CREATE INDEX IF NOT EXISTS idx_contracts_player ON contracts(player_id);
CREATE INDEX IF NOT EXISTS idx_contracts_season ON contracts(season);
CREATE INDEX IF NOT EXISTS idx_games_series     ON playoff_games(series_id);
CREATE INDEX IF NOT EXISTS idx_games_season     ON playoff_games(season);
CREATE INDEX IF NOT EXISTS idx_pt_season        ON playoff_teams(season);

-- =============================================================================
-- VIEWS — pre-built queries for common analysis patterns
-- =============================================================================
--
-- WHY views?
--   A view is a saved query you can treat like a table.  Once defined,
--   you write  SELECT * FROM v_player_career  instead of repeating a
--   10-line JOIN every time.
--

-- Career playoff totals per player (across all seasons)
CREATE VIEW IF NOT EXISTS v_player_career AS
SELECT
    p.player_id,
    p.player_name,
    p.position,
    p.nationality,
    CASE WHEN p.is_undrafted = 1 THEN 'Undrafted'
         ELSE 'Round ' || p.draft_round || ' (#' || p.overall_pick || ')'
    END AS draft_status,
    p.drafting_team,
    COUNT(s.season)         AS playoff_seasons,
    SUM(s.gp)               AS career_gp,
    SUM(s.goals)            AS career_goals,
    SUM(s.assists)          AS career_assists,
    SUM(s.points)           AS career_points,
    SUM(s.gw_goals)         AS career_gw_goals,
    ROUND(SUM(s.points) * 1.0 / NULLIF(SUM(s.gp), 0), 2) AS points_per_game
FROM players p
JOIN skater_stats s USING (player_id)
GROUP BY p.player_id;

-- Season snapshot: stats + contract value in one row
CREATE VIEW IF NOT EXISTS v_player_season AS
SELECT
    s.season,
    p.player_id,
    p.player_name,
    p.position,
    s.team,
    s.gp,
    s.goals,
    s.assists,
    s.points,
    s.plus_minus,
    s.gw_goals,
    s.shots,
    s.shot_pct,
    s.atoi,
    s.blocks,
    s.hits,
    CASE WHEN p.is_undrafted = 1 THEN 'Undrafted'
         ELSE 'Round ' || p.draft_round || ' (#' || p.overall_pick || ')'
    END AS draft_status,
    c.cap_hit,
    c.contract_type,
    -- Points per $1M cap hit (the core "value" metric)
    CASE WHEN c.cap_hit > 0
         THEN ROUND(s.points * 1.0 / (c.cap_hit / 1000000.0), 2)
         ELSE NULL
    END AS points_per_million
FROM skater_stats s
JOIN players p USING (player_id)
LEFT JOIN contracts c ON s.player_id = c.player_id AND s.season = c.season;

-- Full value score breakdown per player-season
CREATE VIEW IF NOT EXISTS v_value_rankings AS
SELECT
    v.season,
    v.cvs_rank                          AS "Rank",
    p.player_name                       AS "Player",
    p.position                          AS "Pos",
    s.team                              AS "Team",
    s.gp                                AS "GP",
    s.goals                             AS "G",
    s.assists                           AS "A",
    s.points                            AS "PTS",
    s.gw_goals                          AS "GWG",
    ROUND(v.pps, 3)                     AS "PPS",
    ROUND(v.era_factor, 3)              AS "ERA",
    ROUND(v.round_depth_bonus, 3)       AS "RDB",
    ROUND(v.draft_scarcity, 2)          AS "DSS",
    ROUND(v.cvs, 3)                     AS "CVS",
    CASE WHEN p.is_undrafted = 1 THEN 'Undrafted'
         ELSE 'Rd ' || p.draft_round || ' #' || p.overall_pick
    END                                 AS "Draft Status",
    v.points_per_million                AS "PTS/$M"
FROM playoff_value_scores v
JOIN players p USING (player_id)
JOIN skater_stats s ON v.player_id = s.player_id AND v.season = s.season
ORDER BY v.season DESC, v.cvs DESC;

-- Career value leaders (average CVS across seasons, min 3 seasons)
CREATE VIEW IF NOT EXISTS v_career_value AS
SELECT
    p.player_name,
    p.position,
    CASE WHEN p.is_undrafted = 1 THEN 'Undrafted'
         ELSE 'Rd ' || p.draft_round || ' #' || p.overall_pick
    END                             AS draft_status,
    COUNT(v.season)                 AS seasons,
    SUM(s.gp)                       AS career_gp,
    SUM(s.points)                   AS career_pts,
    ROUND(AVG(v.cvs), 3)            AS avg_cvs,
    ROUND(MAX(v.cvs), 3)            AS peak_cvs,
    ROUND(SUM(v.cvs), 3)            AS total_cvs
FROM playoff_value_scores v
JOIN players p USING (player_id)
JOIN skater_stats s ON v.player_id = s.player_id AND v.season = s.season
GROUP BY v.player_id
HAVING COUNT(v.season) >= 1
ORDER BY total_cvs DESC;

-- Team year-by-year playoff performance
CREATE VIEW IF NOT EXISTS v_team_history AS
SELECT
    pt.season,
    t.team_name,
    pt.team_abbrev,
    pt.wins,
    pt.losses,
    pt.gp,
    pt.goals_for,
    pt.goals_against,
    pt.goal_diff,
    CASE pt.round_reached
        WHEN 1 THEN 'First Round'
        WHEN 2 THEN 'Second Round'
        WHEN 3 THEN 'Conference Final'
        WHEN 4 THEN 'Stanley Cup Final'
        ELSE 'Unknown'
    END AS round_reached_label,
    pt.champion
FROM playoff_teams pt
JOIN teams t USING (team_abbrev)
ORDER BY pt.season DESC, pt.wins DESC;
