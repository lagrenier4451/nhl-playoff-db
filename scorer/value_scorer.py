"""
scorer/value_scorer.py

The NHL Playoff Value Scorer.

Produces a Composite Value Score (CVS) for every skater-season in the database.
Four components multiply together:

  CVS = PPS × ERA × RDB × DSS

  PPS  Playoff Performance Score — type-weighted points per game
  ERA  Era factor — normalises scoring across different eras
  RDB  Round Depth Bonus — rewards deeper runs (tougher competition)
  DSS  Draft Scarcity Score — rewards outperforming draft expectations

Each component is documented below with the reasoning behind its weights.
Contract efficiency (points per $M) is computed when cap data is available
and stored separately — it doesn't enter CVS so CVS stays comparable across
eras where cap data may be missing.

WHY multiply instead of add?
  Addition lets a high score in one dimension mask a zero in another.
  Multiplication means every dimension must contribute.  A player who
  scores 0 points per game gets CVS = 0 no matter how good the other factors.
  It also naturally creates the "superstar at a discount" effect we want:
  good performance × late-round pick = a dramatically higher number.
"""

import logging
import pandas as pd
import numpy as np
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from database.db import query_df, get_connection

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════
# COMPONENT 1 — PPS: Playoff Performance Score
# ══════════════════════════════════════════════════════════════════════════
#
# Weighted sum of goal types, normalised to a per-game rate.
#
# Weight reasoning:
#   EV goals    2.0  — the most valuable scoring event in hockey; requires
#                      beating the goalie at even strength
#   Assists     1.0  — full credit; playoff assists are genuine contributions
#   GW goals   +0.5  — bonus on top of the goal's base weight; winning goals
#                      directly change series outcomes
#   SH goals   +0.5  — bonus; scoring while a man down is exceptional
#   PP goals   -0.3  — slight discount; man-advantage makes it easier; we
#                      still reward it, just less than an EV goal
#
# Note: we store goals as a lump sum in our DB.  We back-estimate:
#   EV_goals = goals - pp_goals - sh_goals     (already stored separately)
#   EV weight applied to EV_goals, PP weight to pp_goals, SH weight to sh_goals
#
WEIGHTS = {
    "ev_goals":   2.0,
    "pp_goals":   1.7,   # 2.0 base - 0.3 discount
    "sh_goals":   2.5,   # 2.0 base + 0.5 bonus
    "gw_goals":   0.5,   # bonus on top of the goal already counted above
    "assists":    1.0,
}


def compute_pps(df: pd.DataFrame) -> pd.Series:
    """
    Compute Playoff Performance Score per row.

    df must contain: goals, pp_goals, sh_goals, gw_goals, assists, gp
    All NaN values treated as 0.
    """
    g = df.copy()
    for col in ["goals", "pp_goals", "sh_goals", "gw_goals", "assists", "gp",
                "ev_goals", "ev_assists", "pp_assists", "sh_assists"]:
        if col not in g.columns:
            g[col] = 0
        g[col] = pd.to_numeric(g[col], errors="coerce").fillna(0)

    # Use stored ev_goals if available, else derive it
    if (g["ev_goals"] == 0).all():
        g["ev_goals"] = (g["goals"] - g["pp_goals"] - g["sh_goals"]).clip(lower=0)

    weighted = (
        g["ev_goals"] * WEIGHTS["ev_goals"]
        + g["pp_goals"] * WEIGHTS["pp_goals"]
        + g["sh_goals"] * WEIGHTS["sh_goals"]
        + g["gw_goals"] * WEIGHTS["gw_goals"]
        + g["assists"]  * WEIGHTS["assists"]
    )

    # Per-game rate — avoid division by zero
    gp = g["gp"].clip(lower=1)
    return (weighted / gp).round(4)


# ══════════════════════════════════════════════════════════════════════════
# COMPONENT 2 — ERA: Era Normalisation Factor
# ══════════════════════════════════════════════════════════════════════════
#
# Playoff scoring rates have shifted significantly over 26 years.
# A player who scored 1.2 points/game in 2003 was more dominant than
# one who scored 1.2 in 2024 — the league is simply more offensive now.
#
# We compute goals-per-game for each season from our own game log,
# then set 2015 as the reference year (roughly middle of our range).
# ERA = league_avg_gpg_2015 / league_avg_gpg_year
#
# A player in a low-scoring year gets ERA > 1.0 (their numbers are rarer).
# A player in a high-scoring year gets ERA < 1.0 (their numbers are cheaper).

