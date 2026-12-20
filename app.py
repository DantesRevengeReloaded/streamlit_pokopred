"""
PokoPred Dashboard — Modern Streamlit multi-page application using st.navigation.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

import db
from views import analytics, league_tables, predictions

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
LOGO_PATH = str(ASSETS_DIR / "pokopred_logo.svg")
EMBLEM_SVG_PATH = str(ASSETS_DIR / "pokopred_emblem.svg")
EMBLEM_PNG_PATH = str(ASSETS_DIR / "pokopred_emblem.png")


def run() -> None:
    """Configure page, verify DB connectivity, and run st.navigation."""
    st.set_page_config(
        page_title="PokoPred Dashboard",
        page_icon=EMBLEM_PNG_PATH,
        layout="wide",
        initial_sidebar_state="expanded",
    )

    st.logo(LOGO_PATH, icon_image=EMBLEM_SVG_PATH, size="large")

    # Sidebar status & refresh controls
    with st.sidebar:
        st.caption("Football Match Predictions & Analytics")

        is_ok, err_msg = db.check_connection()
        if is_ok:
            st.success("Database connected", icon="✅")
        else:
            st.error("Database connection failed", icon="❌")
            if err_msg:
                with st.expander("Connection details"):
                    st.code(err_msg)

        if st.button("🔄 Refresh Data", width="stretch"):
            st.cache_data.clear()
            st.rerun()

        st.divider()

    if not is_ok:
        st.error("Unable to connect to PostgreSQL. Check `.streamlit/secrets.toml` or environment variables.")
        st.stop()

    pages = [
        st.Page(predictions.render, title="Predictions & Map", icon="🎯", url_path="predictions", default=True),
        st.Page(analytics.render, title="Historical Analytics", icon="📈", url_path="analytics"),
        st.Page(league_tables.render, title="League Tables", icon="🏆", url_path="league-tables"),
    ]

    nav = st.navigation(pages)
    nav.run()


if __name__ == "__main__":
    run()
