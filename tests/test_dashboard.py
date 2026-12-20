"""
Unit and Streamlit AppTest suite for the PokoPred Dashboard.

Covers:
- db.py: configuration resolution, SSL auto-detection, SQL filter builder,
  connection pool retry on dropped connections, and query result shaping.
- charts.py: all Plotly and MapLibre (go.Scattermap) chart builders.
- views/ & app.py: end-to-end Streamlit AppTest rendering for all 3 pages
  plus error handling when the database is unavailable.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"

import pandas as pd
import pytest
from psycopg2 import OperationalError
from streamlit.testing.v1 import AppTest

import charts
import db
from views.league_tables import _classify_zone


# =============================================================================
# FIXTURES
# =============================================================================

@pytest.fixture
def sample_predictions() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "session_id": "2026-12-20",
                "model": "RF_comp",
                "game_date": pd.Timestamp("2026-12-21"),
                "game_time": "15:00",
                "league": "Premier League",
                "home_team": "Arsenal",
                "away_team": "Chelsea",
                "prediction": "H",
                "predicted_odds": 1.85,
                "avgh": 1.85,
                "avgd": 3.50,
                "avga": 4.20,
                "confidence": 0.78,
                "draw_probability": 0.24,
                "stadium": "Emirates Stadium",
                "city": "London",
                "country": "England",
                "longitude": -0.1086,
                "latitude": 51.5549,
                "temperature_c": 11.2,
                "wind_speed_kmh": 14.5,
                "weather_description": "Cloudy",
            },
            {
                "session_id": "2026-12-20",
                "model": "RF_comp",
                "game_date": pd.Timestamp("2026-12-22"),
                "game_time": "20:00",
                "league": "La Liga",
                "home_team": "Real Madrid",
                "away_team": "Barcelona",
                "prediction": "D",
                "predicted_odds": 3.40,
                "avgh": 2.10,
                "avgd": 3.40,
                "avga": 3.20,
                "confidence": 0.62,
                "draw_probability": 0.39,
                "stadium": "Santiago Bernabeu",
                "city": "Madrid",
                "country": "Spain",
                "longitude": -3.6883,
                "latitude": 40.4530,
                "temperature_c": 15.0,
                "wind_speed_kmh": 9.0,
                "weather_description": "Clear",
            },
        ]
    )


@pytest.fixture
def sample_summary() -> dict:
    return {
        "total_games": 12500,
        "total_leagues": 13,
        "total_seasons": 6,
        "total_teams": 310,
        "home_wins": 5600,
        "draws": 3100,
        "away_wins": 3800,
        "home_pct": 44.8,
        "draw_pct": 24.8,
        "away_pct": 30.4,
        "avg_goals": 2.71,
        "avg_shots": 24.30,
        "avg_winning_home_odds": 2.12,
        "avg_winning_draw_odds": 3.45,
        "avg_winning_away_odds": 3.10,
        "avg_overall_home_odds": 2.65,
        "avg_overall_draw_odds": 3.60,
        "avg_overall_away_odds": 3.95,
    }


@pytest.fixture
def sample_efficiency() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"league": "Premier League", "total_games": 2000, "avg_goals": 2.82, "avg_shots": 25.1, "conversion_pct": 11.2},
            {"league": "Bundesliga", "total_games": 1800, "avg_goals": 3.10, "avg_shots": 26.0, "conversion_pct": 11.9},
        ]
    )


@pytest.fixture
def sample_league_table() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "team": "Arsenal", "league": "Premier League", "season": "2025-26",
                "league_rank": 1, "total_points": 72, "total_games_played": 30,
                "total_goals_scored": 65, "total_goals_conceded": 24, "goal_difference": 41,
                "last_5_games": "WWWDW", "points_per_game": 2.40, "league_size": 20,
            },
            {
                "team": "Chelsea", "league": "Premier League", "season": "2025-26",
                "league_rank": 5, "total_points": 54, "total_games_played": 30,
                "total_goals_scored": 50, "total_goals_conceded": 38, "goal_difference": 12,
                "last_5_games": "WDLWW", "points_per_game": 1.80, "league_size": 20,
            },
            {
                "team": "Everton", "league": "Premier League", "season": "2025-26",
                "league_rank": 18, "total_points": 25, "total_games_played": 30,
                "total_goals_scored": 28, "total_goals_conceded": 50, "goal_difference": -22,
                "last_5_games": "LLDLL", "points_per_game": 0.83, "league_size": 20,
            },
        ]
    )


# =============================================================================
# DB LAYER TESTS
# =============================================================================

def test_load_db_config_ssl_auto_detection(monkeypatch):
    monkeypatch.setattr(db, "_load_streamlit_secrets", lambda: {})
    monkeypatch.delenv("DB_SSLMODE", raising=False)

    monkeypatch.setenv("DB_HOST", "localhost")
    cfg_local = db.load_db_config(config_path="/nonexistent/config.json")
    assert cfg_local["sslmode"] == "prefer"

    monkeypatch.setenv("DB_HOST", "ep-cool-host.neon.tech")
    cfg_remote = db.load_db_config(config_path="/nonexistent/config.json")
    assert cfg_remote["sslmode"] == "require"


def test_build_raw_data_where_uses_any_and_binds_params():
    where_sql, params = db._build_raw_data_where(
        leagues=("Premier League", "La Liga"),
        seasons=("2025-26",),
        teams=("Arsenal",),
        date_from="2025-08-01",
        date_to="2026-05-31",
    )
    assert '"League" = ANY(%s)' in where_sql
    assert '"Season" = ANY(%s)' in where_sql
    assert '("HT" = ANY(%s) OR "AT" = ANY(%s))' in where_sql
    assert '"GameDate" >= %s' in where_sql
    assert '"GameDate" <= %s' in where_sql
    assert params == [
        ["Premier League", "La Liga"],
        ["2025-26"],
        ["Arsenal"],
        ["Arsenal"],
        "2025-08-01",
        "2026-05-31",
    ]


def test_database_pool_retries_once_on_dropped_connection():
    pool_inst = db.DatabasePool({"host": "localhost"})

    bad_cursor = MagicMock()
    bad_cursor.__enter__.return_value = bad_cursor
    bad_cursor.execute.side_effect = OperationalError("SSL connection has been closed unexpectedly")
    bad_conn = MagicMock(closed=0)
    bad_conn.cursor.return_value = bad_cursor

    good_cursor = MagicMock()
    good_cursor.__enter__.return_value = good_cursor
    good_cursor.description = [("ok",)]
    good_cursor.fetchall.return_value = [(1,)]
    good_conn = MagicMock(closed=0)
    good_conn.cursor.return_value = good_cursor

    mock_pg_pool = MagicMock(closed=False)
    mock_pg_pool.getconn.side_effect = [bad_conn, good_conn]
    pool_inst._pool = mock_pg_pool

    df = pool_inst.query_df("SELECT 1 AS ok")
    assert len(df) == 1
    assert df.iloc[0]["ok"] == 1
    assert mock_pg_pool.getconn.call_count == 2


# =============================================================================
# CHARTS & ZONE CLASSIFICATION TESTS
# =============================================================================

def test_charts_builders(sample_predictions, sample_summary, sample_efficiency):
    fig_pred = charts.create_predictions_map(sample_predictions, color_by="Prediction")
    fig_conf = charts.create_predictions_map(sample_predictions, color_by="Confidence")
    assert len(fig_pred.data) == 1
    assert len(fig_conf.data) == 1
    assert len(charts.create_predictions_map(pd.DataFrame()).data) == 0

    assert len(charts.create_results_donut(sample_summary).data) == 1
    assert len(charts.create_goals_shots_chart(sample_summary).data) == 1
    assert len(charts.create_odds_comparison_chart(sample_summary).data) == 2
    assert len(charts.create_league_efficiency_chart(sample_efficiency).data) == 1
    assert len(charts.create_league_efficiency_chart(pd.DataFrame()).data) == 0


def test_classify_zone_respects_per_league_size():
    assert _classify_zone(pd.Series({"league_rank": 1, "league_size": 20})) == "🟢 Top 4"
    assert _classify_zone(pd.Series({"league_rank": 5, "league_size": 20})) == "🟠 Europe"
    assert _classify_zone(pd.Series({"league_rank": 10, "league_size": 20})) == "⚪ Mid-Table"
    assert _classify_zone(pd.Series({"league_rank": 18, "league_size": 20})) == "🔴 Relegation"
    assert _classify_zone(pd.Series({"league_rank": 16, "league_size": 18})) == "🔴 Relegation"


# =============================================================================
# STREAMLIT APPTEST END-TO-END TESTS
# =============================================================================

def test_all_pages_render_cleanly(
    sample_predictions, sample_summary, sample_efficiency, sample_league_table
):
    team_comp = {
        "Arsenal": {"league_rank": 1, "points": 72, "goals_for": 65, "goals_against": 24, "last_5_games": "WWWDW"},
        "Chelsea": {"league_rank": 5, "points": 54, "goals_for": 50, "goals_against": 38, "last_5_games": "WDLWW"},
    }
    hist_opts = {
        "leagues": ["Premier League", "Bundesliga"],
        "seasons": ["2025-26"],
        "teams": ["Arsenal", "Chelsea"],
        "min_date": datetime.date(2019, 1, 1),
        "max_date": datetime.date(2026, 12, 20),
    }
    lt_opts = {
        "leagues": ["Premier League"],
        "seasons": ["2025-26"],
        "teams": ["Arsenal", "Chelsea", "Everton"],
    }

    with patch.object(db, "check_connection", return_value=(True, None)), \
         patch.object(db, "get_available_sessions", return_value=["2026-12-20"]), \
         patch.object(db, "get_enhanced_predictions", return_value=sample_predictions), \
         patch.object(db, "get_team_comparison", return_value=team_comp), \
         patch.object(db, "get_historical_filter_options", return_value=hist_opts), \
         patch.object(db, "get_historical_summary", return_value=sample_summary), \
         patch.object(db, "get_league_efficiency_analytics", return_value=sample_efficiency), \
         patch.object(db, "get_league_table_filter_options", return_value=lt_opts), \
         patch.object(db, "get_league_table", return_value=sample_league_table):

        # Predictions page
        at_pred = AppTest.from_string("import views.predictions as p; p.render()")
        at_pred.run(timeout=15)
        assert not at_pred.exception
        assert not at_pred.error
        assert len(at_pred.metric) == 4
        assert len(at_pred.dataframe) == 1

        # Analytics page
        at_ana = AppTest.from_string("import views.analytics as p; p.render()")
        at_ana.run(timeout=15)
        assert not at_ana.exception
        assert not at_ana.error
        assert len(at_ana.metric) == 4
        assert len(at_ana.dataframe) == 1

        # League tables page
        at_lt = AppTest.from_string("import views.league_tables as p; p.render()")
        at_lt.run(timeout=15)
        assert not at_lt.exception
        assert not at_lt.error
        assert len(at_lt.metric) == 3
        assert len(at_lt.dataframe) == 1

        # Main navigation app
        at_app = AppTest.from_file(APP_PATH)
        at_app.run(timeout=15)
        assert not at_app.exception
        assert not at_app.error


def test_app_handles_db_connection_failure_gracefully():
    with patch.object(db, "check_connection", return_value=(False, "connection refused")):
        at_app = AppTest.from_file(APP_PATH)
        at_app.run(timeout=15)
        assert not at_app.exception
        assert len(at_app.error) >= 1
