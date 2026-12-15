"""The fleet dashboard: three pages on top of the warehouse.

  overview.py    the daily priority list and the state of the whole fleet
  set_detail.py  everything about one set
  assistant.py   type a report and see what the intake assistant makes of it

Run:  uv run streamlit run src/fleet_status_management/dashboard/app.py
If data/warehouse.duckdb is missing (a fresh copy, or the online version), the app runs dbt build
first. The assistant page also needs the API key: in .env, or in the app's Secrets when online.
"""

import sys
from pathlib import Path

import streamlit as st

# use the code in this folder, also when the project itself isn't installed (online)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fleet_status_management.dashboard.data import build_warehouse

st.set_page_config(page_title="Fleet status", page_icon=":material/train:", layout="wide")

page = st.navigation([
    st.Page("overview.py", title="Fleet overview", icon=":material/format_list_numbered:", default=True),
    st.Page("set_detail.py", title="Set detail", icon=":material/train:"),
    st.Page("assistant.py", title="Try the assistant", icon=":material/edit_note:"),
])
st.sidebar.caption("All data is synthetic")

try:
    build_warehouse()
except RuntimeError as e:
    st.error("Building the warehouse failed. Run `uv run dbt build` in the `dbt` folder to see why.")
    st.code(str(e))
    st.stop()
page.run()
