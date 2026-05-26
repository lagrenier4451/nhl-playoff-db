"""
exports/build_xlsx.py

Builds the two XLSX workbooks from the SQLite database.

Workbook 1 — players.xlsx
  Sheet 1: Skaters     (all skaters, 4+ playoff games, 2000-2026, with draft info)
  Sheet 2: Goalies     (all goalies, 4+ playoff games, with draft info)
  Sheet 3: Career      (lifetime playoff totals per player, ranked by points)

Workbook 2 — teams.xlsx
  Sheet 1: Team Records   (each team's record per playoff year)
  Sheet 2: Series Results (each series — round, teams, winner, length)
  Sheet 3: Game Log       (every playoff game — date, teams, score, OT)

Concepts covered:
  - openpyxl Workbook / Worksheet / Cell model
  - Applying styles: Font, PatternFill, Alignment, Border
  - Freeze panes (keeps header visible when scrolling)
  - Column width auto-sizing
  - Conditional formatting (color scale based on values)
  - Number formats (%, $, decimals)
"""

from pathlib import Path
from datetime import datetime
import pandas as pd
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))
import config

# openpyxl imports — we only import what we use
from openpyxl import Workbook
from openpyxl.styles import (
    Font, PatternFill, Alignment, Border, Side, numbers
)
from openpyxl.utils import get_column_letter
from openpyxl.formatting.rule import ColorScaleRule, DataBarRule
from openpyxl.worksheet.worksheet import Worksheet


# ══════════════════════════════════════════════════════════════════════════════
# STYLE CONSTANTS — define colors and fonts once, reuse everywhere
# ══════════════════════════════════════════════════════════════════════════════

# Color palette (hex, no leading #)
COLOR_HEADER_DARK  = "1A3A5C"   # dark navy — main header row
COLOR_HEADER_LIGHT = "2E6DA4"   # medium blue — sub-headers
COLOR_ACCENT       = "D4E6F1"   # pale blue — alternating row tint
COLOR_GOLD         = "F4D03F"   # gold — Stanley Cup champion highlight
COLOR_GREEN_LOW    = "FFFFFF"   # white (low end of color scale)
COLOR_GREEN_MID    = "C6EFCE"   # light green
COLOR_GREEN_HIGH   = "1E8449"   # dark green (high end)
COLOR_RED_HIGH     = "C00000"   # red (negative values)
COLOR_WHITE        = "FFFFFF"
COLOR_LIGHT_GRAY   = "F2F2F2"

# Fonts
FONT_HEADER    = Font(name="Calibri", bold=True, color=COLOR_WHITE, size=11)
FONT_SUBHEADER = Font(name="Calibri", bold=True, color=COLOR_WHITE, size=10)
FONT_BODY      = Font(name="Calibri", size=10)
FONT_BOLD_BODY = Font(name="Calibri", bold=True, size=10)

# Fills
FILL_HEADER    = PatternFill("solid", fgColor=COLOR_HEADER_DARK)
FILL_SUBHEADER = PatternFill("solid", fgColor=COLOR_HEADER_LIGHT)
FILL_ACCENT    = PatternFill("solid", fgColor=COLOR_ACCENT)
FILL_GOLD      = PatternFill("solid", fgColor=COLOR_GOLD)
FILL_GRAY      = PatternFill("solid", fgColor=COLOR_LIGHT_GRAY)

# Alignments
ALIGN_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=False)
ALIGN_LEFT   = Alignment(horizontal="left",   vertical="center")
ALIGN_RIGHT  = Alignment(horizontal="right",  vertical="center")

# Thin border for header bottom
THIN = Side(style="thin", color="AAAAAA")
BORDER_BOTTOM = Border(bottom=THIN)


# ══════════════════════════════════════════════════════════════════════════════
# HELPER FUNCTIONS
# ══════════════════════════════════════════════════════════════════════════════

def style_header_row(ws: Worksheet, row: int, n_cols: int, fill=FILL_HEADER, font=FONT_HEADER):
    """Apply header styling to every cell in a row."""
    for col in range(1, n_cols + 1):
        cell = ws.cell(row=row, column=col)
        cell.font      = font
        cell.fill      = fill
        cell.alignment = ALIGN_CENTER
        cell.border    = BORDER_BOTTOM


