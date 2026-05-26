"""
dashboard/app.py

Interactive Streamlit dashboard for the NHL Playoff Database.

Run with:
  streamlit run dashboard/app.py

Four pages:
  1. CVS Leaderboard  — filter and rank every player-season by Composite Value Score
  2. Player Spotlight — career arc + component breakdown for any skater
  3. Draft vs. Value  — scatter: does draft pick predict playoff performance?
  4. Era Analysis     — how scoring rates (and ERA factors) shifted 2000-2026

KEY STREAMLIT CONCEPTS used here:
  st.cache_data     → run a function once, reuse the result until data changes
  st.sidebar        → left panel for navigation and filters
  st.columns        → lay out widgets / metric cards side by side
  st.plotly_chart   → render an interactive Plotly figure
  st.dataframe      → scrollable, sortable table
  st.selectbox      → dropdown
  st.slider         → range or single-value slider
"""

import sys
from pathlib import Path

# Ensure the project root is on the import path so we can do:
#   import config
#   from database.db import query_df
# Without this, Python would only look inside the dashboard/ folder.
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import streamlit as st
import plotly.express as px
import plotly.graph_objects as go

import config
from database.db import query_df


# ══════════════════════════════════════════════════════════════════════════════
# APP-LEVEL CONFIGURATION
# ══════════════════════════════════════════════════════════════════════════════

