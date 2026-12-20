"""
Streamlit Cloud entry point wrapper.
Delegates directly to app.run() so deployments pointing to launch.py continue working cleanly.
"""

from app import run

run()