def compute_era_factors() -> dict[int, float]:
    """
    Compute ERA factor for every season from the game log.
    Returns { season: era_factor }
    """
    df = query_df("""
        SELECT season,
               SUM(home_score + away_score)        AS total_goals,
               COUNT(*)                            AS total_games
        FROM playoff_games
        WHERE home_score IS NOT NULL AND away_score IS NOT NULL
        GROUP BY season
        ORDER BY season
    """)

    if df.empty:
        logger.warning("No game data for ERA calculation — defaulting to 1.0")
        return {}

    df["gpg"] = df["total_goals"] / df["total_games"]

    # Reference year: use 2015 (or nearest available)
    ref_candidates = [2015, 2014, 2016, 2013, 2017]
    ref_gpg = None
    for yr in ref_candidates:
        row = df[df["season"] == yr]
        if not row.empty:
            ref_gpg = float(row["gpg"].iloc[0])
            logger.info(f"ERA reference year: {yr}  ({ref_gpg:.3f} goals/game)")
            break

    if ref_gpg is None:
        ref_gpg = float(df["gpg"].mean())
        logger.warning(f"No reference year found; using mean GPG = {ref_gpg:.3f}")

    era_factors = {}
    for _, row in df.iterrows():
        season = int(row["season"])
        gpg    = float(row["gpg"])
        if gpg > 0:
            era_factors[season] = round(ref_gpg / gpg, 4)
        else:
            era_factors[season] = 1.0

    return era_factors


# ══════════════════════════════════════════════════════════════════════════
# COMPONENT 3 — RDB: Round Depth Bonus
# ══════════════════════════════════════════════════════════════════════════
#
# A player on a team that reaches the Final played against better opponents
# for more rounds.  Their stats mean more because:
#   - Teams are filtered by quality as rounds progress
#   - Goaltending is better
#   - Defensive systems tighten up
#
# We look up the player's team's round_reached from playoff_teams.
# Because a player could have played on multiple teams in one year (trade),
# we use the team column from skater_stats and join to playoff_teams.

ROUND_BONUS = {
    1: 1.00,   # First round: base
    2: 1.08,   # Second round: +8%
    3: 1.18,   # Conference Final: +18%
    4: 1.30,   # Stanley Cup Final: +30%
}

def compute_rdb(round_reached: pd.Series) -> pd.Series:
    """Map round_reached values to bonus factors."""
    return round_reached.map(ROUND_BONUS).fillna(1.0)


# ══════════════════════════════════════════════════════════════════════════
# COMPONENT 4 — DSS: Draft Scarcity Score
# ══════════════════════════════════════════════════════════════════════════
#
# How surprising is it that this player is performing this well?
#
# The NHL draft is a prediction market.  A #1 overall pick is expected to
# be a superstar.  An undrafted player who dominates the playoffs defied
# every scout who passed on him — that's extraordinary.
#
# We express this as a multiplier based on draft position:
#
#   Undrafted        2.20  (no team wanted them at all)
#   Round 7          2.00
#   Round 6          1.85
#   Round 5          1.70
#   Round 4          1.55
#   Round 3          1.40
#   Round 2          1.25
#   Round 1 (#16-31) 1.10  (still a pro, but not the top pick)
#   Round 1 (#6-15)  1.05
#   Round 1 (#1-5)   1.00  (expected to be elite — no bonus)
#
# Note: overall_pick is used for Round 1 to distinguish lottery picks
# from late-1st-rounders.

def compute_dss(is_undrafted: pd.Series, draft_round: pd.Series,
                overall_pick: pd.Series) -> pd.Series:
    """
    Compute Draft Scarcity Score for each row.

    Parameters
    ----------
    is_undrafted  : 1 if never drafted, 0 otherwise
    draft_round   : round number (1-7+), NaN for undrafted
    overall_pick  : overall pick number, NaN for undrafted
    """
    scores = []
    for ud, rnd, pick in zip(is_undrafted, draft_round, overall_pick):
        ud   = int(ud)   if not pd.isna(ud)   else 0
        rnd  = int(rnd)  if not pd.isna(rnd)  else 0
        pick = int(pick) if not pd.isna(pick) else 0

        if ud == 1:
            scores.append(2.20)
        elif rnd == 0:
            scores.append(2.20)  # no draft info = treat as undrafted
        elif rnd >= 7:
            scores.append(2.00)
        elif rnd == 6:
            scores.append(1.85)
        elif rnd == 5:
            scores.append(1.70)
        elif rnd == 4:
            scores.append(1.55)
        elif rnd == 3:
            scores.append(1.40)
        elif rnd == 2:
            scores.append(1.25)
        elif rnd == 1:
            # Use overall pick to distinguish within round 1
            if pick <= 5:
                scores.append(1.00)
            elif pick <= 15:
                scores.append(1.05)
            else:
                scores.append(1.10)
        else:
            scores.append(1.00)

    return pd.Series(scores, index=is_undrafted.index)


# ══════════════════════════════════════════════════════════════════════════
# CONTRACT EFFICIENCY (bonus metric, not part of CVS)
# ══════════════════════════════════════════════════════════════════════════
#
# CVS is intentionally kept contract-free so it's comparable across all
# 26 seasons (we don't have reliable historical cap data for every year yet).
#
# When contract data IS available (after PuckPedia scraping), we compute:
#   cap_efficiency = points / (cap_hit_millions)   → "points per million"
#   contract_cvs   = CVS / (cap_hit_millions)      → full value-per-dollar
#
# These are stored in the DB alongside CVS but not used to compute it.