def autosize_columns(ws: Worksheet, min_width: int = 8, max_width: int = 40):
    """
    Set each column's width to fit its longest content.

    WHY cap at max_width?
      Very long strings (player bios, team names) would make columns unusably
      wide.  We truncate visually but the full value is still in the cell.
    """
    for col_cells in ws.columns:
        col_letter = get_column_letter(col_cells[0].column)
        max_len = 0
        for cell in col_cells:
            if cell.value is not None:
                max_len = max(max_len, len(str(cell.value)))
        width = max(min_width, min(max_len + 2, max_width))
        ws.column_dimensions[col_letter].width = width


def write_df_to_sheet(
    ws: Worksheet,
    df: pd.DataFrame,
    start_row: int = 1,
    freeze_row: int = 2,
    alternate_rows: bool = True,
):
    """
    Write a DataFrame to a worksheet starting at start_row.

    What this does:
      1. Writes the header row with dark blue styling
      2. Writes data rows, optionally alternating background colors
      3. Freezes the header so it stays visible when scrolling
      4. Auto-sizes all columns

    Parameters
    ----------
    ws          : the target worksheet
    df          : data to write
    start_row   : which row to start at (1 = top of sheet)
    freeze_row  : row number to freeze panes AT (freeze_row+1 stays fixed)
    alternate_rows : apply light-blue tint on even rows
    """
    n_cols = len(df.columns)

    # ── Header row ───────────────────────────────────────────────────────
    for col_idx, col_name in enumerate(df.columns, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=col_name)
        cell.font      = FONT_HEADER
        cell.fill      = FILL_HEADER
        cell.alignment = ALIGN_CENTER
        cell.border    = BORDER_BOTTOM

    # ── Data rows ────────────────────────────────────────────────────────
    for row_idx, (_, data_row) in enumerate(df.iterrows(), start=start_row + 1):
        is_even = (row_idx - start_row) % 2 == 0
        row_fill = FILL_ACCENT if (alternate_rows and is_even) else None

        for col_idx, value in enumerate(data_row, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.font = FONT_BODY
            if row_fill:
                cell.fill = row_fill

            # Right-align numbers, left-align text
            if isinstance(value, (int, float)):
                cell.alignment = ALIGN_RIGHT
            else:
                cell.alignment = ALIGN_LEFT

    # ── Freeze panes ─────────────────────────────────────────────────────
    # freeze_panes fixes everything ABOVE and LEFT of the given cell.
    # Setting it to "A2" freezes row 1 (the header).
    ws.freeze_panes = ws.cell(row=freeze_row + 1, column=1)

    # ── Auto-size columns ────────────────────────────────────────────────
    autosize_columns(ws)

    return start_row + 1 + len(df)   # returns next available row


def add_color_scale(ws: Worksheet, col_letter: str, start_row: int, end_row: int,
                    low_color=COLOR_GREEN_LOW, mid_color=COLOR_GREEN_MID, high_color=COLOR_GREEN_HIGH):
    """
    Apply a 3-color scale conditional format to a column range.

    This is what makes cells automatically shade from white → green based
    on how high their value is relative to the column's min/max.

    WHY use this?
      At a glance you can see who had the highest points, best GAA, etc.
      without reading every number.
    """
    cell_range = f"{col_letter}{start_row}:{col_letter}{end_row}"
    rule = ColorScaleRule(
        start_type="min", start_color=low_color,
        mid_type="percentile", mid_value=50, mid_color=mid_color,
        end_type="max", end_color=high_color,
    )
    ws.conditional_formatting.add(cell_range, rule)


def add_sheet_title(ws: Worksheet, title: str, subtitle: str, n_cols: int):
    """
    Add a 2-row title block at the top of a sheet.

    Returns the next available row (3).
    """
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=n_cols)
    title_cell = ws.cell(row=1, column=1, value=title)
    title_cell.font      = Font(name="Calibri", bold=True, size=14, color=COLOR_WHITE)
    title_cell.fill      = FILL_HEADER
    title_cell.alignment = ALIGN_CENTER

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=n_cols)
    sub_cell = ws.cell(row=2, column=1, value=subtitle)
    sub_cell.font      = Font(name="Calibri", size=10, color=COLOR_WHITE, italic=True)
    sub_cell.fill      = FILL_SUBHEADER
    sub_cell.alignment = ALIGN_CENTER

    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 16

    return 3   # data starts at row 3


