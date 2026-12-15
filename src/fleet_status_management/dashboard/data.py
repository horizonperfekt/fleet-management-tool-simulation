"""Read the warehouse for the dashboard. Only reads: every number is worked out in dbt."""

from pathlib import Path

import altair as alt
import duckdb
import pandas as pd
import streamlit as st
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[3]
WAREHOUSE = PROJECT_ROOT / "data" / "warehouse.duckdb"
BLUE = "#257de0"
DATE, DATE_TIME = "D MMM YYYY", "D MMM YYYY, HH:mm"


@st.cache_data
def _query(sql: str, params: tuple, built_at: float) -> pd.DataFrame:
    # built_at is the file's change time: a new dbt build gives a new value, so the cache is skipped.
    # The connection is closed straight away, because an open one would block dbt build.
    with duckdb.connect(str(WAREHOUSE), read_only=True) as con:
        return con.execute(sql, list(params)).df()


def query(sql: str, *params: str) -> pd.DataFrame:
    return _query(sql, params, WAREHOUSE.stat().st_mtime)


def fleet_status() -> pd.DataFrame:
    return query("select * from fleet_status order by priority_rank, set_id")


def dbt_vars() -> dict:
    """The settings dbt used (priority points, length of 'recent')."""
    return yaml.safe_load((PROJECT_ROOT / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]


def bar_chart(df: pd.DataFrame, x: alt.X, y: alt.Y, tooltip: list, label: str, vertical: bool = False):
    """Plain one-colour bars. Each bar ends in its value, so the value axis can be left out."""
    base = alt.Chart(df).encode(x=x, y=y, tooltip=tooltip)
    bars = base.mark_bar(color=BLUE, cornerRadiusEnd=4, size=24 if vertical else 14)
    text = base.mark_text(color="#808080", dx=0 if vertical else 10, dy=-8 if vertical else 0).encode(text=label)
    return bars + text
