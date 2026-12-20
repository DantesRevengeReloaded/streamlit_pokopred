"""League Standings & Tables Viewer page."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import streamlit as st

import db


def _classify_zone(row: pd.Series) -> str:
    """Classify table position using each league/season's actual team count."""
    rank = row.get("league_rank")
    size = row.get("league_size")
    if pd.isnull(rank):
        return "—"
    rank_int = int(rank)
    size_int = int(size) if pd.notnull(size) else 20

    if rank_int <= 4:
        return "🟢 Top 4"
    if rank_int <= 6:
        return "🟠 Europe"
    if size_int >= 10 and rank_int > size_int - 3:
        return "🔴 Relegation"
    return "⚪ Mid-Table"


def render() -> None:
    """Entry point for the League Tables page."""
    st.title("🏆 League Standings")

    try:
        opts = db.get_league_table_filter_options()
    except db.DatabaseError as exc:
        st.error(f"Could not load league table filters: {exc}")
        return

    default_season = [opts["seasons"][0]] if opts["seasons"] else []

    with st.sidebar:
        st.subheader("🏆 Standings Filters")
        selected_seasons = st.multiselect(
            "Seasons",
            options=opts["seasons"],
            default=default_season,
            placeholder="All seasons",
        )
        selected_leagues = st.multiselect(
            "Leagues",
            options=opts["leagues"],
            default=[],
            placeholder="All leagues",
        )
        selected_teams = st.multiselect(
            "Teams",
            options=opts["teams"],
            default=[],
            placeholder="All teams",
        )

    try:
        df = db.get_league_table(
            leagues=tuple(selected_leagues) if selected_leagues else None,
            seasons=tuple(selected_seasons) if selected_seasons else None,
            teams=tuple(selected_teams) if selected_teams else None,
        )
    except db.DatabaseError as exc:
        st.error(f"Failed to load league standings: {exc}")
        return

    if df.empty:
        st.info("No league standings match the selected filters.")
        return

    # Summary metrics
    k1, k2, k3 = st.columns(3)
    with k1:
        st.metric("Teams Shown", f"{len(df):,}", border=True)
    with k2:
        st.metric("Leagues", f"{df['league'].nunique():,}", border=True)
    with k3:
        st.metric("Avg PPG", f"{df['points_per_game'].mean():.2f}", border=True)

    display_df = df.copy()
    display_df["zone"] = display_df.apply(_classify_zone, axis=1)

    display_df = display_df[
        [
            "league_rank",
            "zone",
            "team",
            "league",
            "season",
            "total_games_played",
            "total_points",
            "points_per_game",
            "total_goals_scored",
            "total_goals_conceded",
            "goal_difference",
            "last_5_games",
        ]
    ]

    st.dataframe(
        display_df,
        width="stretch",
        height=560,
        hide_index=True,
        column_config={
            "league_rank": st.column_config.NumberColumn("Rank", format="%d", width="small"),
            "zone": st.column_config.TextColumn("Zone", width="small"),
            "team": st.column_config.TextColumn("Team"),
            "league": st.column_config.TextColumn("League"),
            "season": st.column_config.TextColumn("Season", width="small"),
            "total_games_played": st.column_config.NumberColumn("MP", format="%d", width="small"),
            "total_points": st.column_config.NumberColumn("Pts", format="%d", width="small"),
            "points_per_game": st.column_config.ProgressColumn(
                "PPG",
                format="%.2f",
                min_value=0.0,
                max_value=3.0,
            ),
            "total_goals_scored": st.column_config.NumberColumn("GF", format="%d", width="small"),
            "total_goals_conceded": st.column_config.NumberColumn("GA", format="%d", width="small"),
            "goal_difference": st.column_config.NumberColumn("GD", format="%+d", width="small"),
            "last_5_games": st.column_config.TextColumn("Last 5"),
        },
    )

    csv_bytes = display_df.to_csv(index=False).encode("utf-8")
    st.download_button(
        label="📥 Download Standings (CSV)",
        data=csv_bytes,
        file_name=f"pokopred_standings_{datetime.now().strftime('%Y%m%d')}.csv",
        mime="text/csv",
    )
