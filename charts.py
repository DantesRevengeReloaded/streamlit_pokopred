"""
Modern Plotly visualizations and MapLibre (Scattermap) builders for PokoPred.
"""

from __future__ import annotations

from typing import Any, Dict

import pandas as pd
import plotly.graph_objects as go

PREDICTION_COLORS: Dict[str, str] = {
    "H": "#22C55E",  # Emerald - Home Win
    "D": "#F59E0B",  # Amber   - Draw
    "A": "#EF4444",  # Coral   - Away Win
}

PREDICTION_LABELS: Dict[str, str] = {
    "H": "Home Win (H)",
    "D": "Draw (D)",
    "A": "Away Win (A)",
}

_BASE_LAYOUT: Dict[str, Any] = dict(
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="rgba(0,0,0,0)",
    font=dict(color="#E6EDF3", family="sans-serif"),
    hoverlabel=dict(bgcolor="#161B22", bordercolor="#30363D", font=dict(color="#FAFAFA", size=13)),
)


def _optimal_zoom(df: pd.DataFrame) -> float:
    """Estimate a sensible MapLibre zoom level from coordinate spread."""
    if len(df) < 2:
        return 7.0
    lat_span = float(df["latitude"].max() - df["latitude"].min())
    lon_span = float(df["longitude"].max() - df["longitude"].min())
    span = max(lat_span, lon_span)
    if span > 30:
        return 3.0
    if span > 15:
        return 4.0
    if span > 8:
        return 4.8
    if span > 4:
        return 5.5
    if span > 2:
        return 6.5
    if span > 1:
        return 7.5
    return 8.5


def create_predictions_map(
    df: pd.DataFrame,
    color_by: str = "Prediction",
    height: int = 620,
) -> go.Figure:
    """
    Build an interactive MapLibre (go.Scattermap) chart of match predictions.
    Preserves row index in customdata so click-selection maps cleanly back to df.
    """
    if df.empty:
        return go.Figure()

    date_str = pd.to_datetime(df["game_date"], errors="coerce").dt.strftime("%Y-%m-%d").fillna("N/A")
    time_str = df["game_time"].astype(str).fillna("N/A")
    odds_str = df["predicted_odds"].apply(lambda x: f"{x:.2f}" if pd.notnull(x) else "N/A")
    conf_str = df["confidence"].apply(lambda x: f"{x:.2f}" if pd.notnull(x) else "N/A")
    draw_str = df["draw_probability"].apply(lambda x: f"{x * 100:.1f}%" if pd.notnull(x) else "N/A")
    temp_str = df["temperature_c"].apply(lambda x: f"{x:.1f}°C" if pd.notnull(x) else "N/A")

    # Store the DataFrame row position in customdata[0] for reliable click selection
    customdata = list(
        zip(
            range(len(df)),
            date_str,
            time_str,
            df["stadium"].fillna("Unknown"),
            df["city"].fillna("Unknown"),
            df["league"].fillna("Unknown"),
            df["prediction"].fillna("N/A"),
            odds_str,
            conf_str,
            draw_str,
            temp_str,
        )
    )

    if color_by == "Confidence":
        marker = dict(
            size=14,
            color=df["confidence"].fillna(0),
            colorscale="Tealgrn",
            showscale=True,
            colorbar=dict(title="Confidence", thickness=14, len=0.75),
            opacity=0.92,
        )
    else:
        colors = df["prediction"].map(PREDICTION_COLORS).fillna("#94A3B8").tolist()
        marker = dict(size=14, color=colors, opacity=0.92)

    fig = go.Figure(
        go.Scattermap(
            lat=df["latitude"],
            lon=df["longitude"],
            mode="markers",
            marker=marker,
            text=df["home_team"] + " vs " + df["away_team"],
            customdata=customdata,
            hovertemplate=(
                "<b>%{text}</b><br>"
                "%{customdata[5]} • %{customdata[1]} %{customdata[2]}<br>"
                "🏟️ %{customdata[3]} (%{customdata[4]})<br>"
                "🎯 Prediction: <b>%{customdata[6]}</b> | Odds: <b>%{customdata[7]}</b><br>"
                "📊 Confidence: %{customdata[8]} | Draw Prob: %{customdata[9]} | 🌡️ %{customdata[10]}"
                "<extra></extra>"
            ),
            showlegend=False,
        )
    )

    fig.update_layout(
        **_BASE_LAYOUT,
        map=dict(
            style="carto-darkmatter",
            center=dict(
                lat=float(df["latitude"].mean()),
                lon=float(df["longitude"].mean()),
            ),
            zoom=_optimal_zoom(df),
        ),
        height=height,
        margin=dict(r=0, t=10, l=0, b=0),
    )
    return fig


def create_results_donut(summary: Dict[str, Any]) -> go.Figure:
    """Donut chart of Home / Draw / Away match outcomes."""
    total = summary.get("total_games", 0)
    labels = ["Home Win", "Draw", "Away Win"]
    values = [
        summary.get("home_wins", 0),
        summary.get("draws", 0),
        summary.get("away_wins", 0),
    ]
    colors = [PREDICTION_COLORS["H"], PREDICTION_COLORS["D"], PREDICTION_COLORS["A"]]

    fig = go.Figure(
        go.Pie(
            labels=labels,
            values=values,
            hole=0.55,
            marker=dict(colors=colors, line=dict(color="#0E1117", width=2)),
            textinfo="percent",
            textfont=dict(size=13, color="#FAFAFA"),
            hovertemplate="<b>%{label}</b><br>Matches: %{value:,}<br>Share: %{percent}<extra></extra>",
            sort=False,
        )
    )

    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text="Match Results Distribution", x=0.5, xanchor="center", font=dict(size=16)),
        height=380,
        margin=dict(t=55, b=40, l=20, r=20),
        legend=dict(orientation="h", yanchor="top", y=-0.05, xanchor="center", x=0.5),
        annotations=[
            dict(
                text=f"<b>{total:,}</b><br><span style='font-size:11px;color:#8B949E'>Matches</span>",
                x=0.5,
                y=0.5,
                showarrow=False,
                font=dict(size=18, color="#FAFAFA"),
            )
        ],
    )
    return fig