# ══════════════════════════════════════════════════════════════════════════════
# DATA QUERIES — pull from SQLite into DataFrames
# ══════════════════════════════════════════════════════════════════════════════

def get_skater_data() -> pd.DataFrame:
    from database.db import query_df
    return query_df("""
        SELECT
            s.season            AS "Season",
            p.player_name       AS "Player",
            p.position          AS "Pos",
            s.team              AS "Team",
            s.gp                AS "GP",
            s.goals             AS "G",
            s.assists           AS "A",
            s.points            AS "PTS",
            s.plus_minus        AS "+/-",
            s.pim               AS "PIM",
            s.ev_goals          AS "EVG",
            s.pp_goals          AS "PPG",
            s.sh_goals          AS "SHG",
            s.gw_goals          AS "GWG",
            s.ev_assists        AS "EVA",
            s.pp_assists        AS "PPA",
            s.sh_assists        AS "SHA",
            s.shots             AS "SOG",
            s.shot_pct          AS "S%",
            s.atoi              AS "ATOI",
            s.blocks            AS "BLK",
            s.hits              AS "HIT",
            s.takeaways         AS "TK",
            s.giveaways         AS "GV",
            s.fo_pct            AS "FO%",
            CASE WHEN p.is_undrafted = 1 THEN 'Undrafted'
                 ELSE 'Rd ' || p.draft_round || ' #' || p.overall_pick
            END                 AS "Draft Status",
            p.draft_year        AS "Draft Year",
            p.drafting_team     AS "Drafted By",
            c.cap_hit           AS "Cap Hit ($)",
            CASE WHEN c.cap_hit > 0
                 THEN ROUND(s.points * 1.0 / (c.cap_hit / 1000000.0), 2)
                 ELSE NULL
            END                 AS "PTS/$M"
        FROM skater_stats s
        JOIN players p USING (player_id)
        LEFT JOIN contracts c ON s.player_id = c.player_id AND s.season = c.season
        ORDER BY s.season DESC, s.points DESC
    """)


def get_goalie_data() -> pd.DataFrame:
    from database.db import query_df
    return query_df("""
        SELECT
            g.season            AS "Season",
            p.player_name       AS "Player",
            g.team              AS "Team",
            g.gp                AS "GP",
            g.games_started     AS "GS",
            g.wins              AS "W",
            g.losses            AS "L",
            g.shutouts          AS "SO",
            g.save_pct          AS "SV%",
            g.gaa               AS "GAA",
            g.goals_against     AS "GA",
            g.saves             AS "SV",
            g.shots_against     AS "SA",
            g.gsaa              AS "GSAA",
            CASE WHEN p.is_undrafted = 1 THEN 'Undrafted'
                 ELSE 'Rd ' || p.draft_round || ' #' || p.overall_pick
            END                 AS "Draft Status",
            p.draft_year        AS "Draft Year",
            c.cap_hit           AS "Cap Hit ($)"
        FROM goalie_stats g
        JOIN players p USING (player_id)
        LEFT JOIN contracts c ON g.player_id = c.player_id AND g.season = c.season
        ORDER BY g.season DESC, g.save_pct DESC
    """)


def get_career_data() -> pd.DataFrame:
    from database.db import query_df
    return query_df("""
        SELECT
            player_name         AS "Player",
            position            AS "Pos",
            draft_status        AS "Draft Status",
            drafting_team       AS "Drafted By",
            playoff_seasons     AS "PO Seasons",
            career_gp           AS "Career GP",
            career_goals        AS "Goals",
            career_assists      AS "Assists",
            career_points       AS "Points",
            career_gw_goals     AS "GWG",
            points_per_game     AS "PTS/GP"
        FROM v_player_career
        ORDER BY career_points DESC
    """)


def get_value_rankings() -> pd.DataFrame:
    """
    Pull season-by-season CVS rankings from the v_value_rankings view.

    Each row is one player-season with all four CVS components visible,
    so a reader can see exactly WHY a player ranked where they did.
    """
    from database.db import query_df
    return query_df("""
        SELECT
            season          AS "Season",
            "Rank",
            "Player",
            "Pos",
            "Team",
            "GP",
            "G",
            "A",
            "PTS",
            "GWG",
            "PPS",
            "ERA",
            "RDB",
            "DSS",
            "CVS",
            "Draft Status"
        FROM v_value_rankings
        ORDER BY season DESC, CVS DESC
    """)


