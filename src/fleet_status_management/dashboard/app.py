"""The fleet dashboard: three pages on top of the warehouse.

  overview.py    the daily priority list and the state of the whole fleet
  set_detail.py  everything about one set
  assistant.py   type a report and see what the intake assistant makes of it

Run:  uv run streamlit run src/fleet_status_management/dashboard/app.py
Needs data/warehouse.duckdb (dbt build). The assistant page also needs the API key in .env.
"""

import streamlit as st

from fleet_status_management.dashboard.data import WAREHOUSE

st.set_page_config(page_title="Fleet status", page_icon=":material/train:", layout="wide")

page = st.navigation([
    st.Page("overview.py", title="Fleet overview", icon=":material/format_list_numbered:", default=True),
    st.Page("set_detail.py", title="Set detail", icon=":material/train:"),
    st.Page("assistant.py", title="Try the assistant", icon=":material/edit_note:"),
])
st.sidebar.caption("All data is synthetic")

if not WAREHOUSE.exists():
    st.error("There is no warehouse yet. Run `uv run dbt build` in the `dbt` folder first.")
    st.stop()
page.run()
