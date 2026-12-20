"""Predictions & Interactive Map page."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

import pandas as pd
import streamlit as st

import charts
import db


def _format_form_badges(form_str: str) -> str:
    """Turn a form string like 'WWDLW' into readable colored badges."""
    if not form_str or form_str == "N/A":
        return "N/A"
    mapping = {"W": "🟢 W", "D": "🟡 D", "L": "🔴 L"}
    tokens = [mapping.get(ch.upper(), ch) for ch in str(form_str).strip() if ch.strip()]
    return "  ".join(tokens) if tokens else str(form_str)


def _render_match_inspector(match: pd.Series) -> None:
    """Render detailed match card: head-to-head standings, venue, weather, and model output."""
    home = str(match.get("home_team", "Home"))
    away = str(match.get("away_team", "Away"))
    league = match.get("league")

    with st.container(border=True):
        header_col, close_col = st.columns([6, 1])
        with header_col:
            st.subheader(f"⚽ {home} vs {away}")
            game_date = match.get("game_date")
            date_label = game_date.strftime("%Y-%m-%d") if pd.notnull(game_date) else "N/A"
            st.caption(
                f"{league or 'Unknown League'}  •  {date_label} {match.get('game_time', '')}  •  "
                f"Model: {match.get('model', 'N/A')}"
            )
        with close_col:
            if st.button("Close", key="close_match_inspector", width="stretch"):
                st.session_state.pop("selected_match_key", None)
                st.rerun(scope="fragment")

        # Team Comparison from team_statistics
        try:
            team_stats = db.get_team_comparison(home, away, league=league)
        except db.DatabaseError as exc:
            st.warning(f"Could not load team comparison: {exc}")
            team_stats = {}

        if team_stats:
            h_stats = team_stats.get(home, {})
            a_stats = team_stats.get(away, {})
            st.markdown("##### ⚔️ Team Form & Standings")
            comp_df = pd.DataFrame(
                [
                    {"Metric": "League Rank", home: str(h_stats.get("league_rank", "N/A")), away: str(a_stats.get("league_rank", "N/A"))},
                    {"Metric": "Points", home: str(h_stats.get("points", "N/A")), away: str(a_stats.get("points", "N/A"))},
                    {
                        "Metric": "Goals (For - Against)",
                        home: f"{h_stats.get('goals_for', 'N/A')} - {h_stats.get('goals_against', 'N/A')}",
                        away: f"{a_stats.get('goals_for', 'N/A')} - {a_stats.get('goals_against', 'N/A')}",
                    },
                    {
                        "Metric": "Last 5 Games",
                        home: _format_form_badges(h_stats.get("last_5_games", "N/A")),
                        away: _format_form_badges(a_stats.get("last_5_games", "N/A")),
                    },
                ]
            )
            st.dataframe(comp_df, hide_index=True, width="stretch")

        col1, col2, col3 = st.columns(3)

        with col1:
            with st.container(border=True):
                st.markdown("**🏟️ Venue & Match**")
                st.write(f"**Stadium:** {match.get('stadium', 'Unknown')}")
                st.write(f"**City:** {match.get('city', 'Unknown')}")
                if pd.notnull(match.get("country")):
                    st.write(f"**Country:** {match.get('country')}")
                st.write(f"**League:** {league or 'Unknown'}")

        with col2:
            with st.container(border=True):
                st.markdown("**🌤️ Weather Forecast**")
                temp = match.get("temperature_c")
                wind = match.get("wind_speed_kmh")
                st.write(f"**Temperature:** {f'{temp:.1f} °C' if pd.notnull(temp) else 'N/A'}")
                st.write(f"**Wind Speed:** {f'{wind:.1f} km/h' if pd.notnull(wind) else 'N/A'}")
                st.write(f"**Conditions:** {match.get('weather_description', 'N/A')}")

        with col3:
            with st.container(border=True):
                st.markdown("**🎯 Model Prediction**")
                pred = str(match.get("prediction", "N/A"))
                pred_label = charts.PREDICTION_LABELS.get(pred, pred)
                odds = match.get("predicted_odds")
                conf = match.get("confidence")
                draw_p = match.get("draw_probability")
                st.write(f"**Pick:** {pred_label}")
                st.write(f"**Predicted Odds:** {f'{odds:.2f}' if pd.notnull(odds) else 'N/A'}")
                st.write(f"**Confidence:** {f'{conf:.2f}' if pd.notnull(conf) else 'N/A'}")
                st.write(f"**Draw Probability:** {f'{draw_p * 100:.1f}%' if pd.notnull(draw_p) else 'N/A'}")


@st.fragment
def _render_predictions_explorer(filtered_df: pd.DataFrame) -> None:
    """Fragment for the interactive table, map, and match inspector (avoids full-page reruns)."""
    tab_table, tab_map = st.tabs(["📋 Predictions Table", "🗺️ Match Map"])

    # Build a stable match key so selection survives sorting/filtering safely
    work_df = filtered_df.reset_index(drop=True).copy()
    work_df["_match_key"] = (
        work_df["game_date"].dt.strftime("%Y-%m-%d").fillna("")
        + "|"
        + work_df["home_team"].astype(str)
        + "|"
        + work_df["away_team"].astype(str)
    )

    with tab_table:
        display_df = work_df[
            [
                "game_date",
                "game_time",
                "league",
                "home_team",
                "away_team",
                "prediction",
                "predicted_odds",
                "confidence",
                "draw_probability",
                "stadium",
                "temperature_c",
                "weather_description",
            ]
        ].copy()

        # Convert draw_probability to 0-100 scale for ProgressColumn display
        display_df["draw_prob_pct"] = (display_df["draw_probability"] * 100).round(1)
        display_df = display_df.drop(columns=["draw_probability"])

        table_event = st.dataframe(
            display_df,
            width="stretch",
            height=460,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            column_config={
                "game_date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
                "game_time": st.column_config.TextColumn("Time"),
                "league": st.column_config.TextColumn("League"),
                "home_team": st.column_config.TextColumn("Home"),
                "away_team": st.column_config.TextColumn("Away"),
                "prediction": st.column_config.TextColumn("Pick", width="small"),
                "predicted_odds": st.column_config.NumberColumn("Odds", format="%.2f"),
                "confidence": st.column_config.NumberColumn("Confidence", format="%.2f"),
                "draw_prob_pct": st.column_config.ProgressColumn(
                    "Draw Prob %",
                    format="%.1f%%",
                    min_value=0,
                    max_value=100,
                ),
                "stadium": st.column_config.TextColumn("Stadium"),
                "temperature_c": st.column_config.NumberColumn("Temp", format="%.1f °C"),
                "weather_description": st.column_config.TextColumn("Weather"),
            },
        )

        table_rows = (
            table_event.selection.rows
            if table_event and table_event.selection and table_event.selection.rows
            else []
        )
        table_sel_key = (
            work_df.iloc[table_rows[0]]["_match_key"]
            if table_rows and 0 <= table_rows[0] < len(work_df)
            else None
        )
        if table_sel_key != st.session_state.get("_last_table_sel"):
            st.session_state["_last_table_sel"] = table_sel_key
            if table_sel_key:
                st.session_state["selected_match_key"] = table_sel_key

        csv_bytes = display_df.to_csv(index=False).encode("utf-8")
        st.download_button(
            label="📥 Download Filtered Predictions (CSV)",
            data=csv_bytes,
            file_name=f"pokopred_predictions_{datetime.now().strftime('%Y%m%d')}.csv",
            mime="text/csv",
        )

    with tab_map:
        coords_df = work_df.dropna(subset=["latitude", "longitude"]).copy()
        coords_df = coords_df[(coords_df["latitude"] != 0) & (coords_df["longitude"] != 0)].reset_index(drop=True)

        if coords_df.empty:
            st.info("No matches in the current filter have stadium coordinates.")
        else:
            ctrl_col1, ctrl_col2 = st.columns([3, 1])
            with ctrl_col1:
                st.caption(
                    f"Showing **{len(coords_df):,}** mapped matches — click any pin to inspect team stats, weather, and prediction details."
                )
            with ctrl_col2:
                color_by = st.segmented_control(
                    "Color pins by",
                    options=["Prediction", "Confidence"],
                    default="Prediction",
                    label_visibility="collapsed",
                )

            fig = charts.create_predictions_map(coords_df, color_by=color_by or "Prediction")
            map_event = st.plotly_chart(fig, width="stretch", key="predictions_map", on_select="rerun")

            map_sel_key = None
            if map_event and map_event.selection and map_event.selection.points:
                pt = map_event.selection.points[0]
                pt_idx = pt.get("point_index") if isinstance(pt, dict) else getattr(pt, "point_index", None)
                if pt_idx is not None and 0 <= pt_idx < len(coords_df):
                    map_sel_key = coords_df.iloc[pt_idx]["_match_key"]
            if map_sel_key != st.session_state.get("_last_map_sel"):
                st.session_state["_last_map_sel"] = map_sel_key
                if map_sel_key:
                    st.session_state["selected_match_key"] = map_sel_key

    # Render Match Inspector if a valid match in the current filtered set is selected
    selected_key: Optional[str] = st.session_state.get("selected_match_key")
    if selected_key:
        matched = work_df[work_df["_match_key"] == selected_key]
        if not matched.empty:
            _render_match_inspector(matched.iloc[0])
        else:
            st.session_state.pop("selected_match_key", None)


def render() -> None:
    """Entry point for the Predictions & Map page."""
    st.title("🎯 Match Predictions & Geospatial Explorer")

    try:
        sessions = db.get_available_sessions()
    except db.DatabaseError as exc:
        st.error(f"Could not load prediction sessions: {exc}")
        return

    # Sidebar filters specific to Predictions
    with st.sidebar:
        st.subheader("🎯 Prediction Filters")
        selected_session = st.selectbox(
            "Prediction Session",
            options=sessions if sessions else ["Latest"],
            index=0,
            help="Defaults to the most recent prediction session.",
        )

    session_arg = selected_session if sessions else None
    try:
        df = db.get_enhanced_predictions(session_id=session_arg, last_session_only=not bool(session_arg))
    except db.DatabaseError as exc:
        st.error(f"Failed to load predictions: {exc}")
        return

    if df.empty:
        st.warning("No predictions found for the selected session.")
        return

    # Dynamic sidebar filters derived from the loaded session
    with st.sidebar:
        valid_dates = df["game_date"].dropna()
        if not valid_dates.empty:
            min_d = valid_dates.min().date()
            max_d = valid_dates.max().date()
            date_range = st.date_input(
                "Match Dates",
                value=(min_d, max_d),
                min_value=min_d,
                max_value=max_d,
            )
        else:
            date_range = None

        all_leagues = sorted(df["league"].dropna().unique().tolist())
        selected_leagues = st.multiselect(
            "Leagues",
            options=all_leagues,
            default=[],
            placeholder="All leagues",
        )

        selected_outcomes = st.pills(
            "Predicted Outcome",
            options=["H", "D", "A"],
            selection_mode="multi",
            default=["H", "D", "A"],
        )

        team_search = st.text_input("Search Team", placeholder="e.g. Arsenal, Real Madrid...")

    # Apply filters on a copy (never mutate cached DataFrame!)
    filtered = df.copy()
    if isinstance(date_range, tuple) and len(date_range) == 2:
        start_d, end_d = date_range
        filtered = filtered[
            (filtered["game_date"].dt.date >= start_d) & (filtered["game_date"].dt.date <= end_d)
        ]
    if selected_leagues:
        filtered = filtered[filtered["league"].isin(selected_leagues)]
    if selected_outcomes:
        filtered = filtered[filtered["prediction"].isin(selected_outcomes)]
    if team_search.strip():
        needle = team_search.strip().lower()
        filtered = filtered[
            filtered["home_team"].str.lower().str.contains(needle, na=False)
            | filtered["away_team"].str.lower().str.contains(needle, na=False)
        ]

    # KPI Row
    models = sorted(filtered["model"].dropna().unique().tolist())
    model_caption = ", ".join(models) if models else "N/A"
    st.caption(f"Session: `{selected_session}`  •  Model: **{model_caption}**")

    k1, k2, k3, k4 = st.columns(4)
    total = len(filtered)
    home_cnt = int((filtered["prediction"] == "H").sum())
    draw_cnt = int((filtered["prediction"] == "D").sum())
    away_cnt = int((filtered["prediction"] == "A").sum())
    avg_conf = filtered["confidence"].mean() if total else float("nan")
    avg_odds = filtered["predicted_odds"].mean() if total else float("nan")

    with k1:
        st.metric("Matches Shown", f"{total:,}", f"of {len(df):,} in session", border=True)
    with k2:
        st.metric("H / D / A Split", f"{home_cnt} / {draw_cnt} / {away_cnt}", border=True)
    with k3:
        st.metric("Avg Confidence", f"{avg_conf:.2f}" if pd.notnull(avg_conf) else "N/A", border=True)
    with k4:
        st.metric("Avg Predicted Odds", f"{avg_odds:.2f}" if pd.notnull(avg_odds) else "N/A", border=True)

    if filtered.empty:
        st.info("No matches match the current filters. Try widening the date range or clearing filters.")
        return

    _render_predictions_explorer(filtered)