def get_career_value() -> pd.DataFrame:
    """
    Pull career-level CVS aggregates from the v_career_value view.

    Total CVS rewards players who were consistently valuable across many
    playoff runs — not just one great year.
    """
    from database.db import query_df
    return query_df("""
        SELECT
            player_name     AS "Player",
            position        AS "Pos",
            draft_status    AS "Draft Status",
            seasons         AS "PO Seasons",
            career_gp       AS "Career GP",
            career_pts      AS "Career PTS",
            avg_cvs         AS "Avg CVS",
            peak_cvs        AS "Peak CVS",
            total_cvs       AS "Total CVS"
        FROM v_career_value
        ORDER BY total_cvs DESC
    """)


def get_team_records() -> pd.DataFrame:
    from database.db import query_df
    return query_df("""
        SELECT
            season          AS "Season",
            team_name       AS "Team",
            team_abbrev     AS "Abbrev",
            wins            AS "W",
            losses          AS "L",
            gp              AS "GP",
            goals_for       AS "GF",
            goals_against   AS "GA",
            goal_diff       AS "DIFF",
            round_reached_label AS "Round Reached",
            CASE champion WHEN 1 THEN 'CHAMPION' ELSE '' END AS "Champion"
        FROM v_team_history
    """)


def get_series_data() -> pd.DataFrame:
    from database.db import query_df
    return query_df("""
        SELECT
            season              AS "Season",
            CASE round
                WHEN 1 THEN '1st Round'
                WHEN 2 THEN '2nd Round'
                WHEN 3 THEN 'Conf Final'
                WHEN 4 THEN 'Stanley Cup Final'
            END                 AS "Round",
            team_high           AS "Team A",
            team_low            AS "Team B",
            winner              AS "Winner",
            series_length       AS "Games",
            wins_high           AS "Team A W",
            wins_low            AS "Team B W"
        FROM playoff_series
        ORDER BY season DESC, round DESC
    """)


def get_games_data() -> pd.DataFrame:
    from database.db import query_df
    return query_df("""
        SELECT
            g.season            AS "Season",
            CASE ps.round
                WHEN 1 THEN '1st Round'
                WHEN 2 THEN '2nd Round'
                WHEN 3 THEN 'Conf Final'
                WHEN 4 THEN 'SCF'
            END                 AS "Round",
            g.game_date         AS "Date",
            g.home_team         AS "Home",
            g.home_score        AS "Home Score",
            g.away_score        AS "Away Score",
            g.away_team         AS "Away",
            CASE g.went_to_ot WHEN 1 THEN 'OT' ELSE '' END AS "OT",
            g.game_number       AS "Game #"
        FROM playoff_games g
        JOIN playoff_series ps ON g.series_id = ps.series_id
        ORDER BY g.season DESC, ps.round DESC, g.game_date
    """)


# ══════════════════════════════════════════════════════════════════════════════
# WORKBOOK BUILDERS
# ══════════════════════════════════════════════════════════════════════════════