def create_goals_shots_chart(summary: Dict[str, Any]) -> go.Figure:
    """Clean side-by-side comparison of average goals and average shots per match."""
    avg_goals = summary.get("avg_goals", 0.0)
    avg_shots = summary.get("avg_shots", 0.0)
    conversion = round((avg_goals / avg_shots) * 100, 1) if avg_shots > 0 else 0.0

    fig = go.Figure(
        go.Bar(
            x=["Avg Goals / Match", "Avg Shots / Match"],
            y=[avg_goals, avg_shots],
            marker=dict(color=["#FF6B6B", "#4ECDC4"], line=dict(color="#0E1117", width=1)),
            text=[f"{avg_goals:.2f}", f"{avg_shots:.2f}"],
            textposition="outside",
            textfont=dict(size=14, color="#FAFAFA"),
            hovertemplate="<b>%{x}</b><br>Average: %{y:.2f}<extra></extra>",
            width=0.45,
        )
    )

    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(
            text=f"Goals & Shots per Match  <span style='font-size:12px;color:#8B949E'>({conversion:.1f}% conversion)</span>",
            x=0.5,
            xanchor="center",
            font=dict(size=16),
        ),
        height=380,
        margin=dict(t=55, b=40, l=45, r=20),
        yaxis=dict(
            title="Per Match",
            gridcolor="rgba(255,255,255,0.08)",
            zeroline=False,
            range=[0, max(avg_shots, avg_goals, 1) * 1.22],
        ),
        xaxis=dict(showgrid=False),
        showlegend=False,
    )
    return fig


def create_odds_comparison_chart(summary: Dict[str, Any]) -> go.Figure:
    """Grouped bar chart comparing winning odds vs all-match average odds."""
    categories = ["Home Win", "Draw", "Away Win"]
    winning = [
        summary.get("avg_winning_home_odds", 0.0),
        summary.get("avg_winning_draw_odds", 0.0),
        summary.get("avg_winning_away_odds", 0.0),
    ]
    overall = [
        summary.get("avg_overall_home_odds", 0.0),
        summary.get("avg_overall_draw_odds", 0.0),
        summary.get("avg_overall_away_odds", 0.0),
    ]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="Winning Odds",
            x=categories,
            y=winning,
            marker_color="#4ECDC4",
            text=[f"{v:.2f}" for v in winning],
            textposition="outside",
            hovertemplate="<b>%{x}</b><br>Winning Odds: %{y:.2f}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="All-Match Avg Odds",
            x=categories,
            y=overall,
            marker_color="#6366F1",
            text=[f"{v:.2f}" for v in overall],
            textposition="outside",
            hovertemplate="<b>%{x}</b><br>Overall Avg Odds: %{y:.2f}<extra></extra>",
        )
    )

    max_val = max(winning + overall + [1.0])
    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text="Winning vs Overall Average Odds", x=0.5, xanchor="center", font=dict(size=16)),
        barmode="group",
        height=380,
        margin=dict(t=55, b=40, l=45, r=20),
        yaxis=dict(
            title="Decimal Odds",
            gridcolor="rgba(255,255,255,0.08)",
            zeroline=False,
            range=[0, max_val * 1.22],
        ),
        xaxis=dict(showgrid=False),
        legend=dict(orientation="h", yanchor="top", y=-0.12, xanchor="center", x=0.5),
    )
    return fig


def create_league_efficiency_chart(league_df: pd.DataFrame) -> go.Figure:
    """Horizontal bar chart of shot-to-goal conversion efficiency by league."""
    if league_df.empty:
        return go.Figure()

    df = league_df.sort_values("conversion_pct", ascending=True)
    fig = go.Figure(
        go.Bar(
            x=df["conversion_pct"],
            y=df["league"],
            orientation="h",
            marker=dict(
                color=df["conversion_pct"],
                colorscale="Teal",
                showscale=False,
            ),
            text=[f"{v:.1f}%" for v in df["conversion_pct"]],
            textposition="outside",
            customdata=list(zip(df["total_games"], df["avg_goals"], df["avg_shots"])),
            hovertemplate=(
                "<b>%{y}</b><br>"
                "Conversion: %{x:.1f}%<br>"
                "Avg Goals: %{customdata[1]:.2f} | Avg Shots: %{customdata[2]:.2f}<br>"
                "Matches: %{customdata[0]:,}<extra></extra>"
            ),
        )
    )

    max_pct = float(df["conversion_pct"].max()) if not df["conversion_pct"].empty else 15.0
    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text="Shot Conversion Efficiency by League", x=0.5, xanchor="center", font=dict(size=16)),
        height=max(360, len(df) * 30 + 90),
        margin=dict(t=55, b=35, l=120, r=50),
        xaxis=dict(
            title="Goals / Shots (%)",
            gridcolor="rgba(255,255,255,0.08)",
            zeroline=False,
            range=[0, max(max_pct * 1.18, 1)],
        ),
        yaxis=dict(showgrid=False),
    )
    return fig