st.set_page_config(
    page_title="NHL Playoff Analytics",
    page_icon="🏒",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Minimal CSS overrides — keep it simple, match the navy theme from the XLSX
st.markdown("""
<style>
    /* Tighten the default Streamlit padding */
    .block-container { padding-top: 1.5rem; }
    /* Metric labels slightly smaller */
    [data-testid="stMetricLabel"] { font-size: 0.8rem; }
</style>
""", unsafe_allow_html=True)

# Color palette (mirrors the XLSX constants)
NAVY   = "#1A3A5C"
BLUE   = "#2E6DA4"
LBLUE  = "#5B9BD5"
GOLD   = "#F4D03F"
BG     = "rgba(0,0,0,0)"   # transparent — adapts to Streamlit light or dark mode

# Custom continuous color scale: avoids the near-white low end of built-in "Blues".
# Goes from a clearly visible steel blue → dark navy, so even DSS=1.0 (top picks)
# renders as a solid bar rather than disappearing against a white background.
DSS_COLORSCALE = [[0.0, "#7FB3D3"], [0.5, "#2E6DA4"], [1.0, "#0D2845"]]


# ══════════════════════════════════════════════════════════════════════════════
# CACHED DATA LOADERS
# ══════════════════════════════════════════════════════════════════════════════
#
# WHY @st.cache_data?
#   Every time a user moves a slider or changes a dropdown, Streamlit re-runs
#   the entire script from top to bottom.  Without caching, that means a fresh
#   SQLite query on every interaction — slow and unnecessary.
#
#   @st.cache_data saves the return value of a function keyed by its arguments.
#   Call load_value_rankings() ten times → only one DB query.  The cached result
#   is reused until you restart the app or call st.cache_data.clear().
#

@st.cache_data
def load_value_rankings() -> pd.DataFrame:
    """Full CVS table — one row per player-season, all components included."""
    return query_df("""
        SELECT
            v.season,
            v.cvs_rank                          AS rank_in_season,
            p.player_name,
            p.position,
            s.team,
            s.gp,
            s.goals,
            s.assists,
            s.points,
            s.gw_goals,
            ROUND(v.pps, 3)                     AS pps,
            ROUND(v.era_factor, 3)              AS era,
            ROUND(v.round_depth_bonus, 3)       AS rdb,
            ROUND(v.draft_scarcity, 2)          AS dss,
            ROUND(v.cvs, 3)                     AS cvs,
            p.is_undrafted,
            p.draft_round,
            p.overall_pick,
            CASE WHEN p.is_undrafted = 1 THEN 'Undrafted'
                 ELSE 'Rd ' || p.draft_round || ' #' || p.overall_pick
            END                                 AS draft_label
        FROM playoff_value_scores v
        JOIN players p USING (player_id)
        JOIN skater_stats s
            ON v.player_id = s.player_id AND v.season = s.season
        ORDER BY v.cvs DESC
    """)


@st.cache_data
def load_player_names() -> list:
    """All player names that have a CVS score (i.e. appeared in scorer output)."""
    df = query_df("""
        SELECT DISTINCT p.player_name
        FROM playoff_value_scores v
        JOIN players p USING (player_id)
        ORDER BY p.player_name
    """)
    return df["player_name"].tolist()


@st.cache_data
def load_player_career(player_name: str) -> pd.DataFrame:
    """
    One row per season for the given player.
    Cached separately for each player name — looking up McDavid doesn't
    invalidate the cached Pavelski result.
    """
    return query_df("""
        SELECT
            v.season,
            s.team,
            s.gp,
            s.goals,
            s.assists,
            s.points,
            s.gw_goals,
            ROUND(v.pps, 3)               AS pps,
            ROUND(v.era_factor, 3)        AS era,
            ROUND(v.round_depth_bonus, 3) AS rdb,
            ROUND(v.draft_scarcity, 2)    AS dss,
            ROUND(v.cvs, 3)               AS cvs,
            v.cvs_rank
        FROM playoff_value_scores v
        JOIN players p USING (player_id)
        JOIN skater_stats s
            ON v.player_id = s.player_id AND v.season = s.season
        WHERE p.player_name = ?
        ORDER BY v.season
    """, (player_name,))


@st.cache_data
def load_era_data() -> pd.DataFrame:
    """One era factor per season, averaged across all players that year."""
    return query_df("""
        SELECT season, ROUND(AVG(era_factor), 4) AS era_factor
        FROM playoff_value_scores
        GROUP BY season
        ORDER BY season
    """)


@st.cache_data
def load_gpg_data() -> pd.DataFrame:
    """Goals per game per season — computed directly from the game log."""
    return query_df("""
        SELECT
            season,
            ROUND(SUM(home_score + away_score) * 1.0 / COUNT(*), 3) AS gpg
        FROM playoff_games
        WHERE home_score IS NOT NULL AND away_score IS NOT NULL
        GROUP BY season
        ORDER BY season
    """)


# ══════════════════════════════════════════════════════════════════════════════
# SIDEBAR — navigation + per-page filters
# ══════════════════════════════════════════════════════════════════════════════

st.sidebar.title("🏒 NHL Playoff Analytics")
st.sidebar.markdown(f"Data: **{config.START_YEAR}–{config.END_YEAR}**")
st.sidebar.markdown("---")

page = st.sidebar.radio(
    "Page",
    ["CVS Leaderboard", "Player Spotlight", "Draft vs. Value", "Era Analysis"],
    index=0,
)

st.sidebar.markdown("---")
st.sidebar.caption(
    "CVS = **PPS** × **ERA** × **RDB** × **DSS**\n\n"
    "PPS = weighted pts/game | ERA = era factor | "
    "RDB = round depth bonus | DSS = draft scarcity"
)


# ══════════════════════════════════════════════════════════════════════════════
# PAGE 1 — CVS LEADERBOARD
# ══════════════════════════════════════════════════════════════════════════════

if page == "CVS Leaderboard":

    st.title("Composite Value Score — Leaderboard")
    st.caption(
        "Each row = one player-season.  "
        "CVS rewards players who produced at a high per-game rate, "
        "in a low-scoring era, on a team that went deep, "
        "from an overlooked draft position."
    )

    df = load_value_rankings()

    # ── Filters ──────────────────────────────────────────────────────────────
    st.sidebar.markdown("### Filters")

    years = sorted(df["season"].unique())
    year_range = st.sidebar.slider(
        "Season range",
        min_value=int(min(years)), max_value=int(max(years)),
        value=(int(min(years)), int(max(years))),
    )

    pos_opts = ["All"] + sorted(df["position"].dropna().unique().tolist())
    pos_filter = st.sidebar.selectbox("Position", pos_opts)

    draft_opts = ["All", "Undrafted", "Round 1", "Round 2", "Round 3+"]
    draft_filter = st.sidebar.selectbox("Draft status", draft_opts)

    min_gp = st.sidebar.slider("Min games played", 4, 26, 4)
    top_n  = st.sidebar.slider("Show top N", 10, 100, 25)

    # ── Apply filters ─────────────────────────────────────────────────────────
    mask = (
        df["season"].between(year_range[0], year_range[1])
        & (df["gp"] >= min_gp)
    )
    if pos_filter != "All":
        mask &= df["position"] == pos_filter
    if draft_filter == "Undrafted":
        mask &= df["is_undrafted"] == 1
    elif draft_filter == "Round 1":
        mask &= df["draft_round"] == 1
    elif draft_filter == "Round 2":
        mask &= df["draft_round"] == 2
    elif draft_filter == "Round 3+":
        mask &= df["draft_round"] >= 3

    filtered = df[mask].head(top_n)

    # ── Summary metrics ───────────────────────────────────────────────────────
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Player-seasons",   f"{len(filtered):,}")
    c2.metric("Top CVS",          f"{filtered['cvs'].max():.3f}"  if not filtered.empty else "—")
    c3.metric("Average CVS",      f"{filtered['cvs'].mean():.3f}" if not filtered.empty else "—")
    c4.metric("Seasons covered",  f"{year_range[0]}–{year_range[1]}")

    st.markdown("---")

    if filtered.empty:
        st.warning("No player-seasons match the selected filters.")
        st.stop()

    # ── Horizontal bar chart ─────────────────────────────────────────────────
    #
    # WHY horizontal bars?
    #   Player names are long — horizontal orientation keeps them readable
    #   without rotating text.  The DSS color gradient immediately shows
    #   whether high-CVS players were late-round picks or lottery picks.
    #
    fig = px.bar(
        filtered,
        x="cvs",
        y="player_name",
        orientation="h",
        color="dss",
        color_continuous_scale=DSS_COLORSCALE,
        hover_name="player_name",
        hover_data={
            "season": True, "team": True, "gp": True, "points": True,
            "pps": True, "era": True, "rdb": True, "dss": True,
            "draft_label": True, "player_name": False,
        },
        labels={
            "cvs": "CVS", "player_name": "Player",
            "dss": "Draft Scarcity (DSS)",
        },
        title=f"Top {len(filtered)} CVS — {year_range[0]}–{year_range[1]}",
        height=max(420, len(filtered) * 24),
    )
    fig.update_layout(
        yaxis={"categoryorder": "total ascending"},
        plot_bgcolor=BG, paper_bgcolor=BG,
        coloraxis_colorbar_title="DSS",
    )
    st.plotly_chart(fig, use_container_width=True)

    # ── Data table ───────────────────────────────────────────────────────────
    st.subheader("Full data table")
    display = (
        filtered[["season", "player_name", "position", "team",
                  "gp", "points", "gw_goals",
                  "pps", "era", "rdb", "dss", "cvs", "draft_label"]]
        .rename(columns={
            "season": "Season", "player_name": "Player",
            "position": "Pos", "team": "Team", "gp": "GP",
            "points": "PTS", "gw_goals": "GWG",
            "pps": "PPS", "era": "ERA", "rdb": "RDB",
            "dss": "DSS", "cvs": "CVS", "draft_label": "Draft",
        })
        .reset_index(drop=True)
    )
    st.dataframe(display, use_container_width=True, height=420)


# ══════════════════════════════════════════════════════════════════════════════
# PAGE 2 — PLAYER SPOTLIGHT
# ══════════════════════════════════════════════════════════════════════════════

elif page == "Player Spotlight":

    st.title("Player Spotlight")
    st.caption(
        "Select any skater to see their complete playoff value history — "
        "career CVS arc, how each component contributed each season, and raw stats."
    )

    names = load_player_names()
    default_idx = names.index("Sidney Crosby") if "Sidney Crosby" in names else 0
    selected = st.selectbox("Search player", names, index=default_idx)

    career = load_player_career(selected)

    if career.empty:
        st.warning("No value score data found for this player. "
                   "They may not meet the minimum games threshold.")
        st.stop()

    # ── Header metrics ────────────────────────────────────────────────────────
    peak_row  = career.loc[career["cvs"].idxmax()]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Playoff seasons", len(career))
    c2.metric("Career GP",       int(career["gp"].sum()))
    c3.metric("Career PTS",      int(career["points"].sum()))
    c4.metric("Peak CVS",        f"{peak_row['cvs']:.3f}  ({int(peak_row['season'])})")

    st.markdown("---")

    # ── Career CVS arc ────────────────────────────────────────────────────────
    #
    # A line chart over time shows whether a player's value was consistent,
    # peaked early, or improved with playoff experience.
    # McDavid: consistently high but no DSS boost.
    # Pavelski: long tail of moderate CVS adding up to the all-time total lead.
    #
    fig_arc = px.line(
        career, x="season", y="cvs",
        markers=True,
        hover_data={"team": True, "gp": True, "points": True,
                    "pps": True, "era": True, "rdb": True, "dss": True},
        labels={"season": "Season", "cvs": "CVS"},
        title=f"{selected} — Career Playoff CVS",
    )
    fig_arc.update_traces(line_color=NAVY, marker_size=9, marker_color=GOLD)
    fig_arc.add_annotation(
        x=int(peak_row["season"]),
        y=float(peak_row["cvs"]),
        text=f"Peak: {peak_row['cvs']:.3f}",
        showarrow=True, arrowhead=2,
        bgcolor=NAVY, font_color="white", borderpad=5,
    )
    # Force x-axis to show only the seasons that actually exist — no 2024.5 etc.
    fig_arc.update_layout(
        plot_bgcolor=BG, paper_bgcolor=BG,
        xaxis=dict(
            tickmode="array",
            tickvals=sorted(career["season"].tolist()),
            ticktext=[str(s) for s in sorted(career["season"].tolist())],
        ),
    )
    st.plotly_chart(fig_arc, use_container_width=True)

    # ── Component breakdown ───────────────────────────────────────────────────
    #
    # Grouped bars let you compare the four multipliers side by side for each
    # season.  PPS fluctuates with performance; DSS is flat (draft pick never
    # changes); ERA and RDB shift with the league and team's depth run.
    #
    st.subheader("CVS component breakdown by season")
    st.caption(
        "PPS = weighted pts/game · ERA = era multiplier · "
        "RDB = round depth bonus · DSS = draft scarcity.  "
        "CVS is their *product* — all four multiply together."
    )

    comp_df = career.melt(
        id_vars=["season"],
        value_vars=["pps", "era", "rdb", "dss"],
        var_name="Component", value_name="Value",
    )
    comp_df["Component"] = comp_df["Component"].map({
        "pps": "PPS (performance/game)",
        "era": "ERA (era factor)",
        "rdb": "RDB (round depth)",
        "dss": "DSS (draft scarcity)",
    })

    fig_comp = px.bar(
        comp_df, x="season", y="Value",
        color="Component",
        barmode="group",
        labels={"season": "Season", "Value": "Component value"},
        title=f"{selected} — CVS Components per Season",
        color_discrete_sequence=[NAVY, BLUE, LBLUE, GOLD],
    )
    fig_comp.update_layout(
        plot_bgcolor=BG, paper_bgcolor=BG,
        legend_title_text="Component",
        xaxis=dict(
            tickmode="array",
            tickvals=sorted(career["season"].tolist()),
            ticktext=[str(s) for s in sorted(career["season"].tolist())],
        ),
    )
    st.plotly_chart(fig_comp, use_container_width=True)

    # ── Raw season table ──────────────────────────────────────────────────────
    st.subheader("Season-by-season detail")
    st.dataframe(
        career.rename(columns={
            "season": "Season", "team": "Team", "gp": "GP",
            "goals": "G", "assists": "A", "points": "PTS",
            "gw_goals": "GWG", "pps": "PPS", "era": "ERA",
            "rdb": "RDB", "dss": "DSS", "cvs": "CVS",
            "cvs_rank": "Rank (season)",
        }).reset_index(drop=True),
        use_container_width=True,
    )


# ══════════════════════════════════════════════════════════════════════════════
# PAGE 3 — DRAFT VS. VALUE
# ══════════════════════════════════════════════════════════════════════════════

elif page == "Draft vs. Value":

    st.title("Draft Position vs. Playoff Value")
    st.caption(
        "Does where you were drafted predict playoff performance?  "
        "Each dot = one player-season.  Dot size = games played.  "
        "Undrafted players are plotted at the far right."
    )

    df = load_value_rankings()

    # ── Filters ───────────────────────────────────────────────────────────────
    st.sidebar.markdown("### Filters")
    years = sorted(df["season"].unique())
    year_range = st.sidebar.slider(
        "Season range",
        int(min(years)), int(max(years)),
        (int(min(years)), int(max(years))),
    )
    min_gp  = st.sidebar.slider("Min games played", 4, 26, 6)
    min_cvs = st.sidebar.slider("Min CVS", 0.0, 3.0, 0.3, step=0.1)

    mask = (
        df["season"].between(year_range[0], year_range[1])
        & (df["gp"] >= min_gp)
        & (df["cvs"] >= min_cvs)
    )
    plot_df = df[mask].copy()

    # Place undrafted players at pick 300 so they appear as a distinct cluster
    # to the right of all drafted players (max real pick is ~224).
    plot_df["pick_display"] = plot_df.apply(
        lambda r: 300 if (r["is_undrafted"] == 1 or pd.isna(r["overall_pick"]))
                  else int(r["overall_pick"]),
        axis=1,
    )

    if plot_df.empty:
        st.warning("No data matches the current filters.")
        st.stop()

    # ── Scatter plot ──────────────────────────────────────────────────────────
    #
    # WHY scatter here and not bar?
    #   We want to show the *distribution* — are high-CVS players clustered at
    #   specific pick ranges, or is talent randomly spread?  Bars would show
    #   averages and hide individual outliers (like Zedník at pick #249).
    #
    fig = px.scatter(
        plot_df,
        x="pick_display",
        y="cvs",
        size="gp",
        color="position",
        hover_name="player_name",
        hover_data={
            "season": True, "team": True, "points": True,
            "draft_label": True, "pick_display": False,
            "gp": True, "cvs": True,
        },
        labels={
            "pick_display": "Overall Draft Pick  (300 = Undrafted)",
            "cvs": "CVS", "position": "Position", "gp": "GP",
        },
        color_discrete_map={"C": NAVY, "LW": BLUE, "RW": LBLUE, "D": GOLD},
        size_max=20,
        title="Draft Pick vs. CVS — Every Qualifying Player-Season",
        height=560,
    )

    # Reference lines at round boundaries
    for x_val, label in [(31, "Rd 1 end"), (62, "Rd 2 end"), (93, "Rd 3 end"), (275, "Undrafted →")]:
        fig.add_vline(
            x=x_val, line_dash="dot",
            line_color="gray" if x_val < 275 else "#C00000",
            annotation_text=label,
            annotation_position="top",
            annotation_font_size=10,
        )

    fig.update_layout(plot_bgcolor=BG, paper_bgcolor=BG)
    st.plotly_chart(fig, use_container_width=True)

    # ── Average CVS by draft tier ─────────────────────────────────────────────
    st.subheader("Average CVS by draft tier")
    st.caption(
        "The DSS component is designed to boost later picks — "
        "this chart shows whether that's enough to actually shift the rankings."
    )

    bins   = [0,  5, 15, 31,  62,  93, 124, 155, 250, 350]
    labels = ["#1-5", "#6-15", "#16-31",
              "Rd 2", "Rd 3", "Rd 4", "Rd 5", "Rd 6-7", "Undrafted"]
    plot_df["draft_tier"] = pd.cut(
        plot_df["pick_display"], bins=bins, labels=labels, right=True
    )

    tier_stats = (
        plot_df.groupby("draft_tier", observed=True)["cvs"]
        .agg(n="count", avg="mean", peak="max")
        .round(3)
        .rename(columns={"n": "Player-seasons", "avg": "Avg CVS", "peak": "Peak CVS"})
        .reset_index()
        .rename(columns={"draft_tier": "Draft Tier"})
    )

    fig_tier = px.bar(
        tier_stats,
        x="Draft Tier", y="Avg CVS",
        text="Player-seasons",
        color="Avg CVS",
        color_continuous_scale=DSS_COLORSCALE,
        title="Average CVS by Draft Tier",
    )
    fig_tier.update_traces(textposition="outside")
    fig_tier.update_layout(
        plot_bgcolor=BG, paper_bgcolor=BG,
        showlegend=False, coloraxis_showscale=False,
    )
    st.plotly_chart(fig_tier, use_container_width=True)
    st.dataframe(tier_stats, use_container_width=True)


# ══════════════════════════════════════════════════════════════════════════════
# PAGE 4 — ERA ANALYSIS
# ══════════════════════════════════════════════════════════════════════════════

elif page == "Era Analysis":

    st.title("Era Analysis — Playoff Scoring 2000–2026")
    st.caption(
        "ERA factor = 2015 goals/game ÷ that season's goals/game.  "
        "ERA > 1.0 means a low-scoring year — a goal or assist was rarer, "
        "so the scorer gives those players a bonus."
    )

    gpg_df = load_gpg_data()
    era_df = load_era_data()

    if gpg_df.empty:
        st.error("No game data found. Run build_database.py first.")
        st.stop()

    # ── Goals per game line chart ─────────────────────────────────────────────
    ref_gpg = (
        float(gpg_df.loc[gpg_df["season"] == 2015, "gpg"].iloc[0])
        if 2015 in gpg_df["season"].values
        else float(gpg_df["gpg"].mean())
    )

    fig_gpg = px.line(
        gpg_df, x="season", y="gpg",
        markers=True,
        labels={"season": "Season", "gpg": "Goals per Game"},
        title="NHL Playoff Goals per Game — 2000 to 2026",
    )
    fig_gpg.update_traces(line_color=NAVY, marker_size=8, marker_color=GOLD)

    # 2015 reference baseline
    fig_gpg.add_hline(
        y=ref_gpg, line_dash="dash", line_color=GOLD,
        annotation_text=f"2015 reference  ({ref_gpg:.3f} GPG)",
        annotation_position="bottom right",
        annotation_font_color=GOLD,
    )

    # Annotate the extremes (highest and lowest scoring seasons)
    if not gpg_df.empty:
        hi = gpg_df.loc[gpg_df["gpg"].idxmax()]
        lo = gpg_df.loc[gpg_df["gpg"].idxmin()]
        for row, pos in [(hi, "top left"), (lo, "bottom left")]:
            fig_gpg.add_annotation(
                x=int(row["season"]), y=float(row["gpg"]),
                text=f"{int(row['season'])}: {row['gpg']:.2f}",
                showarrow=True, arrowhead=2,
                bgcolor=NAVY, font_color="white", borderpad=4,
                ay=-35 if row["season"] == hi["season"] else 35,
            )

    fig_gpg.update_layout(
        plot_bgcolor=BG, paper_bgcolor=BG,
        xaxis=dict(tickmode="linear", dtick=1, tickformat="d"),
    )
    st.plotly_chart(fig_gpg, use_container_width=True)

    # ── ERA factor bar chart ──────────────────────────────────────────────────
    if not era_df.empty:
        era_df["effect"] = era_df["era_factor"].apply(
            lambda x: "Boosts players (low-scoring era, ERA > 1.0)"
                      if x > 1.0
                      else "Discounts players (high-scoring era, ERA < 1.0)"
        )

        fig_era = px.bar(
            era_df, x="season", y="era_factor",
            color="effect",
            color_discrete_map={
                "Boosts players (low-scoring era, ERA > 1.0)":   NAVY,
                "Discounts players (high-scoring era, ERA < 1.0)": LBLUE,
            },
            labels={"season": "Season", "era_factor": "ERA Factor"},
            title="ERA Factor by Season  (2015 = 1.000 baseline)",
        )
        fig_era.add_hline(
            y=1.0, line_dash="dash", line_color=GOLD,
            annotation_text="2015 baseline = 1.000",
            annotation_font_color=GOLD,
        )
        fig_era.update_layout(
            plot_bgcolor=BG, paper_bgcolor=BG,
            legend_title_text="Effect on CVS",
            xaxis=dict(tickmode="linear", dtick=1, tickformat="d"),
        )
        st.plotly_chart(fig_era, use_container_width=True)

    # ── Combined table ────────────────────────────────────────────────────────
    st.subheader("Season data table")
    merged = (
        gpg_df.merge(era_df[["season", "era_factor"]], on="season", how="left")
        .sort_values("season", ascending=False)
        .rename(columns={"season": "Season", "gpg": "Goals/Game", "era_factor": "ERA Factor"})
    )
    st.dataframe(merged, use_container_width=True, height=420)