def build_players_workbook(output_path: Path):
    """
    Build players.xlsx with five sheets:
      1. Skaters       — one row per player per season (stats + draft info)
      2. Goalies       — one row per goalie per season
      3. Career Totals — lifetime playoff totals per player, ranked by points
      4. CVS Rankings  — Composite Value Score per player-season (all components visible)
      5. Career Value  — career CVS leaders (total CVS across all seasons)
    """
    wb = Workbook()

    # openpyxl creates a default sheet; remove it and add ours
    wb.remove(wb.active)

    # ── Sheet 1: Skaters ─────────────────────────────────────────────────
    ws_sk = wb.create_sheet("Skaters")
    skaters = get_skater_data()

    n_cols = len(skaters.columns)
    data_start = add_sheet_title(
        ws_sk,
        f"NHL Playoff Skater Statistics — {config.START_YEAR} to {config.END_YEAR}",
        f"Players with {config.MIN_PLAYOFF_GAMES}+ games  |  Generated {datetime.now():%Y-%m-%d}",
        n_cols,
    )
    last_row = write_df_to_sheet(ws_sk, skaters, start_row=data_start, freeze_row=data_start)

    # Add color scale to Points and Goals columns (if they exist)
    col_names = list(skaters.columns)
    for col_name, color_high in [("PTS", COLOR_GREEN_HIGH), ("G", COLOR_GREEN_HIGH)]:
        if col_name in col_names:
            col_letter = get_column_letter(col_names.index(col_name) + 1)
            add_color_scale(ws_sk, col_letter, data_start + 1, last_row - 1,
                           high_color=color_high)

    # ── Sheet 2: Goalies ─────────────────────────────────────────────────
    ws_gl = wb.create_sheet("Goalies")
    goalies = get_goalie_data()

    n_cols_g = len(goalies.columns)
    data_start_g = add_sheet_title(
        ws_gl,
        f"NHL Playoff Goalie Statistics — {config.START_YEAR} to {config.END_YEAR}",
        f"Goalies with {config.MIN_PLAYOFF_GAMES}+ games  |  Generated {datetime.now():%Y-%m-%d}",
        n_cols_g,
    )
    last_row_g = write_df_to_sheet(ws_gl, goalies, start_row=data_start_g, freeze_row=data_start_g)

    # Color scale for SV% (higher = greener)
    gl_cols = list(goalies.columns)
    if "SV%" in gl_cols:
        col_letter = get_column_letter(gl_cols.index("SV%") + 1)
        add_color_scale(ws_gl, col_letter, data_start_g + 1, last_row_g - 1)

    # ── Sheet 3: Career Totals ───────────────────────────────────────────
    ws_ca = wb.create_sheet("Career Totals")
    career = get_career_data()

    n_cols_c = len(career.columns)
    data_start_c = add_sheet_title(
        ws_ca,
        "NHL Playoff Career Leaders — All-Time (2000-2026)",
        f"Minimum 1 playoff appearance  |  Ranked by career points",
        n_cols_c,
    )
    write_df_to_sheet(ws_ca, career, start_row=data_start_c, freeze_row=data_start_c)

    # ── Sheet 4: CVS Rankings ─────────────────────────────────────────────
    #
    # WHY show all four components (PPS, ERA, RDB, DSS)?
    #   The score only makes sense if you can see why someone ranked high.
    #   Richard Zednik 2002 has a tiny sample (4 GP) but ERA > 1.2 and DSS 1.55
    #   multiplied his raw PPS dramatically.  Showing the components lets the
    #   reader agree or disagree with the weighting — that's the whole point.
    #
    ws_vr = wb.create_sheet("CVS Rankings")
    value_rankings = get_value_rankings()

    if not value_rankings.empty:
        n_cols_vr = len(value_rankings.columns)
        data_start_vr = add_sheet_title(
            ws_vr,
            f"NHL Playoff Value Rankings (CVS) — {config.START_YEAR} to {config.END_YEAR}",
            "CVS = PPS x ERA x RDB x DSS  |  Sorted by season (newest first), then CVS",
            n_cols_vr,
        )
        last_row_vr = write_df_to_sheet(ws_vr, value_rankings,
                                        start_row=data_start_vr, freeze_row=data_start_vr)

        # Color scales let you instantly spot the standout values
        vr_cols = list(value_rankings.columns)
        for col_name in ("CVS", "PTS", "PPS"):
            if col_name in vr_cols:
                col_letter = get_column_letter(vr_cols.index(col_name) + 1)
                add_color_scale(ws_vr, col_letter, data_start_vr + 1, last_row_vr - 1)
    else:
        ws_vr.cell(row=1, column=1,
                   value="Value scores not found — run run_scorer.py first")

    # ── Sheet 5: Career Value ─────────────────────────────────────────────
    #
    # Total CVS rewards players who showed up year after year in big playoff
    # moments — not just one lucky run.  Pavelski (Rd 7 #205) leads because
    # his late-round DSS multiplied a great PPS across 15 seasons.
    #
    ws_cv = wb.create_sheet("Career Value")
    career_value = get_career_value()

    if not career_value.empty:
        n_cols_cv = len(career_value.columns)
        data_start_cv = add_sheet_title(
            ws_cv,
            "NHL Playoff Career Value Leaders — All-Time (CVS)",
            "Ranked by Total CVS  |  Rewards consistent playoff excellence across many seasons",
            n_cols_cv,
        )
        last_row_cv = write_df_to_sheet(ws_cv, career_value,
                                        start_row=data_start_cv, freeze_row=data_start_cv)

        # Color scale on Total CVS so the drop-off from elite to average is visible
        cv_cols = list(career_value.columns)
        for col_name in ("Total CVS", "Avg CVS", "Peak CVS"):
            if col_name in cv_cols:
                col_letter = get_column_letter(cv_cols.index(col_name) + 1)
                add_color_scale(ws_cv, col_letter, data_start_cv + 1, last_row_cv - 1)
    else:
        ws_cv.cell(row=1, column=1,
                   value="Career value data not found — run run_scorer.py first")

    wb.save(output_path)
    print(f"  Saved: {output_path}")
    print(f"    Skaters:      {len(skaters):,} rows")
    print(f"    Goalies:      {len(goalies):,} rows")
    print(f"    Career:       {len(career):,} players")
    print(f"    CVS Rankings: {len(value_rankings):,} player-seasons" if not value_rankings.empty else "    CVS Rankings: (no data)")
    print(f"    Career Value: {len(career_value):,} players" if not career_value.empty else "    Career Value: (no data)")


