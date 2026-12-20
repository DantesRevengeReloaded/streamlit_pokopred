"""
PostgreSQL database layer for the PokoPred Dashboard.

Features:
- Threaded connection pooling via psycopg2.pool (cached with @st.cache_resource)
- Automatic stale-connection recovery (handles Neon Postgres auto-suspend)
- Smart SSL mode selection (prefer for localhost, require for remote hosts)
- Clean, parameterized, deduplicated SQL queries returning typed DataFrames
- Zero Streamlit UI side effects inside data-fetching functions
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from datetime import date
from typing import Any, Dict, Generator, List, Optional, Sequence

import pandas as pd
import psycopg2
from psycopg2 import InterfaceError, OperationalError, pool
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# Valid numeric regex for text-typed numeric columns in model_raw_data
_NUM_REGEX = r"^[0-9]+(\.[0-9]+)?$"


class DatabaseError(RuntimeError):
    """Raised when a database connection or query fails."""


# =============================================================================
# CONFIGURATION & CONNECTION POOL
# =============================================================================

def _load_streamlit_secrets() -> Dict[str, Any]:
    """Read database credentials from st.secrets if available."""
    try:
        secrets_obj = getattr(st, "secrets", None)
        if not secrets_obj:
            return {}

        def _to_dict(val: Any) -> Dict[str, Any]:
            try:
                return dict(val)
            except Exception:
                return {}

        root = _to_dict(secrets_obj)
        for section in (_to_dict(root.get("database", {})), root):
            if not section:
                continue
            candidate = {
                "host": section.get("DB_HOST") or section.get("host"),
                "port": section.get("DB_PORT") or section.get("port"),
                "database": section.get("DB_NAME") or section.get("database"),
                "user": section.get("DB_USER") or section.get("user"),
                "password": section.get("DB_PASSWORD") or section.get("password"),
                "sslmode": section.get("DB_SSLMODE") or section.get("sslmode"),
            }
            if any(candidate.values()):
                return candidate
    except Exception as exc:
        logger.debug("Streamlit secrets unavailable: %s", exc)
    return {}


def load_db_config(config_path: str = "../config.json") -> Dict[str, Any]:
    """
    Resolve database connection parameters with precedence:
    1. Streamlit secrets (.streamlit/secrets.toml or Streamlit Cloud)
    2. Environment variables / .env
    3. Fallback config.json (if present)
    """
    cfg: Dict[str, Any] = {
        "host": None,
        "port": None,
        "database": None,
        "user": None,
        "password": None,
        "sslmode": None,
    }

    def _merge(source: Dict[str, Any]) -> None:
        for key in cfg:
            val = source.get(key)
            if val in (None, "") or cfg[key] is not None:
                continue
            if key == "port":
                try:
                    cfg[key] = int(val)
                except (TypeError, ValueError):
                    continue
            else:
                cfg[key] = val

    # Highest priority: Streamlit secrets
    _merge(_load_streamlit_secrets())

    # Second: environment variables / .env
    _merge({
        "host": os.getenv("DB_HOST"),
        "port": os.getenv("DB_PORT"),
        "database": os.getenv("DB_NAME"),
        "user": os.getenv("DB_USER"),
        "password": os.getenv("DB_PASSWORD"),
        "sslmode": os.getenv("DB_SSLMODE"),
    })

    # Third: optional config.json
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as fh:
                file_cfg = json.load(fh).get("database", {})
            _merge(file_cfg)
        except Exception as exc:
            logger.debug("Could not read %s: %s", config_path, exc)

    cfg["host"] = cfg["host"] or "localhost"
    cfg["port"] = cfg["port"] or 5432

    # Auto-select SSL mode: local Postgres often has SSL disabled, while Neon/cloud requires it
    if not cfg["sslmode"]:
        is_local = str(cfg["host"]).lower() in ("localhost", "127.0.0.1", "::1")
        cfg["sslmode"] = "prefer" if is_local else "require"

    cfg["connect_timeout"] = 10
    return cfg


class DatabasePool:
    """Thread-safe PostgreSQL connection pool with automatic stale-connection recovery."""

    def __init__(self, params: Dict[str, Any], minconn: int = 1, maxconn: int = 8):
        self.params = params
        self.minconn = minconn
        self.maxconn = maxconn
        self._pool: Optional[pool.ThreadedConnectionPool] = None

    def _ensure_pool(self) -> pool.ThreadedConnectionPool:
        if self._pool is None or self._pool.closed:
            self._pool = pool.ThreadedConnectionPool(
                self.minconn,
                self.maxconn,
                **self.params,
            )
        return self._pool

    @contextmanager
    def connection(self) -> Generator[Any, None, None]:
        """Borrow a healthy connection from the pool and return/discard it safely."""
        db_pool = self._ensure_pool()
        conn = db_pool.getconn()
        broken = False
        try:
            if conn.closed:
                db_pool.putconn(conn, close=True)
                conn = db_pool.getconn()
            conn.autocommit = True
            yield conn
        except (OperationalError, InterfaceError):
            broken = True
            raise
        finally:
            try:
                db_pool.putconn(conn, close=broken or bool(conn.closed))
            except Exception:
                pass

    def query_df(self, sql: str, params: Optional[Sequence[Any]] = None) -> pd.DataFrame:
        """
        Execute a read-only SQL query and return a DataFrame.
        Retries once automatically if a pooled connection was dropped (e.g. Neon idle timeout).
        """
        last_exc: Optional[Exception] = None
        for attempt in range(2):
            try:
                with self.connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute(sql, params)
                        if cur.description is None:
                            return pd.DataFrame()
                        columns = [desc[0] for desc in cur.description]
                        rows = cur.fetchall()
                        return pd.DataFrame(rows, columns=columns)
            except (OperationalError, InterfaceError) as exc:
                last_exc = exc
                logger.warning("Database connection dropped (attempt %d/2): %s", attempt + 1, exc)
                if attempt == 0:
                    continue
            except Exception as exc:
                logger.error("Query execution failed: %s", exc)
                raise DatabaseError(f"Query failed: {exc}") from exc

        raise DatabaseError(f"Database connection failed: {last_exc}") from last_exc


@st.cache_resource(show_spinner=False)
def get_db_pool() -> DatabasePool:
    """Return a cached DatabasePool shared across sessions."""
    return DatabasePool(load_db_config())


@st.cache_data(ttl=60, show_spinner=False)
def check_connection() -> tuple[bool, Optional[str]]:
    """
    Cached health check for the database connection.
    Returns (is_connected, error_message).
    """
    try:
        df = get_db_pool().query_df("SELECT 1 AS ok")
        return (not df.empty, None)
    except Exception as exc:
        return (False, str(exc))


# =============================================================================
# PREDICTIONS & MATCH DETAILS QUERIES
# =============================================================================

@st.cache_data(ttl=300, show_spinner=False)
def get_available_sessions(limit: int = 20) -> List[str]:
    """Return recent distinct prediction session IDs ordered newest first."""
    sql = """
    SELECT session_id
    FROM enhanced_predictions
    WHERE session_id IS NOT NULL
    GROUP BY session_id
    ORDER BY MAX(game_date) DESC, session_id DESC
    LIMIT %s
    """
    df = get_db_pool().query_df(sql, (limit,))
    return df["session_id"].tolist() if not df.empty else []


@st.cache_data(ttl=300, show_spinner=False)
def get_enhanced_predictions(
    session_id: Optional[str] = None,
    last_session_only: bool = True,
) -> pd.DataFrame:
    """
    Fetch enhanced predictions joined with deduplicated stadium coordinates and weather.

    Returns properly typed numeric/date columns (formatting happens in the UI layer).
    """
    where_clause = ""
    params: Optional[tuple[Any, ...]] = None

    if session_id:
        where_clause = "WHERE ep.session_id = %s"
        params = (session_id,)
    elif last_session_only:
        where_clause = """
        WHERE ep.session_id = (
            SELECT session_id
            FROM enhanced_predictions
            WHERE session_id IS NOT NULL
            GROUP BY session_id
            ORDER BY MAX(game_date) DESC, session_id DESC
            LIMIT 1
        )
        """

    sql = f"""
    WITH dedup_teams AS (
        SELECT DISTINCT ON (team)
            team,
            stadium,
            city,
            country,
            longitude,
            latitude
        FROM teams_general_info
        ORDER BY team, (latitude IS NULL OR longitude IS NULL) ASC
    ),
    dedup_weather AS (
        SELECT DISTINCT ON (home_team, match_date)
            home_team,
            match_date,
            temperature_2m,
            wind_speed_10m,
            weather_description
        FROM match_weather_data
        ORDER BY home_team, match_date, (temperature_2m IS NULL) ASC
    )
    SELECT
        ep.session_id,
        ep.model,
        ep.game_date,
        ep.game_time,
        ep.league,
        ep.home_team,
        ep.away_team,
        ep.predicted_result_with_draws AS prediction,
        CASE ep.predicted_result_with_draws
            WHEN 'H' THEN ep.avgh
            WHEN 'D' THEN ep.avgd
            WHEN 'A' THEN ep.avga
            ELSE NULL
        END AS predicted_odds,
        ep.avgh,
        ep.avgd,
        ep.avga,
        ep.ha_confidence AS confidence,
        ep.draw_probability,
        COALESCE(tgi.stadium, 'Unknown') AS stadium,
        COALESCE(tgi.city, 'Unknown') AS city,
        tgi.country,
        tgi.longitude,
        tgi.latitude,
        mwd.temperature_2m AS temperature_c,
        mwd.wind_speed_10m AS wind_speed_kmh,
        COALESCE(mwd.weather_description, 'N/A') AS weather_description
    FROM enhanced_predictions ep
    LEFT JOIN dedup_teams tgi
        ON ep.home_team = tgi.team
    LEFT JOIN dedup_weather mwd
        ON ep.home_team = mwd.home_team
       AND ep.game_date = mwd.match_date
    {where_clause}
    ORDER BY ep.game_date ASC, ep.game_time ASC, ep.league ASC, ep.home_team ASC
    """

    df = get_db_pool().query_df(sql, params)
    if df.empty:
        return df

    # Ensure clean dtypes for Streamlit column_config & Plotly
    df["game_date"] = pd.to_datetime(df["game_date"], errors="coerce")
    numeric_cols = [
        "predicted_odds", "avgh", "avgd", "avga",
        "confidence", "draw_probability",
        "longitude", "latitude", "temperature_c", "wind_speed_kmh",
    ]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    return df


@st.cache_data(ttl=1800, show_spinner=False)
def get_team_comparison(
    home_team: str,
    away_team: str,
    league: Optional[str] = None,
    season: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Fetch latest standings/form comparison for a home and away team in a single query.
    Prefers matching league when provided, falling back to each team's latest season row.
    """
    conditions = ["team = ANY(%s)"]
    params: List[Any] = [[home_team, away_team]]

    if league:
        conditions.append("league = %s")
        params.append(league)
    if season:
        conditions.append("season = %s")
        params.append(season)

    where_sql = " AND ".join(conditions)
    sql = f"""
    SELECT DISTINCT ON (team)
        team,
        league,
        season,
        league_rank,
        total_points,
        total_games_played,
        total_goals_scored,
        total_goals_conceded,
        last_5_games
    FROM team_statistics
    WHERE {where_sql}
    ORDER BY team, season DESC
    """

    df = get_db_pool().query_df(sql, tuple(params))

    # If league filter yielded missing teams (e.g. cup/name mismatch), retry without league filter
    if league and (df.empty or len(df) < 2):
        fallback_sql = """
        SELECT DISTINCT ON (team)
            team,
            league,
            season,
            league_rank,
            total_points,
            total_games_played,
            total_goals_scored,
            total_goals_conceded,
            last_5_games
        FROM team_statistics
        WHERE team = ANY(%s)
        ORDER BY team, season DESC
        """
        df = get_db_pool().query_df(fallback_sql, ([home_team, away_team],))

    default_entry = {
        "season": "N/A",
        "league_rank": "N/A",
        "points": "N/A",
        "games_played": "N/A",
        "goals_for": "N/A",
        "goals_against": "N/A",
        "last_5_games": "N/A",
    }

    stats: Dict[str, Dict[str, Any]] = {
        home_team: default_entry.copy(),
        away_team: default_entry.copy(),
    }

    for _, row in df.iterrows():
        stats[row["team"]] = {
            "season": str(row["season"]) if pd.notnull(row["season"]) else "N/A",
            "league_rank": int(row["league_rank"]) if pd.notnull(row["league_rank"]) else "N/A",
            "points": int(row["total_points"]) if pd.notnull(row["total_points"]) else "N/A",
            "games_played": int(row["total_games_played"]) if pd.notnull(row["total_games_played"]) else "N/A",
            "goals_for": int(row["total_goals_scored"]) if pd.notnull(row["total_goals_scored"]) else "N/A",
            "goals_against": int(row["total_goals_conceded"]) if pd.notnull(row["total_goals_conceded"]) else "N/A",
            "last_5_games": str(row["last_5_games"]) if pd.notnull(row["last_5_games"]) else "N/A",
        }

    return stats


