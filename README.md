# PokoPred — Football Predictions Dashboard

A modern multi-page Streamlit application for exploring PokoPred football match predictions, geospatial match maps, historical analytics, and league standings backed by PostgreSQL (local or Neon).

- **Repository:** https://github.com/DantesRevengeReloaded/streamlit_pokopred

## Pages

1. **🎯 Predictions & Map** — Browse the latest (or historical) prediction sessions with interactive table row selection and MapLibre (`go.Scattermap`) pin clicks that open a full Match Inspector (team form & standings comparison, stadium/venue, weather forecast, and model prediction details).
2. **📈 Historical Analytics** — Single-pass SQL analytics over `model_raw_data` covering match outcome splits, average goals & shots per match (with shot-conversion rate), winning vs. overall average odds, and per-league scoring efficiency.
3. **🏆 League Tables** — Standings explorer over `team_statistics` with season/league/team filters, accurate per-league zone classification (Top 4, Europe, Mid-Table, Relegation), points per game, and CSV export.

## Architecture

```
.
├── .streamlit/
│   └── config.toml        # Native dark theme configuration
├── app.py                 # Main entrypoint using st.navigation
├── main.py                # Thin compatibility wrapper for Streamlit Cloud
├── db.py                  # Pooled PostgreSQL layer with stale-connection recovery
├── charts.py              # Plotly & MapLibre (Scattermap) visualization builders
├── views/
│   ├── predictions.py     # Predictions table, interactive map & match inspector
│   ├── analytics.py       # Historical KPIs, charts & league efficiency
│   └── league_tables.py   # League standings viewer
└── requirements.txt
```

## Running Locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

### Database Configuration

Credentials are loaded in priority order:
1. Streamlit secrets (`.streamlit/secrets.toml` or Streamlit Cloud Secrets)
2. Environment variables / `.env` (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, optional `DB_SSLMODE`)
3. Optional fallback `../config.json`

SSL mode defaults to `prefer` for `localhost` / `127.0.0.1` and `require` for remote hosts (such as Neon).

## Running Tests

```bash
pytest -v
```
