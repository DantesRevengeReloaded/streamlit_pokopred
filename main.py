"""
Cloud entry point wrapper for Streamlit Cloud deployments pointing to main.py.
Delegates directly to app.run().
"""

from app import run

run()