def build_teams_workbook(output_path: Path):
    """
    Build teams.xlsx with three sheets:
      1. Team Records  — per-team record per playoff year
      2. Series        — each series result
      3. Game Log      — every game
    """
    wb = Workbook()
    wb.remove(wb.active)

    # ── Sheet 1: Team Records ────────────────────────────────────────────
    ws_tr = wb.create_sheet("Team Records")
    records = get_team_records()

    n_cols = len(records.columns)
    data_start = add_sheet_title(
        ws_tr,
        f"NHL Playoff Team Records — {config.START_YEAR} to {config.END_YEAR}",
        f"Generated {datetime.now():%Y-%m-%d}",
        n_cols,
    )
    last_row = write_df_to_sheet(ws_tr, records, start_row=data_start, freeze_row=data_start)

    # Highlight champion rows in gold
    champion_col = list(records.columns).index("Champion") + 1
    for row_idx in range(data_start + 1, last_row):
        champ_cell = ws_tr.cell(row=row_idx, column=champion_col)
        if champ_cell.value == "CHAMPION":
            for col_idx in range(1, n_cols + 1):
                ws_tr.cell(row=row_idx, column=col_idx).fill = FILL_GOLD
                ws_tr.cell(row=row_idx, column=col_idx).font = FONT_BOLD_BODY

    # ── Sheet 2: Series Results ──────────────────────────────────────────
    ws_sr = wb.create_sheet("Series")
    series = get_series_data()

    if not series.empty:
        n_cols_s = len(series.columns)
        data_start_s = add_sheet_title(
            ws_sr,
            "NHL Playoff Series Results — 2000 to 2026",
            "Each series: teams, winner, games played",
            n_cols_s,
        )
        write_df_to_sheet(ws_sr, series, start_row=data_start_s, freeze_row=data_start_s)
    else:
        ws_sr.cell(row=1, column=1, value="Series data not yet loaded — run team game scraper")

    # ── Sheet 3: Game Log ────────────────────────────────────────────────
    ws_gl = wb.create_sheet("Game Log")
    games = get_games_data()

    if not games.empty:
        n_cols_g = len(games.columns)
        data_start_g = add_sheet_title(
            ws_gl,
            "NHL Playoff Game-by-Game Log — 2000 to 2026",
            "Every playoff game: date, score, OT",
            n_cols_g,
        )
        write_df_to_sheet(ws_gl, games, start_row=data_start_g, freeze_row=data_start_g)
    else:
        ws_gl.cell(row=1, column=1, value="Game log not yet loaded — run team game scraper")

    wb.save(output_path)
    print(f"  Saved: {output_path}")
    print(f"    Team Records: {len(records):,} rows")
    print(f"    Series: {len(series):,} rows")
    print(f"    Games: {len(games):,} rows")


# ══════════════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

def build_all():
    """Build both workbooks and save to the exports directory."""
    config.EXPORTS_DIR.mkdir(exist_ok=True)

    players_path = config.EXPORTS_DIR / "players.xlsx"
    teams_path   = config.EXPORTS_DIR / "teams.xlsx"

    print("\n=== Building players.xlsx ===")
    try:
        build_players_workbook(players_path)
    except Exception as e:
        print(f"  ERROR: {e}")
        print("  (Make sure build_database.py has been run first)")

    print("\n=== Building teams.xlsx ===")
    try:
        build_teams_workbook(teams_path)
    except Exception as e:
        print(f"  ERROR: {e}")

    print(f"\nDone. Workbooks saved to: {config.EXPORTS_DIR}")


if __name__ == "__main__":
    build_all()