# =============================================================================
# HISTORICAL ANALYTICS QUERIES (model_raw_data)
# =============================================================================

def _build_raw_data_where(
    leagues: Optional[Sequence[str]] = None,
    seasons: Optional[Sequence[str]] = None,
    teams: Optional[Sequence[str]] = None,
    date_from: Optional[date | str] = None,
    date_to: Optional[date | str] = None,
) -> tuple[str, List[Any]]:
    """Build parameterized WHERE conditions for model_raw_data using Postgres ANY(%s)."""
    conditions = ['"RESULT" IN (\'H\', \'D\', \'A\')']
    params: List[Any] = []

    if leagues:
        conditions.append('"League" = ANY(%s)')
        params.append(list(leagues))
    if seasons:
        conditions.append('"Season" = ANY(%s)')
        params.append(list(seasons))
    if teams:
        team_list = list(teams)
        conditions.append('("HT" = ANY(%s) OR "AT" = ANY(%s))')
        params.extend([team_list, team_list])
    if date_from:
        conditions.append('"GameDate" >= %s')
        params.append(str(date_from))
    if date_to:
        conditions.append('"GameDate" <= %s')
        params.append(str(date_to))

    return " AND ".join(conditions), params


@st.cache_data(ttl=1800, show_spinner=False)
def get_historical_filter_options() -> Dict[str, Any]:
    """Load available leagues, seasons, teams, and date bounds from model_raw_data."""
    pool_db = get_db_pool()

    leagues_df = pool_db.query_df(
        'SELECT DISTINCT "League" AS val FROM model_raw_data '
        'WHERE "League" IS NOT NULL AND "RESULT" IN (\'H\', \'D\', \'A\') '
        'ORDER BY "League"'
    )
    seasons_df = pool_db.query_df(
        'SELECT DISTINCT "Season" AS val FROM model_raw_data '
        'WHERE "Season" IS NOT NULL AND "RESULT" IN (\'H\', \'D\', \'A\') '
        'ORDER BY "Season" DESC'
    )
    teams_df = pool_db.query_df(
        """
        SELECT team AS val FROM (
            SELECT "HT" AS team FROM model_raw_data WHERE "HT" IS NOT NULL AND "RESULT" IN ('H', 'D', 'A')
            UNION
            SELECT "AT" AS team FROM model_raw_data WHERE "AT" IS NOT NULL AND "RESULT" IN ('H', 'D', 'A')
        ) t
        ORDER BY team
        """
    )
    dates_df = pool_db.query_df(
        'SELECT MIN("GameDate") AS min_date, MAX("GameDate") AS max_date '
        'FROM model_raw_data WHERE "RESULT" IN (\'H\', \'D\', \'A\')'
    )

    min_date = date(2019, 1, 1)
    max_date = date.today()
    if not dates_df.empty:
        raw_min = pd.to_datetime(dates_df.iloc[0]["min_date"], errors="coerce")
        raw_max = pd.to_datetime(dates_df.iloc[0]["max_date"], errors="coerce")
        if pd.notnull(raw_min):
            min_date = raw_min.date()
        if pd.notnull(raw_max):
            max_date = raw_max.date()

    return {
        "leagues": leagues_df["val"].tolist() if not leagues_df.empty else [],
        "seasons": seasons_df["val"].tolist() if not seasons_df.empty else [],
        "teams": teams_df["val"].tolist() if not teams_df.empty else [],
        "min_date": min_date,
        "max_date": max_date,
    }


