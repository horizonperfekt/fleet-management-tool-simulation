"""Page 1: which sets need work first, and how the whole fleet is doing."""

import altair as alt
import pandas as pd
import streamlit as st

from fleet_status_management.dashboard.data import DATE, bar_chart, dbt_vars, fleet_status

fleet = fleet_status()
settings = dbt_vars()
recent_days = settings["recent_days"]
as_of = fleet["as_of"].iloc[0]

st.title("Fleet overview")
st.caption(f"Status last updated on {as_of:%d %B %Y}")

urgent = (fleet["open_breakdown_critical_faults"] > 0) | (fleet["open_severe_faults"] > 0) | (fleet["overdue_exams"] > 0)
tiles = st.columns(4)
tiles[0].metric("Sets with an urgent problem", f"{urgent.sum()} of {len(fleet)}", border=True,
                help="An overdue exam, or an open fault that is severe or could stop the train.")
tiles[1].metric("Overdue exams", int(fleet["overdue_exams"].sum()), border=True)
tiles[2].metric("Open faults", int(fleet["open_faults"].sum()), border=True)
tiles[3].metric("Sets with nothing outstanding", int((fleet["priority_score"] == 0).sum()), border=True)

st.subheader("Priority list")
st.caption("Most urgent first - Tick a row to see the set details")
table = st.dataframe(
    fleet,
    column_order=["priority_rank", "set_id", "priority_score", "priority_reason", "next_exam_type", "next_exam_due",
                  "latest_cleaning_score"],
    column_config={
        "priority_rank": st.column_config.NumberColumn("Rank", width=60),
        "set_id": st.column_config.TextColumn("Set", width=65),
        "priority_score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d", width=140),
        "priority_reason": st.column_config.TextColumn("Why", width=320),
        "next_exam_type": st.column_config.TextColumn("Next exam", width=80),
        "next_exam_due": st.column_config.DateColumn("Due", format=DATE, width=105, help="Empty: the next exam isn't in the schedule yet."),
        "latest_cleaning_score": st.column_config.NumberColumn("Latest clean", format="%d/10", width=95),
    },
    hide_index=True, height="content", placeholder="–", on_select="rerun", selection_mode="single-row", key="priority_list",
)
if table.selection.rows:
    st.session_state["set_id"] = fleet["set_id"].iloc[table.selection.rows[0]]
    st.switch_page("set_detail.py")

with st.expander("How the score works"):
    p = settings["priority_points"]
    st.markdown("The scale runs from 0 - 100, and each problem adds points based on repetition and severity")
    shared = f"{p['medium_and_minor_max']} (medium and minor together)"
    repeat = lambda points: f"{points * (1 + p['repeat_extra']):g}"
    st.table(pd.DataFrame([
        ("Open fault that could stop the train", p["critical_fault"]["each"], repeat(p["critical_fault"]["each"]), p["critical_fault"]["max"]),
        ("Overdue exam", p["overdue_exam"]["each"], "–", p["overdue_exam"]["max"]),
        ("Other severe open fault", p["severe_fault"]["each"], repeat(p["severe_fault"]["each"]), p["severe_fault"]["max"]),
        ("Medium open fault", p["medium_fault"]["each"], repeat(p["medium_fault"]["each"]), shared),
        ("Minor open fault", p["minor_fault"]["each"], repeat(p["minor_fault"]["each"]), shared),
        (f"Latest clean scored {settings['low_cleaning_score']}/10 or less", p["low_cleaning"], "–", p["low_cleaning"]),
    ], columns=["Problem", "Points each", "If it came back", "Maximum"]).astype(str).set_index("Problem"))
    st.caption(f"“Came back” means the same fault on the same coach (or the same set, if the fault isn't tied to a coach) within {settings['repeat_days']} days.")

st.subheader(f"Faults raised in the last {recent_days} days")
st.caption("Includes faults that are already fixed")
st.altair_chart(
    bar_chart(
        fleet,
        x=alt.X("faults_recent:Q", axis=None),
        y=alt.Y("set_id:N", title=None, sort=alt.EncodingSortField("faults_recent", order="descending")),
        tooltip=[alt.Tooltip("set_id:N", title="Set"), alt.Tooltip("faults_recent:Q", title="Faults raised"),
                 alt.Tooltip("possible_repeats_recent:Q", title="Came back"),
                 alt.Tooltip("open_faults:Q", title="Open now")],
        label="faults_recent:Q",
    ).properties(height=22 * len(fleet)))
