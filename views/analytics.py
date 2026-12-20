"""Historical Analytics page powered by model_raw_data."""

from __future__ import annotations

import streamlit as st

import charts
import db


def render() -> None:
    """Entry point for the Historical Analytics page."""
    st.title("📈 Historical Match Analytics")

    try:
        opts = db.get_historical_filter_options()
    except db.DatabaseError as exc:
        st.error(f"Could not load historical filter options: {exc}")
        return

    with st.sidebar:
        st.subheader("📈 Historical Filters")
        selected_leagues = st.multiselect(
            "Leagues",
            options=opts["leagues"],
            default=[],
            placeholder="All leagues",
        )
        selected_seasons = st.multiselect(
            "Seasons",
            options=opts["seasons"],
            default=[],
            placeholder="All seasons",
        )
        selected_teams = st.multiselect(
            "Teams",
            options=opts["teams"],
            default=[],
            placeholder="All teams",
        )
        date_range = st.date_input(
            "Date Range",
            value=(opts["min_date"], opts["max_date"]),
            min_value=opts["min_date"],
            max_value=opts["max_date"],
        )

    date_from = str(date_range[0]) if isinstance(date_range, tuple) and len(date_range) >= 1 else str(opts["min_date"])
    date_to = str(date_range[1]) if isinstance(date_range, tuple) and len(date_range) == 2 else str(opts["max_date"])

    leagues_arg = tuple(selected_leagues) if selected_leagues else None
    seasons_arg = tuple(selected_seasons) if selected_seasons else None
    teams_arg = tuple(selected_teams) if selected_teams else None

    try:
        summary = db.get_historical_summary(
            leagues=leagues_arg,
            seasons=seasons_arg,
            teams=teams_arg,
            date_from=date_from,
            date_to=date_to,
        )
        league_eff_df = db.get_league_efficiency_analytics(
            leagues=leagues_arg,
            seasons=seasons_arg,
            teams=teams_arg,
            date_from=date_from,
            date_to=date_to,
        )
    except db.DatabaseError as exc:
        st.error(f"Failed to load historical analytics: {exc}")
        return

    # KPI Row
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.metric("Total Matches", f"{summary['total_games']:,}", border=True)
    with k2:
        st.metric("Leagues Covered", f"{summary['total_leagues']:,}", border=True)
    with k3:
        st.metric("Seasons Covered", f"{summary['total_seasons']:,}", border=True)
    with k4:
        st.metric("Teams Covered", f"{summary['total_teams']:,}", border=True)

    if summary["total_games"] == 0:
        st.info("No historical matches match the selected filters.")
        return

    st.divider()

    # Core 3-chart overview
    c1, c2, c3 = st.columns(3)
    with c1:
        st.plotly_chart(charts.create_results_donut(summary), width="stretch")
    with c2:
        st.plotly_chart(charts.create_goals_shots_chart(summary), width="stretch")
    with c3:
        st.plotly_chart(charts.create_odds_comparison_chart(summary), width="stretch")

    st.divider()

    # League Efficiency Breakdown
    st.subheader("🎯 League Scoring & Shot Efficiency")
    if league_eff_df.empty:
        st.info("No per-league efficiency data available for the current filters.")
        return

    chart_col, table_col = st.columns([3, 2])
    with chart_col:
        st.plotly_chart(charts.create_league_efficiency_chart(league_eff_df), width="stretch")
    with table_col:
        st.dataframe(
            league_eff_df,
            width="stretch",
            hide_index=True,
            height=min(480, max(240, len(league_eff_df) * 38 + 42)),
            column_config={
                "league": st.column_config.TextColumn("League"),
                "total_games": st.column_config.NumberColumn("Matches", format="%d"),
                "avg_goals": st.column_config.NumberColumn("Avg Goals", format="%.2f"),
                "avg_shots": st.column_config.NumberColumn("Avg Shots", format="%.2f"),
                "conversion_pct": st.column_config.ProgressColumn(
                    "Conversion %",
                    format="%.1f%%",
                    min_value=0,
                    max_value=25,
                ),
            },
        )