@st.cache_data(ttl=600, show_spinner=False)
def get_historical_summary(
    leagues: Optional[tuple[str, ...]] = None,
    seasons: Optional[tuple[str, ...]] = None,
    teams: Optional[tuple[str, ...]] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Single-query summary of model_raw_data: KPI counts, H/D/A distribution,
    average goals, average shots (ignoring missing/invalid rows instead of coercing to 0),
    and winning vs overall odds.
    """
    where_sql, params = _build_raw_data_where(leagues, seasons, teams, date_from, date_to)

    sql = f"""
    WITH filtered AS (
        SELECT
            "League",
            "Season",
            "HT",
            "AT",
            "RESULT",
            "HT_Score",
            "AT_Score",
            CASE WHEN "HT_Shots"::TEXT ~ '{_NUM_REGEX}' THEN "HT_Shots"::NUMERIC ELSE NULL END AS ht_shots,
            CASE WHEN "AT_Shots"::TEXT ~ '{_NUM_REGEX}' THEN "AT_Shots"::NUMERIC ELSE NULL END AS at_shots,
            CASE WHEN "AvgH"::TEXT ~ '{_NUM_REGEX}' THEN "AvgH"::NUMERIC ELSE NULL END AS avg_h,
            CASE WHEN "AvgD"::TEXT ~ '{_NUM_REGEX}' THEN "AvgD"::NUMERIC ELSE NULL END AS avg_d,
            CASE WHEN "AvgA"::TEXT ~ '{_NUM_REGEX}' THEN "AvgA"::NUMERIC ELSE NULL END AS avg_a
        FROM model_raw_data
        WHERE {where_sql}
    ),
    unique_teams AS (
        SELECT COUNT(*) AS total_teams FROM (
            SELECT "HT" AS team FROM filtered WHERE "HT" IS NOT NULL
            UNION
            SELECT "AT" AS team FROM filtered WHERE "AT" IS NOT NULL
        ) t
    )
    SELECT
        COUNT(*) AS total_games,
        COUNT(DISTINCT "League") AS total_leagues,
        COUNT(DISTINCT "Season") AS total_seasons,
        (SELECT total_teams FROM unique_teams) AS total_teams,
        COUNT(*) FILTER (WHERE "RESULT" = 'H') AS home_wins,
        COUNT(*) FILTER (WHERE "RESULT" = 'D') AS draws,
        COUNT(*) FILTER (WHERE "RESULT" = 'A') AS away_wins,
        AVG("HT_Score" + "AT_Score") AS avg_goals,
        AVG(CASE WHEN ht_shots IS NOT NULL AND at_shots IS NOT NULL THEN ht_shots + at_shots ELSE NULL END) AS avg_shots,
        AVG(avg_h) FILTER (WHERE "RESULT" = 'H') AS avg_winning_home_odds,
        AVG(avg_d) FILTER (WHERE "RESULT" = 'D') AS avg_winning_draw_odds,
        AVG(avg_a) FILTER (WHERE "RESULT" = 'A') AS avg_winning_away_odds,
        AVG(avg_h) AS avg_overall_home_odds,
        AVG(avg_d) AS avg_overall_draw_odds,
        AVG(avg_a) AS avg_overall_away_odds
    FROM filtered
    """

    df = get_db_pool().query_df(sql, tuple(params) if params else None)
    if df.empty or int(df.iloc[0]["total_games"] or 0) == 0:
        return {
            "total_games": 0, "total_leagues": 0, "total_seasons": 0, "total_teams": 0,
            "home_wins": 0, "draws": 0, "away_wins": 0,
            "home_pct": 0.0, "draw_pct": 0.0, "away_pct": 0.0,
            "avg_goals": 0.0, "avg_shots": 0.0,
            "avg_winning_home_odds": 0.0, "avg_winning_draw_odds": 0.0, "avg_winning_away_odds": 0.0,
            "avg_overall_home_odds": 0.0, "avg_overall_draw_odds": 0.0, "avg_overall_away_odds": 0.0,
        }

    row = df.iloc[0]
    total = int(row["total_games"])

    def _f(val: Any, digits: int = 2) -> float:
        return round(float(val), digits) if pd.notnull(val) else 0.0

    home_wins = int(row["home_wins"])
    draws = int(row["draws"])
    away_wins = int(row["away_wins"])

    return {
        "total_games": total,
        "total_leagues": int(row["total_leagues"] or 0),
        "total_seasons": int(row["total_seasons"] or 0),
        "total_teams": int(row["total_teams"] or 0),
        "home_wins": home_wins,
        "draws": draws,
        "away_wins": away_wins,
        "home_pct": round(home_wins / total * 100, 1),
        "draw_pct": round(draws / total * 100, 1),
        "away_pct": round(away_wins / total * 100, 1),
        "avg_goals": _f(row["avg_goals"], 2),
        "avg_shots": _f(row["avg_shots"], 2),
        "avg_winning_home_odds": _f(row["avg_winning_home_odds"], 2),
        "avg_winning_draw_odds": _f(row["avg_winning_draw_odds"], 2),
        "avg_winning_away_odds": _f(row["avg_winning_away_odds"], 2),
        "avg_overall_home_odds": _f(row["avg_overall_home_odds"], 2),
        "avg_overall_draw_odds": _f(row["avg_overall_draw_odds"], 2),
        "avg_overall_away_odds": _f(row["avg_overall_away_odds"], 2),
    }


@st.cache_data(ttl=600, show_spinner=False)
def get_league_efficiency_analytics(
    leagues: Optional[tuple[str, ...]] = None,
    seasons: Optional[tuple[str, ...]] = None,
    teams: Optional[tuple[str, ...]] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> pd.DataFrame:
    """Goals, shots, and shot-conversion efficiency per league from model_raw_data."""
    where_sql, params = _build_raw_data_where(leagues, seasons, teams, date_from, date_to)

    sql = f"""
    WITH per_match AS (
        SELECT
            "League" AS league,
            ("HT_Score" + "AT_Score")::NUMERIC AS goals,
            CASE
                WHEN "HT_Shots"::TEXT ~ '{_NUM_REGEX}' AND "AT_Shots"::TEXT ~ '{_NUM_REGEX}'
                THEN "HT_Shots"::NUMERIC + "AT_Shots"::NUMERIC
                ELSE NULL
            END AS shots
        FROM model_raw_data
        WHERE {where_sql} AND "League" IS NOT NULL
    )
    SELECT
        league,
        COUNT(*) AS total_games,
        ROUND(AVG(goals), 2) AS avg_goals,
        ROUND(AVG(shots), 2) AS avg_shots,
        CASE
            WHEN AVG(shots) > 0 THEN ROUND((AVG(goals) / AVG(shots)) * 100, 1)
            ELSE 0
        END AS conversion_pct
    FROM per_match
    GROUP BY league
    ORDER BY conversion_pct DESC, avg_goals DESC
    """

    df = get_db_pool().query_df(sql, tuple(params) if params else None)
    for col in ("avg_goals", "avg_shots", "conversion_pct"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


# =============================================================================
# LEAGUE TABLE QUERIES (team_statistics)
# =============================================================================

@st.cache_data(ttl=600, show_spinner=False)
def get_league_table_filter_options() -> Dict[str, List[str]]:
    """Return all distinct leagues, seasons, and teams from team_statistics."""
    pool_db = get_db_pool()
    leagues_df = pool_db.query_df(
        "SELECT DISTINCT league AS val FROM team_statistics WHERE league IS NOT NULL ORDER BY league"
    )
    seasons_df = pool_db.query_df(
        "SELECT DISTINCT season AS val FROM team_statistics WHERE season IS NOT NULL ORDER BY season DESC"
    )
    teams_df = pool_db.query_df(
        "SELECT DISTINCT team AS val FROM team_statistics WHERE team IS NOT NULL ORDER BY team"
    )
    return {
        "leagues": leagues_df["val"].tolist() if not leagues_df.empty else [],
        "seasons": seasons_df["val"].tolist() if not seasons_df.empty else [],
        "teams": teams_df["val"].tolist() if not teams_df.empty else [],
    }


@st.cache_data(ttl=300, show_spinner=False)
def get_league_table(
    leagues: Optional[tuple[str, ...]] = None,
    seasons: Optional[tuple[str, ...]] = None,
    teams: Optional[tuple[str, ...]] = None,
) -> pd.DataFrame:
    """
    Fetch league standings with per-(league, season) team count so rank zones
    stay accurate even when viewing multiple leagues or seasons at once.
    """
    conditions = ["1=1"]
    params: List[Any] = []

    if leagues:
        conditions.append("league = ANY(%s)")
        params.append(list(leagues))
    if seasons:
        conditions.append("season = ANY(%s)")
        params.append(list(seasons))
    if teams:
        conditions.append("team = ANY(%s)")
        params.append(list(teams))

    where_sql = " AND ".join(conditions)
    sql = f"""
    WITH ranked AS (
        SELECT
            team,
            league,
            season,
            league_rank,
            total_points,
            total_games_played,
            total_goals_scored,
            total_goals_conceded,
            (total_goals_scored - total_goals_conceded) AS goal_difference,
            last_5_games,
            CASE
                WHEN total_games_played > 0
                THEN ROUND(total_points::NUMERIC / total_games_played, 2)
                ELSE 0
            END AS points_per_game,
            MAX(league_rank) OVER (PARTITION BY league, season) AS league_size
        FROM team_statistics
    )
    SELECT *
    FROM ranked
    WHERE {where_sql}
    ORDER BY season DESC, league ASC, league_rank ASC
    """

    df = get_db_pool().query_df(sql, tuple(params) if params else None)
    if not df.empty and "points_per_game" in df.columns:
        df["points_per_game"] = pd.to_numeric(df["points_per_game"], errors="coerce")
    return df