def compute_contract_efficiency(points: pd.Series, cap_hit: pd.Series) -> pd.Series:
    """
    Points per $1M cap hit.  Returns NaN where cap data is missing.
    """
    cap_m = pd.to_numeric(cap_hit, errors="coerce") / 1_000_000
    pts   = pd.to_numeric(points, errors="coerce")
    with np.errstate(divide="ignore", invalid="ignore"):
        result = pts / cap_m
    return result.round(3)


# ══════════════════════════════════════════════════════════════════════════
# MAIN SCORING ENGINE
# ══════════════════════════════════════════════════════════════════════════

def compute_all_scores() -> pd.DataFrame:
    """
    Run the full scorer across every skater-season in the database.

    Returns a DataFrame with one row per player-season, including:
      season, player_id, player_name, team, gp, points,
      pps, era_factor, round_depth_bonus, draft_scarcity,
      cvs, cap_hit, points_per_million
    """
    logger.info("Loading skater data for scoring...")

    df = query_df("""
        SELECT
            s.season,
            s.player_id,
            p.player_name,
            p.position,
            s.team,
            s.gp,
            s.goals,
            s.assists,
            s.points,
            s.pp_goals,
            s.sh_goals,
            s.ev_goals,
            s.gw_goals,
            s.pp_assists,
            s.sh_assists,
            s.ev_assists,
            s.plus_minus,
            s.blocks,
            s.hits,
            p.is_undrafted,
            p.draft_round,
            p.overall_pick,
            pt.round_reached,
            c.cap_hit
        FROM skater_stats s
        JOIN players p USING (player_id)
        LEFT JOIN playoff_teams pt
            ON s.team = pt.team_abbrev AND s.season = pt.season
        LEFT JOIN contracts c
            ON s.player_id = c.player_id AND s.season = c.season
        WHERE s.gp >= ?
    """, (config.MIN_PLAYOFF_GAMES,))

    if df.empty:
        logger.error("No skater data found. Has build_database.py been run?")
        return pd.DataFrame()

    logger.info(f"Scoring {len(df):,} player-seasons...")

    # ── Component 1: PPS ──────────────────────────────────────────────────
    df["pps"] = compute_pps(df)

    # ── Component 2: ERA ──────────────────────────────────────────────────
    era_factors = compute_era_factors()
    df["era_factor"] = df["season"].map(era_factors).fillna(1.0)
    logger.info(f"ERA factors computed for {len(era_factors)} seasons")

    # ── Component 3: RDB ──────────────────────────────────────────────────
    df["round_depth_bonus"] = compute_rdb(pd.to_numeric(df["round_reached"], errors="coerce"))

    # ── Component 4: DSS ──────────────────────────────────────────────────
    df["draft_scarcity"] = compute_dss(
        pd.to_numeric(df["is_undrafted"], errors="coerce").fillna(0),
        pd.to_numeric(df["draft_round"],  errors="coerce"),
        pd.to_numeric(df["overall_pick"], errors="coerce"),
    )

    # ── CVS: multiply all components ──────────────────────────────────────
    df["cvs"] = (df["pps"] * df["era_factor"] * df["round_depth_bonus"] * df["draft_scarcity"]).round(4)

    # ── Contract efficiency (bonus) ────────────────────────────────────────
    df["points_per_million"] = compute_contract_efficiency(
        df["points"], df["cap_hit"]
    )

    # ── Sort and label ─────────────────────────────────────────────────────
    df = df.sort_values("cvs", ascending=False).reset_index(drop=True)
    df["cvs_rank"] = df.groupby("season")["cvs"].rank(ascending=False, method="min").astype(int)

    logger.info(f"Scoring complete. Top CVS: {df['cvs'].max():.3f} "
                f"({df.loc[df['cvs'].idxmax(), 'player_name']}  {df.loc[df['cvs'].idxmax(), 'season']})")

    return df


def save_scores(df: pd.DataFrame):
    """
    Write computed scores to the playoff_value_scores table.

    Schema was defined in schema.sql.  Uses INSERT OR REPLACE so re-running
    is safe.
    """
    if df.empty:
        return

    conn = get_connection()
    inserted = 0
    with conn:
        for _, row in df.iterrows():
            conn.execute("""
                INSERT OR REPLACE INTO playoff_value_scores
                    (season, player_id, pps, era_factor, round_depth_bonus,
                     draft_scarcity, cvs, points_per_million, cvs_rank)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                int(row["season"]),
                str(row["player_id"]),
                float(row["pps"])              if not pd.isna(row["pps"])              else None,
                float(row["era_factor"])       if not pd.isna(row["era_factor"])       else None,
                float(row["round_depth_bonus"])if not pd.isna(row["round_depth_bonus"])else None,
                float(row["draft_scarcity"])   if not pd.isna(row["draft_scarcity"])   else None,
                float(row["cvs"])              if not pd.isna(row["cvs"])              else None,
                float(row["points_per_million"])if not pd.isna(row["points_per_million"])else None,
                int(row["cvs_rank"])           if not pd.isna(row["cvs_rank"])         else None,
            ))
            inserted += 1
    conn.close()
    logger.info(f"Saved {inserted:,} scores to playoff_value_scores")
