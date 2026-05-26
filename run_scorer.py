"""
Run the playoff value scorer and show results.

Usage:
  python run_scorer.py              # score everything, show top results
  python run_scorer.py --year 2024  # show one year's rankings
  python run_scorer.py --player "Connor McDavid"  # show one player's history
"""

import argparse, logging, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%H:%M:%S")

import pandas as pd
import config
from database.db import init_db, query_df
from scorer.value_scorer import compute_all_scores, save_scores

parser = argparse.ArgumentParser()
parser.add_argument("--year",   type=int, help="Show rankings for a single year")
parser.add_argument("--player", type=str, help="Show one player's scoring history")
args = parser.parse_args()

# ── Always recompute and save scores ──────────────────────────────────────
print("Computing value scores...")
init_db()   # ensures playoff_value_scores table exists

scores = compute_all_scores()
if scores.empty:
    print("No data found. Run build_database.py first.")
    sys.exit(1)

save_scores(scores)
print(f"Scored {len(scores):,} player-seasons\n")

# ── Display results ────────────────────────────────────────────────────────

def show_df(df, title):
    print(f"\n{'='*65}")
    print(f"  {title}")
    print('='*65)
    print(df.to_string(index=False))

DISPLAY_COLS = ["season", "Rank", "Player", "Pos", "Team", "GP",
                "PTS", "GWG", "PPS", "ERA", "RDB", "DSS", "CVS", "Draft Status"]

if args.year:
    df = query_df("SELECT * FROM v_value_rankings WHERE season = ? ORDER BY CVS DESC LIMIT 30",
                  (args.year,))
    show_df(df[[c for c in DISPLAY_COLS if c in df.columns]],
            f"CVS Rankings — {args.year} Playoffs (Top 30)")

elif args.player:
    df = query_df("""
        SELECT v.season, s.team, s.gp, s.points, s.gw_goals,
               ROUND(v.pps,3) AS pps, ROUND(v.era_factor,3) AS era,
               ROUND(v.round_depth_bonus,3) AS rdb,
               ROUND(v.draft_scarcity,2) AS dss,
               ROUND(v.cvs,3) AS cvs, v.cvs_rank
        FROM playoff_value_scores v
        JOIN players p USING (player_id)
        JOIN skater_stats s ON v.player_id = s.player_id AND v.season = s.season
        WHERE p.player_name LIKE ?
        ORDER BY v.season
    """, (f"%{args.player}%",))
    show_df(df, f"Career Playoff Value — {args.player}")

else:
    # Default: show three interesting cuts
    df_top = query_df("""
        SELECT * FROM v_value_rankings
        ORDER BY CVS DESC LIMIT 15
    """)
    show_df(df_top[[c for c in DISPLAY_COLS if c in df_top.columns]],
            "All-Time Top 15 Single-Season CVS Performances (2000-2026)")

    df_undrafted = query_df("""
        SELECT * FROM v_value_rankings
        WHERE "Draft Status" = 'Undrafted'
        ORDER BY CVS DESC LIMIT 10
    """)
    show_df(df_undrafted[[c for c in DISPLAY_COLS if c in df_undrafted.columns]],
            "Top 10 Undrafted Playoff Performances by CVS")

    df_career = query_df("""
        SELECT player_name, position, draft_status, seasons,
               career_gp, career_pts, avg_cvs, peak_cvs, total_cvs
        FROM v_career_value
        ORDER BY total_cvs DESC LIMIT 15
    """)
    show_df(df_career, "All-Time Career Value Leaders (Total CVS, min 1 season)")

    # ── ERA factors so the user can see the normalisation ─────────────────
    from scorer.value_scorer import compute_era_factors
    era = compute_era_factors()
    print(f"\n{'='*65}")
    print("  Era factors by season (< 1.0 = high-scoring era, > 1.0 = low-scoring era)")
    print('='*65)
    for yr in sorted(era):
        bar_len = int((era[yr] - 0.8) * 60)
        bar = "#" * max(0, bar_len)
        print(f"  {yr}  {era[yr]:.4f}  {bar}")
